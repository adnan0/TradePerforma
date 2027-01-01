import hashlib
import re
from collections import Counter
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from statistics import median
from types import SimpleNamespace

import numpy as np
import pymupdf
import pytest
from parts import make_analysis, make_events, make_flags, make_research, make_toolbox
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from test_import_and_run import load

from trade_performer.agent.graph import Assistant
from trade_performer.agent.tools import order_cost_tool
from trade_performer.agent.tools.toolbox import FEW_TRADES, OUTCOMES, SCORES, SLIPPAGE, VERDICTS, Toolbox
from trade_performer.application.errors import AppError, DataUnavailable, FeatureDisabled, IndexProblem, MaintainerOnly
from trade_performer.application.use_cases.research import DocumentInfo
from trade_performer.application.use_cases.run_analysis import AnalysisFilter
from trade_performer.infrastructure.config.settings import ROOT, Settings
from trade_performer.infrastructure.llm.chat import make_chat_models
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.market_data.sources import SampleFileSource
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t

SAMPLES = ROOT / "tests" / "fixtures" / "samples"       # Fixed examples from January to March 2025, because their results are known
pytestmark = pytest.mark.db


class WordEmbedder:
    """Counts words into fixed slots, so texts that share words are similar. No model is needed."""
    name = "test:words"

    def query(self, text):
        v = np.zeros(256, dtype="float32")
        for w in text.lower().split():
            v[int(hashlib.md5(w.strip(".,").encode()).hexdigest(), 16) % 256] += 1
        return v / max(np.linalg.norm(v), 1e-9)

    def documents(self, texts):
        return np.stack([self.query(x) for x in texts])

    def token_counts(self, words):
        return [1] * len(words)


def pdf(*pages: str) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_textbox((50, 50, 550, 800), text, fontsize=10)
    return doc.tobytes()


VOLUME = pdf("Introduction\n" + "Trading volume rises sharply near the closing auction. " * 12,
             "Results\n" + "Bid ask spreads are widest just after the opening bell. " * 12,
             "References\n" + "Someone, A. Volume spreads and auctions. Journal of Examples. " * 12)


def info(permission="OPEN_LICENSE", title="Volume paper", **kw):
    return DocumentInfo(title, "Doe, J.", "Test Journal", "https://example.org", publication_date=date(2024, 5, 1), permission_status=permission, **kw)


@pytest.fixture
def research(db, tmp_path):
    return make_research(db, WordEmbedder(), tmp_path / "index", is_maintainer=True)


# ---- research
def test_index_and_cite_the_right_page(research):
    assert research.ingest(info(), VOLUME).status == "READY"
    assert research.rebuild_index() == 2                               # The reference list is not indexed
    best = research.search("spreads after the opening bell")[0]
    assert best.page_start == best.page_end == 2 and best.citation == "Doe, J. (2024). Volume paper. Test Journal, p. 2"
    assert best.reference == "Volume paper · Doe, 2024 · p. 2"


def test_ingest_is_repeatable_and_filters_work(research):
    first, second = research.ingest(info(), VOLUME), research.ingest(info(), VOLUME)
    assert first.document_id == second.document_id and research.rebuild_index() == research.rebuild_index() == 2
    assert research.search("volume", published_from=date(2025, 1, 1)) == [] and research.search("volume", doc_types=("STRATEGY_SPEC",)) == []


def test_uncleared_document_is_never_searched(research):
    assert research.ingest(info("NOT_CLEARED"), VOLUME).status == "NOT_CLEARED"
    with pytest.raises(AppError):
        research.rebuild_index()
    assert research.ingest(info("PERSONAL_STUDY"), VOLUME).status == "READY"


def test_withdrawn_permission_stops_the_search_at_once(research):
    research.ingest(info(), VOLUME)
    assert not research.index_is_current()
    research.rebuild_index()
    assert research.index_is_current() and research.search("volume")
    assert research.ingest(info("NOT_CLEARED"), VOLUME).status == "NOT_CLEARED" and research.search("volume") == []
    assert not research.index_is_current()
    back = research.ingest(info(title="New title"), VOLUME)
    assert back.status == "READY" and research.rebuild_index() == 2 and research.search("volume")[0].title == "New title"


