"""Trade tickets, the blotter, and the analysis of single and selected trades."""
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal as D
from uuid import uuid4

import pytest
from helpers import FIXTURES
from sqlalchemy import func, select

from trade_performer.application.errors import DataUnavailable, ImportRejected, RepeatImport, WrongSession
from trade_performer.application.use_cases import run_analysis
from trade_performer.application.use_cases.blotter import UNMATCHED, Blotter
from trade_performer.application.use_cases.import_fix import ImportFix
from trade_performer.application.use_cases.import_trades import ImportTrades
from trade_performer.application.use_cases.read_run import load_run
from trade_performer.application.use_cases.run_analysis import AnalysisFilter, RunAnalysis
from trade_performer.application.use_cases.trade_ticket import (
    DELETED,
    LIMIT,
    MARKET,
    STOP,
    TICKET_NAME,
    Leg,
    Ticket,
    TradeTickets,
)
from trade_performer.domain import fix_tags as tags
from trade_performer.domain.algorithms import ALGORITHMS
from trade_performer.domain.enums import ExecutionType, FindingType, Side, SourceFormat
from trade_performer.domain.policies.validation import RowRules
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.ingestion.fix_parser import parse_message
from trade_performer.infrastructure.ingestion.fix_writer import fix_message
from trade_performer.infrastructure.ingestion.tabular import suggest_mapping
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t

SAMPLES = ROOT / "tests" / "fixtures" / "samples"       # Fixed examples from January to March 2025, because their results are known
pytestmark = pytest.mark.db


def at(hour, minute, second=0, day=7):
    return datetime(2025, 3, day, hour, minute, second)                                     # As typed, in New York time


ENTRY = Leg(price=D("238.10"), filled_at=at(10, 0, 5), order_type=LIMIT, limit_price=D("238.20"), order_time=at(10, 0), fees=D("1.00"))
EXIT = Leg(price=D("238.30"), filled_at=at(10, 45, 10), order_time=at(10, 45, 8), fees=D("1.00"))
TICKET = Ticket("aapl", Side.BUY, D(100), ENTRY, EXIT, broker="My Broker", strategy="ORB-1", planned_stop=D(237), planned_target=D(240))
OPEN = replace(TICKET, exit=None)


def new(ticket=TICKET, **changes):
    return replace(ticket, reference=f"TP{uuid4().hex[:12]}", **changes)


@pytest.fixture
def tickets(db, clock):
    return TradeTickets(db, ImportFix(db, clock), "America/New_York")


@pytest.fixture
def blotter(db, clock):
    return Blotter(db, clock)


@pytest.fixture
def analysis(db, router, clock, defaults, order_cost):
    return RunAnalysis(db, router, clock, defaults, order_cost)


def upload(db, clock, session_id, name, **commit):
    use_case, content = ImportTrades(db, clock), (SAMPLES / name).read_bytes() if (SAMPLES / name).exists() else (FIXTURES / name).read_bytes()
    suggestion = suggest_mapping(use_case.read(content, SourceFormat.CSV))
    use_case.commit(session_id, use_case.preview(session_id, name, content, SourceFormat.CSV, suggestion.mapping, RowRules(suggestion.profile, "America/New_York")), **commit)


# ---- tickets
def test_a_ticket_becomes_fix_messages_and_a_trade(db, tickets, blotter, session_id):
    tickets.save(session_id, TICKET)
    with db.session() as s:
        raw = [parse_message(x, i) for i, x in enumerate(s.scalars(select(t.RawFixMessage.raw_message).order_by(t.RawFixMessage.sequence_no)), 1)]
        assert s.scalar(select(t.DataImport.accepted_count)) == 4
    assert [(m.get(35), m.get(54)) for m in raw] == [("D", "1"), ("8", "1"), ("D", "2"), ("8", "2")]
    order, fill = raw[:2]
    assert {k: order.get(k) for k in (49, 56, 55, 38, 40, 44, 21, 60, tags.STRATEGY, tags.PLANNED_STOP)} == {
        49: tags.APP_ID, 56: "My Broker", 55: "AAPL", 38: "100", 40: "2", 44: "238.2", 21: "3", 60: "20250307-15:00:00.000", tags.STRATEGY: "ORB-1", tags.PLANNED_STOP: "237"}
    assert {k: fill.get(k) for k in (49, 150, 39, 32, 31, 60, 12, 13)} == {49: "My Broker", 150: "F", 39: "2", 32: "100", 31: "238.1", 60: "20250307-15:00:05.000", 12: "1", 13: "3"}

    [row] = blotter.rows(session_id)
    x = row.trade
    assert (x.symbol, x.quantity, x.gross_pnl, x.fees, x.net_pnl) == ("AAPL", 100, 20, 2, 18)
    assert (x.broker, x.strategy_id, x.execution_type, row.status, row.sources) == ("My Broker", "ORB-1", ExecutionType.MANUAL, "CLOSED", (TICKET_NAME,))
    assert (x.first.planned_stop_price, x.first.planned_target_price, x.first.limit_price) == (237, 240, D("238.2"))


