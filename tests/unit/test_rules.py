from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from helpers import fill, utc

from trade_performer.application.column_mapping import suggest_mapping
from trade_performer.application.ports.files import UnsupportedFormat
from trade_performer.application.use_cases.trade_ticket import Leg, Ticket, TradeTickets
from trade_performer.domain.config import AnalysisConfig, SessionConfig
from trade_performer.domain.enums import FindingType, ImportProfile, MarketSession, PnlBasis, RecordStatus, Regime, Side
from trade_performer.domain.models import Bar, DailyBar
from trade_performer.domain.policies.duplicates import DuplicateChecker
from trade_performer.domain.policies.validation import RowRules, validate_row
from trade_performer.domain.services.execution_quality import BarSeries, assess_trade, planned_risk_reward
from trade_performer.domain.services.findings import FindingContext, evaluate
from trade_performer.domain.services.fix_lifecycle import LifecycleReconstructor
from trade_performer.domain.services.fix_parser import parse_message
from trade_performer.domain.services.fix_writer import fix_message
from trade_performer.domain.services.regime import classify_regime
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.domain.services.trade_builder import build_trades
from trade_performer.infrastructure.ingestion.tabular import read_csv, read_json

NY = RowRules(ImportProfile.EXECUTION, "America/New_York")
ROW = {"symbol": "TESTA", "side": "BUY", "quantity": "10", "price": "50", "executed_at": "2026-12-14 09:35:00"}


# ---- sessions
@pytest.mark.parametrize("at,day,session", [
    (utc(14, 14, 30), 14, "REGULAR_OPENING"), (utc(14, 15, 29, 59), 14, "REGULAR_OPENING"), (utc(14, 15, 30), 14, "REGULAR_MIDDAY"),
    (utc(14, 20, 0), 14, "REGULAR_CLOSING"), (utc(14, 21, 0), 14, "POST"), (utc(15, 1, 0), 15, "OVERNIGHT"),
    (utc(14, 9, 0), 14, "PRE"), (utc(14, 8, 59), 14, "OVERNIGHT"), (utc(12, 1, 0), 14, "OVERNIGHT"), (utc(12, 17, 0), 14, "OVERNIGHT"),
    (utc(24, 17, 30), 24, "REGULAR_CLOSING"), (utc(24, 18, 0), 24, "POST"),       # Early close at 13:00
])
def test_sessions(clock, at, day, session):
    assert clock.classify(at) == (date(2026, 12, day), MarketSession(session))


def test_peak_hours_are_explained_in_new_york_time_and_utc(clock):
    told = clock.peak_hours(2026)
    assert "first 60 minutes" in told["meaning"] and told["on_a_normal_day"] == "09:30 to 10:30 and 15:00 to 16:00, time zone America/New_York"
    assert told["in_utc"].startswith("14:30 to 15:30 and 20:00 to 21:00 in winter; 13:30 to 14:30 and 19:00 to 20:00 in summer")
    other = SessionClock(SessionConfig(opening_minutes=30, closing_minutes=15)).peak_hours(2025)
    assert "first 30 minutes" in other["meaning"] and other["on_a_normal_day"].startswith("09:30 to 10:00 and 15:45 to 16:00")


def test_summer_time_uses_new_york_not_a_fixed_offset(clock):
    assert clock.classify(datetime(2026, 7, 6, 13, 30, tzinfo=UTC))[1] is MarketSession.REGULAR_OPENING