def test_deleted_document_leaves_no_passages_or_vectors(research, db):
    gone = research.ingest(info(), VOLUME)
    kept = research.ingest(info(title="Other paper"), VOLUME + b"%")
    assert kept.document_id != gone.document_id and research.rebuild_index() == 4
    research.delete(gone.document_id)
    assert research.index.manifest()["chunk_count"] == 2 and research.index_is_current()
    assert {e.document_id for e in research.search("volume")} == {kept.document_id}
    with db.session() as s:
        assert set(s.scalars(select(t.ResearchChunk.document_id))) == {kept.document_id}
    with pytest.raises(AppError):
        research.delete(gone.document_id)


def test_missing_and_outdated_index(research, db, tmp_path):
    research.ingest(info(), VOLUME)
    with pytest.raises(IndexProblem) as missing:
        research.search("volume")
    research.rebuild_index()
    other = WordEmbedder()
    other.name = "test:other"
    with pytest.raises(IndexProblem) as outdated:
        make_research(db, other, tmp_path / "index").search("volume")
    assert (missing.value.code, outdated.value.code) == ("INDEX_UNAVAILABLE", "INDEX_OUTDATED")


def test_only_maintainers_change_the_library(db, tmp_path):
    with pytest.raises(MaintainerOnly):
        make_research(db, WordEmbedder(), tmp_path).ingest(info(), VOLUME)


def test_scanned_pdf_is_reported(research):
    assert research.ingest(info(), pdf("", "")).status == "FAILED"


# ---- events
@pytest.fixture
def run_id(db, clock, session_id, router, defaults):
    load(db, clock, session_id, SAMPLES / "demo_executions.csv", is_synthetic=True)
    return make_analysis(db, router, clock, defaults).execute(session_id).run_id


@pytest.fixture
def events(db, router, clock, defaults):
    return make_events(db, router, clock, defaults.events, make_flags(db, False))


def add_event(db, **kw):
    row = t.HistoricalEvent(**{"name": "Crash", "category": "Test", "start_date": date(2020, 2, 19), "end_date": date(2020, 3, 23), "description": "x",
                               "source_references": ["https://example.org"], "is_active": True, **kw})
    with db.session() as s:
        s.add(row)
    return row.event_id


def test_both_periods_come_from_one_source(db, clock, session_id, run_id, defaults):
    class Recent(SampleFileSource):
        """The first choice, which has the user's period but not the event."""
        provider = "Recent only"

        def unsuitable(self, request):
            return "starts in 2024" if request.start.year < 2024 else super().unsuitable(request)
    recent, full = Recent(SAMPLES / "market"), SampleFileSource(SAMPLES / "market")
    event_id, flags = add_event(db), make_flags(db, True)

    def compare(*sources):
        return make_events(db, MarketDataRouter(sources, clock), clock, defaults.events, flags).execute(event_id, "MSFT", session_id, run_id)
    assert compare(recent, full).provider == "Offline sample"
    with pytest.raises(DataUnavailable) as e:
        compare(recent)
    assert "both periods" in e.value.message and "starts in 2024" in e.value.reasons[0]


def test_flag_blocks_the_service_not_only_the_page(db, events, session_id, run_id):
    event_id = add_event(db)
    with pytest.raises(FeatureDisabled):
        events.execute(event_id, "MSFT", session_id, run_id)
    with pytest.raises(MaintainerOnly):
        events.flags.set(True, False)
    events.flags.set(True, True)
    r = events.execute(event_id, "MSFT", session_id, run_id)
    assert r.event_period.trading_days == 24 and r.event_period.total_return_pct < -20 and r.event_period.relative_volume is None
    assert not r.overlaps_user_trades and any("does not predict" in x for x in r.limitations)
    with pytest.raises(DataUnavailable):
        events.execute(event_id, "AAPL", session_id, run_id)            # The sample has no AAPL prices for 2020


def test_event_without_a_source_cannot_be_active(db):
    with pytest.raises(IntegrityError):
        add_event(db, source_references=[])