def leg(x, which="entry", **changes):
    return replace(x, **{which: replace(getattr(x, which), **changes)})


FROM, TO = {"StartTime": time(10, 0)}, {"EndTime": time(11, 0)}
START, END = {168: "20250307-15:00:00.000"}, {126: "20250307-16:00:00.000"}
ALGORITHM_TAGS = (168, 126, 110, 111, 847, 848, 849)
# Every algorithm with all its settings, and the tags in which they have to stand
WORKED = {
    tags.VWAP: (FROM | TO | {"MaxPercent": D(10)}, START | END | {849: "0.1"}),
    tags.TWAP: (FROM | TO | {"SliceMinutes": D("2.5"), "MaxPercent": D(10)}, START | END | {848: "SliceMinutes=2.5", 849: "0.1"}),
    tags.POV: (FROM | TO | {"TargetPercent": D(10), "MinPercent": D(5), "MaxPercent": D(20)}, START | END | {848: "MinPercent=5; MaxPercent=20", 849: "0.1"}),
    tags.SHORTFALL: (FROM | TO | {"Urgency": "High", "MaxPercent": D("12.5")}, START | END | {848: "Urgency=High", 849: "0.125"}),
    tags.TARGET_CLOSE: (FROM | {"Urgency": "Low", "MaxPercent": D(100)}, START | {848: "Urgency=Low", 849: "1"}),
    tags.ICEBERG: (FROM | TO | {"DisplayQuantity": D(20)}, START | END | {111: "20"}),
    tags.LIQUIDITY: (FROM | TO | {"MinFill": D(50), "Urgency": "Medium"}, START | END | {110: "50", 848: "Urgency=Medium"}),
    tags.MINIMISE_IMPACT: (FROM | TO | {"MaxPercent": D(5)}, START | END | {849: "0.05"}),
    tags.OTHER: ({"Name": "Night Owl", "Settings": "dark only; level=3"}, {848: "Name=Night Owl; Settings=dark only; level=3"}),
}


@pytest.mark.parametrize("code", ALGORITHMS, ids=[a.name for a in ALGORITHMS.values()])
def test_every_setting_of_an_algorithm_has_its_tag_and_is_read_again(db, tickets, blotter, session_id, code):
    settings, expected = WORKED[code]
    tickets.save(session_id, leg(TICKET, algorithm=code, settings=settings))
    with db.session() as s:
        messages = [parse_message(x, 1) for x in s.scalars(select(t.RawFixMessage.raw_message).order_by(t.RawFixMessage.sequence_no))]
    said = [{k: m.get(k) for k in (21, *ALGORITHM_TAGS) if m.get(k)} for m in messages]
    assert said == [{21: "1", 847: code} | expected] * 2 + [{21: "3"}] * 2                      # The closing order was manual
    [row] = blotter.rows(session_id)
    typed = {s.label: settings[s.name] for s in ALGORITHMS[code].settings}
    name = typed.pop("Name of the algorithm", ALGORITHMS[code].name)
    assert row.trade.execution_type is ExecutionType.MIXED and row.algorithms[1] is None and row.algorithms[0].name == name
    assert dict(row.algorithms[0].settings) == {
        k: datetime(2025, 3, 7, v.hour + 5, v.minute, tzinfo=UTC) if isinstance(v, time) else str(v) for k, v in typed.items()}


def test_each_order_has_its_own_algorithm(tickets, blotter, session_id):
    ticket = leg(TICKET, algorithm=tags.VWAP, settings={"MaxPercent": D(10)})
    tickets.save(session_id, leg(ticket, "exit", algorithm=tags.TWAP, settings={"SliceMinutes": D(5), "TargetPercent": D(99)}))       # TWAP has no target
    [row] = blotter.rows(session_id)
    assert [(a.name, a.settings) for a in row.algorithms] == [("VWAP", (("Max % of volume", "10"),)), ("TWAP", (("Slice every (minutes)", "5"),))]
    assert row.trade.execution_type is ExecutionType.ALGO