# ---- validation
@pytest.mark.parametrize("change,code", [
    ({"symbol": ""}, "MISSING_FIELD"), ({"symbol": "AAPL260116C00200000"}, "NON_EQUITY"), ({"quantity": "0"}, "INVALID_VALUE"),
    ({"price": "abc"}, "INVALID_VALUE"), ({"price": "NaN"}, "INVALID_VALUE"), ({"side": "HOLD"}, "INVALID_VALUE"),
    ({"executed_at": "2026-12-14"}, "INVALID_VALUE"), ({"executed_at": "2026-11-01 01:30:00"}, "AMBIGUOUS_TIME"),
    ({"executed_at": "2026-03-08 02:30:00"}, "AMBIGUOUS_TIME"), ({"currency": "EUR"}, "NON_USD"), ({"security_type": "OPT"}, "NON_EQUITY"),
])
def test_bad_rows_are_rejected_with_a_code(change, code):
    executions, errors = validate_row({**ROW, **change}, NY)
    assert not executions and errors[0].code == code


def test_time_without_timezone_is_never_guessed():
    assert validate_row(ROW, RowRules(ImportProfile.EXECUTION))[1][0].code == "AMBIGUOUS_TIME"
    [e], _ = validate_row(ROW, NY)
    assert e.executed_at == utc(14, 14, 35)


def test_missing_fee_stays_unknown():
    [e], _ = validate_row(ROW, NY)
    assert e.fees is None


def test_round_trip_row_makes_one_trade():
    row = {"symbol": "TESTB", "direction": "SHORT", "quantity": "150", "entry_price": "80", "exit_price": "78.80",
           "entry_at": "2026-12-14 13:00", "exit_at": "2026-12-14 14:00", "fees": "2"}
    executions, errors = validate_row(row, RowRules(ImportProfile.ROUND_TRIP, "America/New_York"))
    assert not errors
    [t] = build_trades(executions).trades
    assert t.net_pnl == 178


def test_duplicates(clock):
    a = fill("X", "BUY", 1, 10, utc(14, 15), clock=clock, exec_id="1", broker="B")
    c = DuplicateChecker([a])
    assert c.check(a) is RecordStatus.DUPLICATE
    assert c.check(a.with_(exec_id="2")) is RecordStatus.ACCEPTED
    assert c.check(a.with_(exec_id=None)) is RecordStatus.CANDIDATE


# ---- files
def test_json_shapes():
    one = b'{"profile":"EXECUTION","source_timezone":"UTC","records":[{"symbol":"A","price":1.10}]}'
    t = read_json(one)
    assert t.profile is ImportProfile.EXECUTION and t.source_timezone == "UTC" and t.rows[0][1]["price"] == "1.10"
    assert len(read_json(b'[{"a":1},{"b":2}]').rows) == 2 and len(read_json(b'{"a":1}\n{"a":2}\n').rows) == 2


@pytest.mark.parametrize("content", [b"", b"[]", b"{oops", b'[{"a":{"b":1}}]'])
def test_bad_json_has_a_readable_error(content):
    with pytest.raises(UnsupportedFormat):
        read_json(content)


def test_ambiguous_column_is_not_guessed():
    s = suggest_mapping(read_csv(b"Ticker,Action,Qty,Price,Timestamp,Trade Time\nA,BUY,1,2,x,y\n"))
    assert s.mapping["symbol"] == "Ticker" and s.ambiguous["executed_at"] == ["Timestamp", "Trade Time"]


# ---- execution quality (SRS worked example)
def bars_for_example():
    def bar(at, high, low, close):
        return Bar(at, D(close), D(high), D(low), D(close))
    entry, exit_ = utc(14, 15), utc(14, 18)
    out = [bar(entry + timedelta(minutes=i), "50.30", "49.90", "50.00") for i in range(-20, 20)]
    return BarSeries(out + [bar(exit_ + timedelta(minutes=i), "51.20", "50.80", "51.00") for i in range(-20, 20)])