# ---- tools
def test_tools_use_stored_results(db, events, router, clock, defaults, research, session_id, run_id):
    research.ingest(info(), VOLUME)
    research.rebuild_index()
    box = make_toolbox(db, make_analysis(db, router, clock, defaults), router, research, events)
    assert "historical_event_comparator" not in [x["function"]["name"] for x in box.schemas()]

    r = box.run("trade_efficiency_calculator", {"group_by": "strategy", "include_findings": True}, session_id, run_id)
    counts = {x["group"]["strategy"]: x["sample_size"] for x in r.data["metrics"] if x["metric_name"] == "trade_count"}
    assert r.ok and set(counts) == {"ORB-1", "MR-2", "DISC"} and sum(counts.values()) == 100 and r.data["finding_counts"]

    part = box.run("trade_efficiency_calculator", {"start_date": "2025-02-01"}, session_id, run_id)
    assert part.ok and part.data["period"]["start"] >= "2025-02-01"
    assert box.run("regime_alignment_checker", {}, session_id, run_id).ok

    market = box.run("market_data_retriever", {"symbol": "AAPL", "start_date": "2025-01-06", "end_date": "2025-01-10"}, session_id, run_id)
    assert market.ok and market.data["daily_bars"] == 4 and "Invented prices" in market.data["coverage"]     # Closed on 9 January 2025
    assert all(re.fullmatch(r"\d+\.\d{2,4}", market.data[k]) for k in ("first_open", "last_close", "highest", "lowest"))

    router.sources[0].fetch, original = (lambda request: replace(original(request), display_allowed=False)), router.sources[0].fetch
    hidden = box.run("market_data_retriever", {"symbol": "MSFT", "start_date": "2019-12-02", "end_date": "2019-12-06"}, session_id, run_id)
    assert hidden.ok and hidden.data["display_allowed"] is False and not [k for k in hidden.data if "close" in k or k == "bars"]

    found = box.run("financial_research_search", {"query": "closing auction volume"}, session_id, run_id)
    assert found.ok and found.citations[0]["citation"].startswith("Doe, J.")

    for name, args, code in [("trade_efficiency_calculator", {"session_id": "x"}, "INVALID_ARGUMENTS"), ("drop_tables", {}, "UNKNOWN_TOOL"),
                             ("strategy_knowledge_search", {"query": "stop loss"}, "NO_EVIDENCE"),
                             ("market_data_retriever", {"symbol": "AAPL", "request_type": "latest"}, "DATA_UNAVAILABLE"),
                             ("historical_event_comparator", {"event_name": "Crash", "symbol": "MSFT"}, "FEATURE_DISABLED")]:
        assert box.run(name, args, session_id, run_id).error_code == code, name


def test_results_for_one_symbol_match_the_stored_ones(db, events, router, clock, defaults, research, session_id, run_id):
    box = make_toolbox(db, make_analysis(db, router, clock, defaults), router, research, events)

    def ask(**args):
        r = box.run("trade_efficiency_calculator", args, session_id, run_id)
        assert r.ok, r.error
        return r.data

    def table(data, by=None):
        return {(x["group"][by] if by else None, x["metric_name"]): (x["value"], x["sample_size"]) for x in data["metrics"]}
    everything = ask(group_by="symbol")
    stored, peaks = table(everything, "symbol"), table(ask(group_by="peak_hour"), "peak_hour")
    count = {"PEAK": 0, "OFF_PEAK": 0}
    for symbol in ("AAPL", "MSFT", "TSLA"):
        assert {(symbol, name): v for (_, name), v in table(ask(symbol=symbol)).items()} == {k: v for k, v in stored.items() if k[0] == symbol}
        split = ask(symbol=symbol, group_by="peak_hour")
        assert split["symbol"] == symbol and split["basis"] == everything["basis"] and "15:00 to 16:00" in split["peak_hours"]["on_a_normal_day"]
        for side in count:
            count[side] += int(table(split, "peak_hour")[side, "trade_count"][0])
    assert count == {side: int(peaks[side, "trade_count"][0]) for side in count} and count["PEAK"] > 0
    with db.session() as s:
        assert len(repo.list_runs(s, session_id)) == 1                                            # Nothing was saved
        symbols = dict(s.execute(select(t.TradeRow.trade_id, t.TradeRow.symbol).where(t.TradeRow.run_id == run_id)).all())
        expected = sum(symbols.get(x) == "MSFT" for x in s.scalars(select(t.StrategyAudit.trade_id).where(t.StrategyAudit.run_id == run_id)))
    assert sum(ask(symbol="MSFT", include_findings=True)["finding_counts"].values()) == expected > 0