def test_the_algorithm_is_read_from_the_log_of_a_broker(db, clock, blotter, session_id):
    """The standard tags mean the same everywhere. The contents of tag 848, and the codes from 1000 upwards, are known only to the sender."""
    def order(number, side, minute, *algorithm):
        about = (37, number), (11, number), (55, "AAPL"), (54, side), (38, 100), (40, 1)
        sent, filled = (f"20250307-15:{minute:02d}:{second}" for second in ("00", "30"))
        return [fix_message((35, "D"), (49, "FUND"), (56, "BROKER"), (34, number), (52, sent), *about, (60, sent), *algorithm),
                fix_message((35, 8), (49, "BROKER"), (56, "FUND"), (34, number), (52, filled), *about, (17, f"E{number}"), (150, "F"), (39, 2), (32, 100), (31, "238.1"),
                            (14, 100), (151, 0), (6, "238.1"), (60, filled), algorithm[0])]                # The report repeats only the name
    log = order(1, 1, 0, (847, 1), (848, "aggr:3"), (849, "0.25"), (168, "20250307-15:00:00")) + order(2, 2, 30, (847, 1001), (849, "0.25"))
    ImportFix(db, clock).execute(session_id, "own.fix", "\n".join(log).encode())
    [row] = blotter.rows(session_id)
    assert row.trade.execution_type is ExecutionType.ALGO and row.algorithms[1] is None
    assert row.algorithms[0].settings == (("Start time", datetime(2025, 3, 7, 15, tzinfo=UTC)), ("Max % of volume", "25"), ("Settings", "aggr:3"))


@pytest.mark.parametrize("ticket,problem", [
    (replace(TICKET, symbol=""), "Symbol is required"),
    (replace(TICKET, symbol="AAPL250321C00200000"), "option symbol"),
    (replace(TICKET, quantity=None), "Quantity is required"),
    (replace(TICKET, quantity=D(0)), "Quantity must be greater than 0"),
    (leg(TICKET, price=None), "Fill price is required"),
    (leg(TICKET, filled_at=None), "Fill time is required"),
    (leg(TICKET, limit_price=None), "Limit price is required"),
    (leg(TICKET, price=D("238.21")), "buy cannot be filled above its limit price"),
    (leg(TICKET, "exit", order_type=LIMIT, limit_price=D("238.31")), "Closing order: A limit order to sell cannot be filled below its limit price"),
    (leg(TICKET, order_type=STOP), "Stop price is required"),
    (leg(TICKET, order_time=at(10, 0, 6)), "The order time is after the fill time"),
    (leg(TICKET, order_time=at(10, 5)), "The order time is after the fill time"),
    (leg(TICKET, "exit", filled_at=at(9, 45), order_time=None), "must be filled after the opening order"),
    (leg(TICKET, filled_at=datetime(2025, 3, 9, 2, 30), order_time=None), "does not exist because clocks moved forward"),
    (leg(OPEN, filled_at=datetime(2999, 1, 4, 10, 0)), "in the future"),
    (leg(TICKET, algorithm=tags.POV), "Target % of volume is required"),
    (leg(TICKET, algorithm=tags.POV, settings={"TargetPercent": D(101)}), "Target % of volume must be above 0 and at most 100"),
    (leg(TICKET, algorithm=tags.POV, settings={"TargetPercent": D(10), "MinPercent": D(11)}), "Min % of volume cannot be above the target"),
    (leg(TICKET, algorithm=tags.POV, settings={"TargetPercent": D(10), "MaxPercent": D(9)}), "Max % of volume cannot be below the target"),
    (leg(TICKET, "exit", algorithm=tags.ICEBERG), "Closing order: Display quantity is required"),
    (leg(TICKET, algorithm=tags.ICEBERG, settings={"DisplayQuantity": D(101)}), "at most the quantity of the order"),
    (leg(TICKET, algorithm=tags.LIQUIDITY, settings={"MinFill": D(0)}), "Minimum fill quantity must be above 0"),
    (leg(TICKET, algorithm=tags.TWAP, settings={"SliceMinutes": D(0)}), "Slice every (minutes) must be above 0"),
    (leg(TICKET, algorithm=tags.VWAP, settings={"StartTime": time(10, 1)}), "Fill time is before the start time"),
    (leg(TICKET, algorithm=tags.VWAP, settings={"EndTime": time(10, 0)}), "End time of the algorithm must be after the order time"),
    (leg(TICKET, "exit", order_time=None, algorithm=tags.VWAP, settings={"StartTime": time(10, 45), "EndTime": time(10, 45)}), "Closing order: End time must be after the start time"),
    (leg(OPEN, filled_at=datetime(2025, 3, 9, 3, 30), order_time=None, algorithm=tags.VWAP, settings={"StartTime": time(2, 30)}), "Start time does not exist because clocks moved"),
    (leg(TICKET, algorithm=tags.OTHER, settings={"Name": "A|847=1"}), "Name of the algorithm must be one line"),
    (replace(TICKET, strategy="A|847=1"), "Strategy must be one line"),
    (replace(TICKET, side=Side.SELL, entry=EXIT, exit=replace(EXIT, filled_at=at(11, 0))), "cannot have a closing order"),
])
def test_a_ticket_with_a_problem_is_not_saved(db, tickets, session_id, ticket, problem):
    found = tickets.check(ticket)
    assert len(found) == 1 and problem in found[0], found
    with pytest.raises(ImportRejected):
        tickets.save(session_id, ticket)
    with db.session() as s:
        assert not s.scalar(select(func.count()).select_from(t.DataImport))