def test_scoring_example(clock, config):
    e = fill("TESTA", "BUY", 200, "50.03", utc(14, 15), clock=clock, order_id="1", order_time=utc(14, 15))
    x = fill("TESTA", "SELL", 200, "50.98", utc(14, 18), clock=clock, order_id="2", order_time=utc(14, 18))
    q = assess_trade(build_trades([e, x]).trades[0], bars_for_example(), clock, config)
    assert round(q.slippage_bps.value, 3) == D("4.951") and round(q.slippage_score.value, 2) == D("80.20")
    assert q.slippage_score.warnings == ("FIXED_SCALE",)                                # Without the order cost model, formula set 1.2 scores as before: 25 bps are 0 points
    assert (q.entry_timing.value, q.exit_timing.value) == (D("67.5"), D("45")) and round(q.efficiency_score.value, 2) == D("64.23")


def test_reference_bar_must_be_complete_and_recent():
    s = bars_for_example()
    assert s.last_completed_before(utc(14, 15)).start == utc(14, 14, 59)
    assert s.last_completed_before(utc(14, 15, 0, 59)).start == utc(14, 14, 59)


def test_no_market_data_is_unavailable(clock, config):
    t = build_trades([fill("X", "BUY", 1, 10, utc(14, 15), clock=clock), fill("X", "SELL", 1, 11, utc(14, 16), clock=clock)]).trades[0]
    q = assess_trade(t, None, clock, config)
    assert q.slippage_bps.value is None and q.efficiency_score.value is None and q.slippage_bps.reason


# ---- regime
def daily(prices, last=date(2026, 12, 11)):
    n = len(prices)
    return [DailyBar(last - timedelta(days=n - 1 - i), *(D(str(round(p, 4))),) * 4) for i, p in enumerate(prices)]


def regime(prices, **kw):
    c = AnalysisConfig()
    return classify_regime("X", date(2026, 12, 14), daily(prices), c.regime, c.volatility, **kw)


def test_regime_labels():
    up = [100 + i * 0.5 + (i % 3) * 0.3 for i in range(120)]
    assert regime(up).label is Regime.BULLISH and regime(up[::-1]).label is Regime.BEARISH
    assert regime([100 + (i % 2) for i in range(120)]).label is Regime.NEUTRAL


def test_regime_needs_history_and_flags_a_split():
    short = regime([100 + i for i in range(59)])
    assert short.label is Regime.UNAVAILABLE and short.reason == "The trend needs 60 daily prices from before the trade"
    split = [200.0 + i for i in range(60)] + [100.0 + i for i in range(60)]
    assert "looks like a stock split" in regime(split).reason and regime(split, split_adjusted=True).label is not Regime.UNAVAILABLE


def test_regime_ignores_the_trade_date_itself():
    c, up = AnalysisConfig(), daily([100 + i for i in range(120)])
    crash = DailyBar(date(2026, 12, 14), D(1), D(1), D(1), D(1))
    a, b = (classify_regime("X", date(2026, 12, 14), x, c.regime, c.volatility) for x in (up, [*up, crash]))
    assert a == b


# ---- findings
def trades_with_pnl(pnls, clock, minutes=60, kind="ALGO"):
    from trade_performer.domain.enums import ExecutionType
    out, at = [], utc(1, 15)
    for p in pnls:
        kw = dict(clock=clock, strategy_id="S", execution_type=ExecutionType(kind))
        out += [fill("X", "BUY", 1, 1000, at, **kw), fill("X", "SELL", 1, 1000 + p, at + timedelta(minutes=minutes), **kw)]
        at += timedelta(minutes=minutes + 1)
    return build_trades(out).trades


def types(trades, clock, config, **kw):
    return [f.finding_type for f in evaluate(FindingContext(trades, PnlBasis.NET, config, clock, **kw))[0]]


def test_anomaly_needs_enough_trades(clock, config):
    normal = [i % 5 - 2 for i in range(29)]
    assert FindingType.ANOMALOUS_RESULT not in types(trades_with_pnl([*normal[:28], -500], clock), clock, config)
    assert types(trades_with_pnl([*normal, -500], clock), clock, config).count(FindingType.ANOMALOUS_RESULT) == 1