def test_one_symbol_keeps_the_period_and_explains_what_is_missing(db, events, router, clock, defaults, research, session_id, run_id):
    box = make_toolbox(db, make_analysis(db, router, clock, defaults), router, research, events)
    part = box.run("trade_efficiency_calculator", {"symbol": "MSFT", "start_date": "2025-02-01", "group_by": "peak_hour"}, session_id, run_id)
    assert part.ok and part.data["period"]["start"] >= "2025-02-01" and "not calculated for one symbol" in part.data["note"]
    small = {x["group"]["peak_hour"] for x in part.data["metrics"] if x["metric_name"] == "trade_count" and x["sample_size"] < defaults.sample.min_group}
    assert set(part.data.get("not_comparable", {}).get("groups", [])) == small
    for args, code in [({"symbol": "NVDA"}, "NO_DATA"), ({"symbol": "MSFT", "group_by": "regime"}, "INVALID_ARGUMENTS"), ({"symbol": "msft; drop"}, "INVALID_ARGUMENTS")]:
        assert box.run("trade_efficiency_calculator", args, session_id, run_id).error_code == code
    assert box.run("trade_efficiency_calculator", {"symbol": "MSFT"}, session_id, None).error_code == "NO_RUN"
    saved = make_analysis(db, router, clock, defaults).execute(session_id, filters=AnalysisFilter(symbols=("AAPL",), end=date(2025, 2, 1))).run_id
    assert box.run("trade_efficiency_calculator", {"symbol": "MSFT"}, session_id, saved).error_code == "NO_DATA"           # The run's own filter still applies
    kept = box.run("trade_efficiency_calculator", {"symbol": "AAPL"}, session_id, saved)
    assert kept.ok and kept.data["period"]["end"] <= "2025-02-01"


# ---- slippage against its expected cost
@pytest.fixture
def priced(db, clock, session_id, router, defaults, research, events, order_cost):
    """A run with expected costs, and the tools for it."""
    load(db, clock, session_id, SAMPLES / "demo_executions.csv", is_synthetic=True)
    analysis = make_analysis(db, router, clock, defaults, order_cost)
    run_id, box = analysis.execute(session_id).run_id, make_toolbox(db, analysis, router, research, events, order_cost)

    def ask(name="trade_efficiency_calculator", **args):
        r = box.run(name, args, session_id, run_id)
        assert r.ok, r.error
        return r.data
    return SimpleNamespace(ask=ask, box=box, run_id=run_id)


def test_slippage_comes_with_its_expected_cost_and_normal_range(priced):
    data = priced.ask(metric_names=["arrival_slippage_bps"])
    rows = {x["metric_name"]: x for x in data["metrics"]}
    assert set(rows) == set(SLIPPAGE)
    cost, half, excess = (Decimal(rows[k]["value"]) for k in ("expected_cost_bps", "slippage_range_bps", "excess_slippage_bps"))
    judged = rows["excess_slippage_bps"]
    for field, value in (("expected_cost_bps", cost), ("slippage_bps", cost + excess), ("normal_from_bps", cost - half), ("normal_to_bps", cost + half)):
        assert abs(Decimal(judged[field]) - value) <= Decimal("0.02"), field
    verdict = "WITHIN_NORMAL" if abs(excess) <= half else "ABOVE_NORMAL" if excess > 0 else "BELOW_NORMAL"
    assert [w for w in judged["warnings"] if w in VERDICTS] == [verdict]
    text = data["slippage_reference"]
    assert "ten US brokers, August to October 2026" in text and "OTHER_PERIOD: some trades" in text and "FIXED_SCALE" not in text        # These trades are from 2025
    assert "slippage_reference" not in priced.ask(metric_names=["win_rate"])