def test_text_that_would_start_another_message_is_refused(tickets, blotter, session_id):
    with pytest.raises(ImportRejected, match="plain text"):
        tickets.save(session_id, replace(TICKET, strategy="x 8=FIX.4.4"))
    assert blotter.rows(session_id) == []


def test_without_an_order_time_nothing_is_invented(db, tickets, blotter, analysis, session_id):
    tickets.save(session_id, leg(leg(TICKET, order_time=None), "exit", order_time=None))
    with db.session() as s:
        assert s.scalars(select(t.RawFixMessage.msg_type)).all() == ["8", "8"]
    result = analysis.one_trade(blotter.rows(session_id)[0].trade)
    assert result.metrics["arrival_slippage_bps"].value is None and result.metrics["arrival_slippage_bps"].warnings == ("The source has no order time",)
    assert result.metrics["entry_timing_score"].value is not None and result.metrics["price_improvement_bps"].value is None
    assert result.metrics["expected_cost_bps"].warnings == ("The source has no order time",)       # Was the limit order filled at once? Nobody knows
    tickets.save(session_id, new(leg(leg(TICKET, order_type=MARKET, limit_price=None, order_time=None), "exit", order_time=None), symbol="MSFT"), confirm_repeat=True)
    market = analysis.one_trade(next(r.trade for r in blotter.rows(session_id) if r.trade.symbol == "MSFT")).metrics
    assert market["expected_cost_bps"].value > 0 and market["slippage_range_bps"].value > 0 and market["excess_slippage_bps"].warnings == ("The source has no order time",)


def test_a_stop_order_has_no_expected_cost(tickets, blotter, analysis, session_id):
    """It waits for its price. Only FIX messages say so, and a ticket is stored as FIX messages."""
    tickets.save(session_id, leg(leg(TICKET, order_type=MARKET, limit_price=None), "exit", order_type=STOP, stop_price=D("238.31")))
    [row] = blotter.rows(session_id)
    assert [f.execution.waits for f in row.fills] == [False, True]
    measures = analysis.one_trade(row.trade).metrics
    assert "waits for a price" in measures["expected_cost_bps"].warnings[0] and measures["slippage_score"].warnings == ("FIXED_SCALE",)


def test_unknown_fees_and_broker_stay_unknown(tickets, blotter, session_id):
    tickets.save(session_id, leg(replace(TICKET, broker="", strategy=""), fees=None))
    [row] = blotter.rows(session_id)
    assert (row.trade.fees, row.trade.net_pnl, row.trade.gross_pnl, row.trade.broker, row.trade.strategy_id) == (None, None, 20, None, None)


def test_the_same_fill_needs_a_confirmation(tickets, blotter, session_id):
    tickets.save(session_id, TICKET)
    again = new()
    with pytest.raises(RepeatImport, match="AAPL, 100 at 238.10"):
        tickets.save(session_id, again)
    tickets.save(session_id, again, confirm_repeat=True)
    assert sum(len(r.fills) for r in blotter.rows(session_id)) == 4


def test_an_execution_id_is_counted_once(tickets, session_id):
    tickets.save(session_id, leg(OPEN, exec_id="B-77"))
    with pytest.raises(ImportRejected, match="execution ID"):
        tickets.save(session_id, leg(new(OPEN, quantity=D(50)), exec_id="B-77"))