def test_false_signals_and_drift(clock, config):
    assert FindingType.FALSE_SIGNAL_PATTERN in types(trades_with_pnl([-1, 1, 1] * 10, clock, minutes=5), clock, config)
    fast, slow = trades_with_pnl([1, -1] * 15, clock, minutes=5), trades_with_pnl([1, -1] * 15, clock, minutes=60)
    assert FindingType.POSSIBLE_DRIFT not in types(fast, clock, config)
    assert FindingType.POSSIBLE_DRIFT in types([*fast, *slow], clock, config)


def test_rule_violations_and_unset_rules(clock, config):
    trades = trades_with_pnl([-50], clock)
    assert evaluate(FindingContext(trades, PnlBasis.NET, config, clock))[1] == [
        "rules.max_loss_per_trade", "rules.max_position_value", "rules.allowed_sessions"]
    strict = config.override({"rules": {"max_loss_per_trade": 40, "max_position_value": 900, "allowed_sessions": ["PRE"]}})
    assert types(trades, clock, strict) == [FindingType.RULE_VIOLATION] * 3


def test_risk_reward(clock, config):
    e = fill("X", "BUY", 1, 100, utc(14, 15), clock=clock, planned_stop_price=D(95), planned_target_price=D(105))
    t = build_trades([e, fill("X", "SELL", 1, 101, utc(14, 16), clock=clock)]).trades[0]
    assert planned_risk_reward(t).value == 1 and FindingType.LOW_RISK_REWARD in types([t], clock, config)


def test_counter_regime_cluster(clock, config):
    from trade_performer.domain.enums import VolatilityState
    from trade_performer.domain.models import RegimeResult
    trades = trades_with_pnl([1, -1, 1], clock)
    regimes = {t.trade_id: RegimeResult("X", t.entry_trade_date, Regime.BEARISH, volatility_state=VolatilityState.NORMAL) for t in trades}
    found = types(trades, clock, config, regimes=regimes)
    assert found.count(FindingType.COUNTER_REGIME) == 3 and found.count(FindingType.REPEATED_COUNTER_TREND) == 1


def test_repeat_and_reward_rules_stay_quiet_below_their_limits(clock, config):
    from trade_performer.domain.enums import VolatilityState
    from trade_performer.domain.models import RegimeResult
    trades = trades_with_pnl([1, -1, 1], clock)
    bull = {t.trade_id: RegimeResult("X", t.entry_trade_date, Regime.BULLISH, volatility_state=VolatilityState.NORMAL) for t in trades}
    bear_two = {t.trade_id: RegimeResult("X", t.entry_trade_date, Regime.BEARISH, volatility_state=VolatilityState.NORMAL) for t in trades[:2]}
    assert types(trades, clock, config, regimes=bull) == []
    assert FindingType.REPEATED_COUNTER_TREND not in types(trades, clock, config, regimes=bear_two)
    e = fill("X", "BUY", 1, 100, utc(14, 15), clock=clock, planned_stop_price=D(95), planned_target_price=D(110))
    good = build_trades([e, fill("X", "SELL", 1, 101, utc(14, 16), clock=clock)]).trades
    assert FindingType.LOW_RISK_REWARD not in types(good, clock, config)
    assert FindingType.FALSE_SIGNAL_PATTERN not in types(trades_with_pnl([-1, 1, 1] * 10, clock, minutes=60), clock, config)


@pytest.mark.parametrize("later_high,expected", [("103", 1), ("101.50", 0)])
def test_premature_exit(clock, config, later_high, expected):
    trades = build_trades([fill("X", "BUY", 1, 100, utc(14, 15), clock=clock), fill("X", "SELL", 1, 101, utc(14, 16), clock=clock)]).trades
    bars = BarSeries([Bar(utc(14, 16) + timedelta(minutes=i), D(101), D(later_high), D(100), D(101)) for i in range(40)])
    assert types(trades, clock, config, minute_bars={"X": bars}).count(FindingType.PREMATURE_EXIT) == expected