def test_a_win_rate_comes_with_the_size_of_the_wins_and_losses(priced):
    """Alone it does not say whether the trades paid. In a split every figure is repeated for each group, so there only the figure asked for is given."""
    assert {x["metric_name"] for x in priced.ask(metric_names=["win_rate"])["metrics"]} == set(OUTCOMES)
    assert {x["metric_name"] for x in priced.ask(metric_names=["win_rate"], group_by="broker")["metrics"]} == {"win_rate"}
    assert {x["metric_name"] for x in priced.ask(metric_names=["max_drawdown"])["metrics"]} == {"max_drawdown"}


def test_groups_come_with_the_chance_of_their_difference(priced, db):
    for by in ("broker", "peak_hour"):
        data = priced.ask(group_by=by)
        found = {(x["group"][by], x["metric_name"]) for x in data["metrics"]}                   # Every row belongs to a group
        assert len({g for g, _ in found}) == 2 and {(g, name) for g, _ in found for name in (*SLIPPAGE, "efficiency_score")} <= found
        with db.session() as s:
            m = t.ExecutionMetric
            row = s.scalars(select(m).where(m.run_id == priced.run_id, m.metric_name == "group_difference_chance", m.group_by == by)).one()
            value, trades = row.value, row.sample_size
        difference = data["difference_between_groups"]
        assert (difference["chance_percent"], difference["trades"]) == (f"{value:.1f}", trades) and ("may be only chance" in difference["reading"]) == (value >= 5)
        assert "not_comparable" not in data
    assert "difference_between_groups" not in priced.ask() and priced.ask("regime_alignment_checker")["difference_between_groups"]["chance_percent"]
    split = priced.ask(symbol="MSFT", group_by="peak_hour")
    small = split.get("not_comparable", {}).get("groups", [])
    assert (split["difference_between_groups"]["chance_percent"] is None) == bool(small)
    late = priced.ask(start_date="2025-03-06", group_by="broker")                                # Only three trades are left
    assert late["not_comparable"] and "It is not known" in late["difference_between_groups"]["reading"]


def test_trades_in_one_symbol_are_compared_one_by_one(priced, db):
    trades = priced.ask(symbol="TSLA")["slippage_of_single_trades"]
    m, x = t.ExecutionMetric, t.TradeRow
    with db.session() as s:
        stored = s.execute(select(m.metric_name, m.value, m.warnings).join(x, x.trade_id == m.trade_id).where(
            x.run_id == priced.run_id, x.symbol == "TSLA", x.status == "CLOSED", m.value.is_not(None))).all()
    verdicts = Counter(w for name, _, warnings in stored if name == "excess_slippage_bps" for w in warnings if w in VERDICTS)
    assert {v: trades[v] for v in VERDICTS} == {v: verdicts[v] for v in VERDICTS} and trades["trades_with_expected_cost"] == sum(verdicts.values()) > 0
    assert Decimal(trades["excess_cost_usd"]) == round(sum(value for name, value, _ in stored if name == "excess_cost_usd"), 2)
    outside = trades["largest_outside_normal"]
    assert len(outside) == min(5, sum(verdicts.values()) - verdicts["WITHIN_NORMAL"])
    for one in outside:
        inside = Decimal(one["normal_from_bps"]) <= Decimal(one["slippage_bps"]) <= Decimal(one["normal_to_bps"])
        assert not inside and one["verdict"] in ("ABOVE_NORMAL", "BELOW_NORMAL")
    assert "9 of 10 ordinary fills" in trades["reference"] and "slippage_of_single_trades" not in priced.ask(symbol="TSLA", metric_names=["win_rate"])