def test_a_later_ticket_closes_an_open_position(tickets, blotter, session_id):
    first = tickets.save(session_id, OPEN)
    [row] = blotter.rows(session_id)
    assert row.status == "OPEN" and row.key == str(first)
    tickets.save(session_id, new(OPEN, side=Side.SELL, entry=EXIT))
    [row] = blotter.rows(session_id)
    assert row.status == "CLOSED" and row.trade.net_pnl == 18 and len(row.tickets) == 2 and row.key == str(first)


def test_the_opening_fill_is_returned_when_the_closing_order_was_sent_first(tickets, blotter, session_id):
    """A bracket order: the order that closes the position can be older than the fill that opens it."""
    first = tickets.save(session_id, leg(leg(TICKET, order_time=at(9, 59)), "exit", order_time=at(9, 58)))
    assert blotter.rows(session_id)[0].key == str(first)


def test_a_short_sale_is_closed_by_a_buy(tickets, blotter, session_id):
    tickets.save(session_id, leg(replace(TICKET, side=Side.SELL_SHORT, planned_stop=D(240), planned_target=D(237)), limit_price=D(238)))
    [row] = blotter.rows(session_id)
    assert (row.trade.direction, row.trade.gross_pnl, [f.execution.side for f in row.fills]) == ("SHORT", -20, [Side.SELL_SHORT, Side.BUY])


# ---- the blotter
def test_every_fill_of_every_source_is_in_the_blotter(db, clock, tickets, blotter, session_id):
    upload(db, clock, session_id, "demo_executions.csv", is_synthetic=True)
    ImportFix(db, clock).execute(session_id, "demo_orders.fix", (SAMPLES / "demo_orders.fix").read_bytes(), is_synthetic=True)
    tickets.save(session_id, new(OPEN, side=Side.SELL, symbol="MSFT", entry=Leg(D("391.60"), at(10, 0, 5))))
    rows = blotter.rows(session_id)
    with db.session() as s:
        stored = repo.load_executions(s, session_id)
    shown = {}
    for r in rows:
        for f in r.fills:
            shown[f.execution.execution_id] = shown.get(f.execution.execution_id, 0) + f.quantity
    assert shown == {e.execution_id: e.quantity for e in stored}
    assert {s for r in rows for s in r.sources} == {"demo_executions.csv", "demo_orders.fix", TICKET_NAME}
    [unmatched] = [r for r in rows if r.status == UNMATCHED]
    assert unmatched.trade is None and unmatched.tickets and rows == sorted(rows, key=lambda r: r.last_at, reverse=True)
    assert len({r.key for r in rows}) == len(rows) and [r.key for r in blotter.rows(session_id)] == [r.key for r in rows]


def test_the_original_data_of_each_source_can_be_read(db, clock, tickets, blotter, session_id):
    upload(db, clock, session_id, "demo_executions.csv")
    ImportFix(db, clock).execute(session_id, "demo_orders.fix", (SAMPLES / "demo_orders.fix").read_bytes())
    tickets.save(session_id, TICKET)
    rows = blotter.rows(session_id)

    def records(source):
        return blotter.records(session_id, next(r for r in rows if r.sources == (source,)))
    lines = records("demo_executions.csv")
    assert all(r.title.startswith("Row ") for r in lines) and [x["Column"] for x in lines[0].fields][:5] == ["symbol", "side", "quantity", "price", "executed_at"]
    assert "Execution report: Full or partial fill" in [r.title for r in records("demo_orders.fix")]
    ticket = records(TICKET_NAME)
    assert [r.title for r in ticket] == ["New order", "Execution report: Full or partial fill"] * 2
    assert {"Tag": str(tags.STRATEGY), "Name": "Strategy (own tag)", "Value": "ORB-1", "Meaning": ""} in ticket[0].fields
    assert {"Tag": "54", "Name": "Side", "Value": "1", "Meaning": "Buy"} in ticket[0].fields


def test_private_tags_are_not_shown(db, clock, blotter, session_id):
    line = fix_message((35, 8), (49, "B"), (56, "C"), (34, 1), (52, "20250307-15:00:05"), (1, "ACC-123"), (116, "J.Doe"), (37, 1), (11, 1), (17, 1), (150, "F"),
                       (55, "AAPL"), (54, 1), (38, 10), (32, 10), (31, "238.1"), (60, "20250307-15:00:05"))
    ImportFix(db, clock).execute(session_id, "own.fix", line.encode())
    [record] = blotter.records(session_id, blotter.rows(session_id)[0])
    assert not {"1", "116"} & {x["Tag"] for x in record.fields} and "ACC-123" not in str(record)