def test_findings_describe_trades_not_the_person(clock, config):
    strict = config.override({"rules": {"max_loss_per_trade": 40, "max_position_value": 900, "allowed_sessions": ["PRE"]}})
    trades = trades_with_pnl([*[i % 5 - 2 for i in range(29)], -500], clock, minutes=5)
    texts = " ".join(f.message.lower() for f in evaluate(FindingContext(trades, PnlBasis.NET, strict, clock))[0])
    assert texts and not any(w in texts.split() for w in ("you", "your", "greedy", "fear", "revenge", "emotional", "careless", "panic"))


def test_session_limits_agree_with_classify(clock):
    """Every 47 minutes over ten weeks that contain an early close, holidays, weekends, and a clock change."""
    def same(a, b):
        (day_a, x), (day_b, y) = clock.classify(a), clock.classify(b)
        return day_a == day_b and (x == y or (x.is_regular and y.is_regular))
    for start in (datetime(2026, 10, 25, tzinfo=UTC), datetime(2026, 2, 28, tzinfo=UTC)):
        times = [start + timedelta(minutes=47 * i) for i in range(2200)]
        for i, b in enumerate(times):
            for a in (*times[max(0, i - 2):i + 3], b - timedelta(minutes=30), b + timedelta(minutes=29)):
                assert clock.same_session(a, b) == same(a, b), (a, b)


@pytest.mark.parametrize("text,symbol", [
    ("AAPL", "AAPL"), ("BRK.B", "BRK.B"), ("BRK/B", "BRK.B"), ("ABR.PRD", "ABR.PRD"), ("AIIA.RT", "AIIA.RT"), ("XYZ.WI", "XYZ.WI"),
    ("NE.WS.A", "NE.WS.A"), ("NE/WS/A", "NE.WS.A"), ("ne-ws-a", "NE.WS.A"), ("NE WS A", "NE.WS.A")])
def test_every_kind_of_listed_symbol_is_accepted_from_every_source(clock, text, symbol):
    """A share, a share class, a preferred share, a right, a share that is not issued yet, and a warrant of a class: in a file, in a ticket, and in a FIX log."""
    [row], _ = validate_row({**ROW, "symbol": text}, NY)
    tickets, ticket = TradeTickets(None, None, "America/New_York"), Ticket(text, Side.BUY, D(10), Leg(D(50), datetime(2026, 12, 14, 9, 35)))
    assert row.symbol == symbol and tickets.check(ticket) == []
    log = fix_message((35, 8), (49, "B"), (56, "C"), (34, 1), (52, "20261214-14:35:00"), (37, 1), (11, 1), (17, 1), (150, "F"), (55, text), (54, 1), (32, 10), (31, 50),
                      (60, "20261214-14:35:00"))
    for messages in (tickets.messages(ticket), [log]):
        [order] = LifecycleReconstructor(clock).run([parse_message(m, i) for i, m in enumerate(messages, 1)]).orders
        assert [e.symbol for e in order.executions] == [symbol]


@pytest.mark.parametrize("text", ["NE.WS.A.B", "BRK..B", "BRK.", ".B", "ABCDEFG", "BRK.ABCD", "7203"])
def test_what_is_not_written_like_a_us_symbol_is_refused(text):
    executions, errors = validate_row({**ROW, "symbol": text}, NY)
    assert not executions and [e.code for e in errors] == ["INVALID_VALUE"]


@pytest.mark.parametrize("text", ["BRK.B", "BRK/B", "BRK-B", "brk b", " Brk.b "])
def test_share_classes_have_one_notation(text):
    from trade_performer.domain.symbols import canonical_symbol
    [e], _ = validate_row({**ROW, "symbol": text}, NY)
    assert canonical_symbol(text) == e.symbol == "BRK.B" and e.source_symbol == text