def test_a_few_trades_are_described_one_by_one(priced, db):
    """Also those within the normal range, with the facts that the panel of the blotter shows."""
    x, m = t.TradeRow, t.ExecutionMetric
    with db.session() as s:
        rows = s.scalars(select(x).where(x.run_id == priced.run_id, x.symbol == "TSLA").order_by(x.exit_trade_date.desc(), x.entry_at)).all()
        wanted = sorted((r for r in rows if r.exit_trade_date >= rows[2].exit_trade_date), key=lambda r: r.entry_at)
        stored = {(r.trade_id, r.metric_name): r for r in s.scalars(select(m).where(m.trade_id.in_([r.trade_id for r in wanted])))}
    assert 3 <= len(wanted) <= FEW_TRADES < len(rows)
    data = priced.ask(symbol="TSLA", start_date=str(wanted[0].exit_trade_date))
    assert len(data["trades"]) == len(wanted) and "largest_outside_normal" not in data["slippage_of_single_trades"] and "not a signal" in data["note"]
    for shown, row in zip(data["trades"], wanted):
        assert (shown["direction"], shown["broker"], shown["strategy"]) == (row.direction, row.broker, row.strategy_id)
        for name, value in (("shares", row.quantity), ("average_entry_price_usd", row.avg_entry), ("average_exit_price_usd", row.avg_exit), ("net_pnl_usd", row.net_pnl), ("fees_usd", row.fees)):
            assert abs(Decimal(shown[name]) - value) <= Decimal("0.005"), name
        for name, metric in (("slippage_bps", "arrival_slippage_bps"), ("expected_cost_bps", "expected_cost_bps"), *zip(SCORES, SCORES)):
            value = stored[row.trade_id, metric].value
            assert (shown[name] is None) == (value is None) and (value is None or abs(Decimal(shown[name]) - value) <= Decimal("0.01")), name
        assert ("normal_from_bps" in shown) == (shown.get("verdict") in VERDICTS) != bool(shown.get("why_not_compared"))
    assert "trades" not in priced.ask(symbol="TSLA") and priced.ask(symbol="TSLA", start_date=str(wanted[0].exit_trade_date), metric_names=["win_rate"])["trades"]


def test_open_and_later_trades_are_explained(db, clock, session_id, router, defaults, research, events, tmp_path):
    """1,000 GM were bought and 700 sold. The trade has no result yet, but it is there. The trade in KO came after the analysis."""
    def add(name, *rows):
        (tmp_path / name).write_text("exec_id,symbol,side,quantity,price,executed_at,fees,broker,strategy_id\n" + "\n".join(rows), encoding="utf-8")
        load(db, clock, session_id, tmp_path / name)
    add("a.csv", "1,GM,BUY,1000,10.00,2026-12-21 10:00:00,1,X,S", "2,GM,SELL,700,12.505,2026-12-21 11:00:00,1,X,S", "3,F,BUY,100,0.1234,2026-12-21 15:30:00,1,X,S",
        "4,F,SELL,100,0.2,2026-12-22 11:00:00,1,X,S")
    analysis = make_analysis(db, router, clock, defaults)
    run_id, box = analysis.execute(session_id).run_id, make_toolbox(db, analysis, router, research, events)
    add("b.csv", "5,KO,BUY,100,70,2026-12-22 10:00:00,1,X,S", "6,KO,SELL,100,71,2026-12-22 11:00:00,1,X,S")

    def ask(symbol, **more):
        return box.run("trade_efficiency_calculator", {"symbol": symbol, **more}, session_id, run_id)
    gm = ask("GM")
    assert gm.ok and gm.data["metrics"] == [] and gm.data["period"] == {"start": None, "end": None} and "trades" not in gm.data and "no final result yet" in gm.data["note"]
    assert gm.data["open_trades"] == [{
        "direction": "LONG", "shares": "1000", "shares_still_open": "300", "entry_new_york": "2026-12-21 10:00", "average_entry_price_usd": "10.00",
        "gross_pnl_of_the_closed_part_usd": "1753.50", "broker": "X", "strategy": "S"}]
    assert all(ask("GM", group_by=by, include_findings=True).ok for by in ("peak_hour", "broker"))
    f = ask("F").data
    assert "open_trades" not in f and len(f["trades"]) == 1 and next(x for x in f["metrics"] if x["metric_name"] == "trade_count")["value"] == "1"
    known = {"shares": "100", "entry_new_york": "2026-12-21 15:30", "average_entry_price_usd": "0.1234", "average_exit_price_usd": "0.20", "gross_pnl_usd": "7.66", "fees_usd": "2.00",
             "net_pnl_usd": "5.66", "entered_in_peak_hours": True, "slippage_bps": None, "efficiency_score": None}
    assert f["trades"][0].items() >= known.items() and f["trades"][0]["why_not_compared"]
    later, never = ask("KO"), ask("NVDA")
    assert later.error_code == never.error_code == "NO_DATA" and "A new analysis can include them." in later.error and "blotter" not in never.error