# ---- analysis
def test_one_trade_gets_the_same_figures_as_in_a_run(db, clock, blotter, analysis, session_id):
    upload(db, clock, session_id, "demo_executions.csv", is_synthetic=True)
    run = analysis.execute(session_id)
    view = load_run(db, session_id, run.run_id)
    in_run = {str(x.first.execution_id): x for x in run.trades}
    for row in blotter.rows(session_id)[::9]:
        one, stored = analysis.one_trade(row.trade), in_run[row.key]
        assert {k: (None if m.value is None else round(m.value, 4), m.warnings) for k, m in one.metrics.items()} == {
            k: (None if m.value is None else round(m.value, 4), tuple(m.warnings)) for k, m in view.trade_metrics[stored.trade_id].items()}
        assert one.regime.label is run.regimes[stored.trade_id].label and one.trade.net_pnl == stored.net_pnl
        assert one.bars and {s.provider for s in one.sources} == {"Offline sample"}
        fills = row.trade.entries + row.trade.exits                                             # What the expected cost was calculated from
        assert one.stock.days == 20 and one.stock.price == pytest.approx(float(sum(f.value for f in fills) / sum(f.quantity for f in fills)))
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(t.AnalysisRun)) == 1                # One trade is only shown, not stored


def test_prices_that_may_not_be_shown_are_left_out(tickets, blotter, analysis, session_id, router):
    tickets.save(session_id, TICKET)
    fetch = router.sources[0].fetch
    router.sources[0].fetch = lambda request: replace(fetch(request), display_allowed=False)
    result = analysis.one_trade(blotter.rows(session_id)[0].trade)
    assert result.bars == [] and result.metrics["efficiency_score"].value is not None


# ---- every trade is checked as soon as it is in the blotter
@pytest.fixture
def check(blotter, analysis, session_id):
    """What the blotter does whenever it is opened or changed: the rows, and what the rules say about each of them."""
    def run():
        rows = blotter.rows(session_id)
        return rows, analysis.check(session_id, [r.trade for r in rows if r.trade], [r.fills[0] for r in rows if r.trade is None])
    return run


@pytest.fixture
def measured(analysis, monkeypatch):
    """How many trades were calculated each time."""
    real, sizes = analysis._measure, []
    monkeypatch.setattr(analysis, "_measure", lambda trades, *rest: sizes.append(len(trades)) or real(trades, *rest))
    return sizes


def kinds(c):
    return [f.finding_type for f in c.findings]


def test_a_wrong_price_is_found_as_soon_as_the_ticket_is_saved(db, tickets, check, session_id):
    good, bad = (str(tickets.save(session_id, x)) for x in (TICKET, new(leg(leg(TICKET, price=D(10), limit_price=D(10)), "exit", price=D("250")), symbol="MSFT")))
    _, found = check()
    assert set(found) == {good, bad} and all(c.has_prices and c.again_at is None for c in found.values())
    assert FindingType.OFF_MARKET_PRICE not in kinds(found[good]) and {c.rule for c in found[good].checks if c.done} >= {"Fill prices", "Market trend", "Planned risk/reward"}
    assert kinds(found[bad])[0] is FindingType.OFF_MARKET_PRICE
    assert found[bad].findings[0].message.startswith("MSFT: bought at 10.00 on 2025-03-07 at 10:00, 97.") and "; sold at 250.00 on 2025-03-07 at 10:45, " in found[bad].findings[0].message
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(t.AnalysisRun)) == 0               # Findings are shown at once, and no run is stored for them


def test_a_check_finds_the_same_as_a_run(db, clock, check, analysis, session_id):
    upload(db, clock, session_id, "demo_executions.csv", is_synthetic=True)
    run, (rows, found) = analysis.execute(session_id), check()
    keys, alone, shared = {x.trade_id: str(x.first.execution_id) for x in run.trades}, set(), set()
    for f in run.findings:
        (alone if len(f.trade_ids) == 1 else shared).update((keys[i], f.message) for i in f.trade_ids)
    assert {(k, f.message) for k, c in found.items() for f in c.findings} == alone and len(alone) > 20
    assert {(k, f.message) for k, c in found.items() for f in c.patterns} == shared and shared
    assert all([f.severity.value for f in c.findings] == sorted((f.severity.value for f in c.findings), reverse=True) for c in found.values())      # Review before Info
    assert len(found) == len(rows)


def test_only_new_and_changed_trades_are_calculated(db, clock, tickets, check, measured, session_id):
    upload(db, clock, session_id, "demo_executions.csv", is_synthetic=True)
    rows, first = check()
    assert check()[1].keys() == first.keys() and measured == [len(rows)]                        # Nothing new, so nothing is calculated
    key = str(tickets.save(session_id, OPEN))
    assert key in check()[1] and measured == [len(rows), 1]
    tickets.save(session_id, new(OPEN, side=Side.SELL, entry=replace(EXIT, price=D(300))))
    _, last = check()                                                                           # The same trade, now closed at a wrong price
    assert measured == [len(rows), 1, 1] and kinds(last[key])[0] is FindingType.OFF_MARKET_PRICE
    with db.session() as s:
        newest = max(repo.list_imports(s, session_id), key=lambda i: i.created_at).import_id
    tickets.delete(session_id, newest)
    assert FindingType.OFF_MARKET_PRICE not in kinds(check()[1][key]) and measured == [len(rows), 1, 1, 1]


def test_an_unknown_fee_changes_the_basis_of_every_trade(tickets, check, measured, session_id):
    tickets.save(session_id, TICKET)
    check()
    tickets.save(session_id, new(leg(TICKET, fees=None), symbol="MSFT"))
    check()
    assert measured == [1, 2]


def test_missing_prices_are_looked_up_again_later(tickets, check, measured, router, session_id, monkeypatch):
    fetch = router.sources[0].fetch

    def down(request):
        raise DataUnavailable("No answer")
    router.sources[0].fetch = down
    key, before = str(tickets.save(session_id, TICKET)), datetime.now(UTC)
    c = check()[1][key]
    assert not c.has_prices and not c.findings and {x.rule: x.text for x in c.checks if not x.done}["Fill prices"] == "No one-minute market data"
    assert before + run_analysis.LOOK_AGAIN <= c.again_at <= datetime.now(UTC) + run_analysis.LOOK_AGAIN
    router.sources[0].fetch = fetch
    assert not check()[1][key].has_prices and measured == [1]                                   # Not at every click
    monkeypatch.setattr(run_analysis, "datetime", type("Later", (datetime,), {"now": classmethod(lambda cls, tz=None: datetime.now(tz) + timedelta(minutes=16))}))
    c = check()[1][key]
    assert c.has_prices and c.again_at is None and measured == [1, 1]


def test_one_symbol_without_prices_does_not_stop_the_others(tickets, check, session_id):
    keys = {s: str(tickets.save(session_id, new(symbol=s))) for s in ("AAPL", "AAAA", "MSFT", "ZZZZ")}
    _, found = check()
    assert {s: found[k].has_prices for s, k in keys.items()} == {"AAPL": True, "AAAA": False, "MSFT": True, "ZZZZ": False}
    assert {s: found[k].again_at is not None for s, k in keys.items()} == {"AAPL": False, "AAAA": True, "MSFT": False, "ZZZZ": True}


def test_a_fresh_trade_is_checked_again_until_the_half_hour_after_it_is_known(tickets, check, session_id, monkeypatch):
    """The prices after a fill are needed as well, and a provider can have them 20 minutes late."""
    key = str(tickets.save(session_id, OPEN))
    filled = datetime(2025, 3, 7, 15, 0, 5, tzinfo=UTC)
    for minutes, final in ((5, False), (50, False), (67, True)):
        monkeypatch.setattr(run_analysis, "datetime", type("Then", (datetime,), {"now": classmethod(lambda cls, tz=None, m=minutes: filled + timedelta(minutes=m))}))
        assert (check()[1][key].again_at is None) is final, minutes