def test_runs_without_expected_costs_say_why(priced, db, events, router, clock, defaults, research, session_id):
    analysis = make_analysis(db, router, clock, defaults)
    without, box = analysis.execute(session_id).run_id, make_toolbox(db, analysis, router, research, events)
    data = box.run("trade_efficiency_calculator", {}, session_id, without).data
    assert data["slippage_reference"].startswith("No expected cost is available") and next(x for x in data["metrics"] if x["metric_name"] == "expected_cost_bps")["value"] is None
    assert box.run("order_cost_estimator", {"symbol": "MSFT"}, session_id, without).error_code == "NOT_AVAILABLE"
    with db.session() as s:                                         # As a run that was calculated by an earlier version of the app
        s.execute(delete(t.ExecutionMetric).where(t.ExecutionMetric.run_id == priced.run_id, t.ExecutionMetric.metric_name.in_((*SLIPPAGE[1:], "group_difference_chance"))))
    old = priced.ask(group_by="broker")
    assert "Run the analysis again" in old["slippage_reference"] and old["difference_between_groups"]["chance_percent"] is None
    single = priced.ask(symbol="MSFT")["slippage_of_single_trades"]
    assert single["trades_with_expected_cost"] == 0 and single["excess_cost_usd"] is None and "Run the analysis again" in single["reference"]


def test_order_costs_need_no_run_and_come_from_the_daily_prices(router, events, order_cost, monkeypatch):
    monkeypatch.setattr(order_cost_tool, "datetime", SimpleNamespace(now=lambda tz: datetime(2025, 3, 10, 12, tzinfo=tz)))            # The sample prices end on 7 March 2025
    box = Toolbox(None, None, None, router, None, events, order_cost)
    bars = router.daily_range("TSLA", date(2025, 2, 3), date(2025, 3, 7)).bars
    last, usual = bars[-1], median(float(b.close * b.volume) for b in bars[-20:])
    for _ in range(2):                                              # The second answer comes from the cache
        r = box.run("order_cost_estimator", {"symbol": "TSLA", "quantity": 100}, None, None)
        known = r.data["calculated_from"]
        assert (known["price_usd"], known["price_from"], known["trading_days_used"]) == (f"{last.close:.2f}", f"last daily close, {last.start.date()}", 20)
        assert Decimal(r.data["order"]["value_usd"]) == round(100 * last.close, 2) and known["usual_daily_volume"] == f"${float(f'{usual:.3g}') / 1e9:g} billion"
    missing = box.run("order_cost_estimator", {"symbol": "CROX"}, None, None)
    assert missing.error_code == "DATA_UNAVAILABLE" and missing.error.startswith("The prices of CROX are not available")         # The sample has three stocks


def test_an_answer_about_slippage_through_the_claude_package(priced, api, session_id):
    judged = next(x for x in priced.ask()["metrics"] if x["metric_name"] == "excess_slippage_bps")
    api.answer = ("Your slippage was {slippage_bps} bps. Such orders usually cost {expected_cost_bps} bps at ten US brokers, and 9 of 10 ordinary fills lie between {normal_from_bps} "
                  "and {normal_to_bps} bps.").format(**judged)
    models = make_chat_models(Settings(database_url="postgresql+psycopg://unused", llm_provider="anthropic", llm_api_key="not-a-real-key", llm_base_url=api.url,
                                       llm_model="claude-opus-5-6"))
    state = Assistant(models, priced.box).answer("Was my slippage normal?", session_id, priced.run_id)
    assert state["problems"] == [] and state["grounding_status"] == "PASSED" and state["final_response"] == api.answer
    offered = {x["name"]: x["input_schema"] for x in api.requests[1][2]["tools"]}
    assert offered["order_cost_estimator"]["required"] == ["symbol"] and len(offered) == 6            # The comparison with past events is switched off


def test_a_weaker_match_is_found_only_on_request(research):
    research.ingest(info(), VOLUME)
    research.rebuild_index()
    research.min_similarity = 1.1           # Nothing can reach this, so the assistant gets nothing
    assert research.search("volume") == [] and research.search("volume", min_similarity=0.0)