def test_a_sell_with_another_broker_says_so(tickets, check, session_id):
    """As a user entered it: bought with one broker, sold with another. So the sell closes nothing."""
    bought = str(tickets.save(session_id, OPEN))
    sold = str(tickets.save(session_id, new(OPEN, side=Side.SELL, broker="Other Broker", entry=replace(EXIT, price=D(10)))))
    rows, found = check()
    assert [r.status for r in rows] == [UNMATCHED, "OPEN"] and set(found) == {bought, sold}
    assert kinds(found[sold]) == [FindingType.NO_OPENING_TRADE, FindingType.OFF_MARKET_PRICE] and FindingType.NO_OPENING_TRADE not in kinds(found[bought])
    assert "The open position in AAPL has broker My Broker, and this sell has broker Other Broker." in found[sold].findings[0].message
    tickets.save(session_id, new(OPEN, side=Side.SELL, quantity=D(140), entry=EXIT))
    rows, found = check()                                                                        # More was sold than bought
    [rest] = [r for r in rows if r.status == UNMATCHED and r.fills[0].quantity == 40]
    assert found[rest.key].findings[0].message.startswith("AAPL: 40 of the 140 shares sold have no opening trade, because the position was smaller.")


def test_prices_that_may_not_be_shown_are_not_in_a_finding(tickets, check, router, session_id):
    fetch = router.sources[0].fetch
    router.sources[0].fetch = lambda request: replace(fetch(request), display_allowed=False)
    key = str(tickets.save(session_id, leg(OPEN, price=D(10), limit_price=D(10))))
    [message] = [f.message for f in check()[1][key].findings if f.finding_type is FindingType.OFF_MARKET_PRICE]
    assert "% below the market." in message and " to " not in message.split("The price or the time")[0]


def test_a_run_of_selected_trades(db, clock, tickets, blotter, analysis, session_id):
    upload(db, clock, session_id, "demo_executions.csv", is_synthetic=True)
    mine = str(tickets.save(session_id, TICKET))
    tickets.save(session_id, new(OPEN, side=Side.SELL, symbol="MSFT", entry=Leg(D("391.60"), at(10, 0, 5))))
    other = next(r.key for r in blotter.rows(session_id) if r.sources == ("demo_executions.csv",))
    both, one = (analysis.execute(session_id, filters=AnalysisFilter(trades=keys)) for keys in ((mine, other), (mine,)))
    assert [{str(x.first.execution_id) for x in r.trades} for r in (both, one)] == [{mine, other}, {mine}]
    assert load_run(db, session_id, both.run_id).is_synthetic and not load_run(db, session_id, one.run_id).is_synthetic
    assert not any(w.startswith("UNMATCHED_SELL") for w in one.warnings) and any(w.startswith("UNMATCHED_SELL") for w in analysis.execute(session_id).warnings)
    with db.session() as s:
        stored = repo.get_run(s, one.run_id, session_id).parameters["filters"]
    assert AnalysisFilter.from_dict(stored) == AnalysisFilter(trades=(mine,))


# ---- removing a ticket
def test_a_deleted_ticket_leaves_no_data_and_a_notice_in_earlier_runs(db, tickets, blotter, analysis, session_id):
    tickets.save(session_id, TICKET)
    tickets.save(session_id, new(OPEN, symbol="MSFT", entry=Leg(D("391.60"), at(10, 0, 5))))
    run = analysis.execute(session_id)
    [ticket] = next(r for r in blotter.rows(session_id) if r.trade.symbol == "AAPL").tickets
    tickets.delete(session_id, ticket.import_id)
    assert [r.trade.symbol for r in blotter.rows(session_id)] == ["MSFT"]
    view = load_run(db, session_id, run.run_id)
    assert view.run.warnings.count(DELETED) == 1 and view.metric("total_pnl").value == 18
    with db.session() as s:
        assert [s.scalar(select(func.count()).select_from(x)) for x in (t.DataImport, t.RawFixMessage, t.FixOrderLifecycle, t.ExecutionRow)] == [1, 1, 1, 1]
        assert s.scalar(select(func.count()).select_from(t.AuditEvent).where(t.AuditEvent.action == "DELETE_TICKET")) == 1
    tickets.save(session_id, TICKET)                                                        # The same ticket can be entered again
    assert len(blotter.rows(session_id)) == 2


def test_only_tickets_of_the_session_can_be_deleted(db, clock, tickets, blotter, session_id):
    upload(db, clock, session_id, "gf01_executions.csv")
    tickets.save(session_id, TICKET)
    with db.session() as s:
        imports = {i.file_name: i.import_id for i in repo.list_imports(s, session_id)}
        other = repo.create_session(s, repo.ensure_user(s, "tester", "USER").user_id, "other").session_id
    for session, name in ((session_id, "gf01_executions.csv"), (other, TICKET_NAME)):
        with pytest.raises(WrongSession):
            tickets.delete(session, imports[name])
    assert len(blotter.rows(session_id)) > 1 and blotter.rows(other) == []
