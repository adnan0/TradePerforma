import hashlib
from dataclasses import replace
from datetime import date

import numpy as np
import pymupdf
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from test_import_and_run import load

from trade_performer.agent.tools.toolbox import Toolbox
from trade_performer.application.errors import AppError, DataUnavailable, FeatureDisabled, IndexProblem, MaintainerOnly
from trade_performer.application.use_cases.compare_event import CompareHistoricalEvent, FeatureFlags
from trade_performer.application.use_cases.research import DocumentInfo, Research
from trade_performer.application.use_cases.run_analysis import AnalysisFilter, RunAnalysis
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.market_data.sources import SampleFileSource
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t

SAMPLES = ROOT / "data" / "samples"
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
    return Research(db, WordEmbedder(), tmp_path / "index", is_maintainer=True)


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
        Research(db, other, tmp_path / "index").search("volume")
    assert (missing.value.code, outdated.value.code) == ("INDEX_UNAVAILABLE", "INDEX_OUTDATED")


def test_only_maintainers_change_the_library(db, tmp_path):
    with pytest.raises(MaintainerOnly):
        Research(db, WordEmbedder(), tmp_path).ingest(info(), VOLUME)


def test_scanned_pdf_is_reported(research):
    assert research.ingest(info(), pdf("", "")).status == "FAILED"


# ---- events
@pytest.fixture
def run_id(db, clock, session_id, router, defaults):
    load(db, clock, session_id, SAMPLES / "demo_executions.csv", is_synthetic=True)
    return RunAnalysis(db, router, clock, defaults).execute(session_id).run_id


@pytest.fixture
def events(db, router, clock, defaults):
    return CompareHistoricalEvent(db, router, clock, defaults.events, FeatureFlags(db, False))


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
    event_id, flags = add_event(db), FeatureFlags(db, True)

    def compare(*sources):
        return CompareHistoricalEvent(db, MarketDataRouter(sources, clock), clock, defaults.events, flags).execute(event_id, "MSFT", session_id, run_id)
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
    box = Toolbox(db, RunAnalysis(db, router, clock, defaults), router, research, events)
    assert "historical_event_comparator" not in [x["function"]["name"] for x in box.schemas()]

    r = box.run("trade_efficiency_calculator", {"group_by": "strategy", "include_findings": True}, session_id, run_id)
    counts = {x["group"]["strategy"]: x["sample_size"] for x in r.data["metrics"] if x["metric_name"] == "trade_count"}
    assert r.ok and set(counts) == {"ORB-1", "MR-2", "DISC"} and sum(counts.values()) == 100 and r.data["finding_counts"]

    part = box.run("trade_efficiency_calculator", {"start_date": "2025-02-01"}, session_id, run_id)
    assert part.ok and part.data["period"]["start"] >= "2025-02-01"
    assert box.run("regime_alignment_checker", {}, session_id, run_id).ok

    market = box.run("market_data_retriever", {"symbol": "AAPL", "start_date": "2025-01-06", "end_date": "2025-01-10"}, session_id, run_id)
    assert market.ok and market.data["daily_bars"] == 4 and "Kaggle" in market.data["coverage"]     # Closed on 9 January 2025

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
    box = Toolbox(db, RunAnalysis(db, router, clock, defaults), router, research, events)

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
    box = Toolbox(db, RunAnalysis(db, router, clock, defaults), router, research, events)
    part = box.run("trade_efficiency_calculator", {"symbol": "MSFT", "start_date": "2025-02-01", "group_by": "peak_hour"}, session_id, run_id)
    assert part.ok and part.data["period"]["start"] >= "2025-02-01" and "not calculated for one symbol" in part.data["note"]
    small = {x["group"]["peak_hour"] for x in part.data["metrics"] if x["metric_name"] == "trade_count" and x["sample_size"] < defaults.sample.min_group}
    assert set(part.data.get("not_comparable", {}).get("groups", [])) == small
    for args, code in [({"symbol": "NVDA"}, "NO_DATA"), ({"symbol": "MSFT", "group_by": "regime"}, "INVALID_ARGUMENTS"), ({"symbol": "msft; drop"}, "INVALID_ARGUMENTS")]:
        assert box.run("trade_efficiency_calculator", args, session_id, run_id).error_code == code
    assert box.run("trade_efficiency_calculator", {"symbol": "MSFT"}, session_id, None).error_code == "NO_RUN"
    saved = RunAnalysis(db, router, clock, defaults).execute(session_id, filters=AnalysisFilter(symbols=("AAPL",), end=date(2025, 2, 1))).run_id
    assert box.run("trade_efficiency_calculator", {"symbol": "MSFT"}, session_id, saved).error_code == "NO_DATA"           # The run's own filter still applies
    kept = box.run("trade_efficiency_calculator", {"symbol": "AAPL"}, session_id, saved)
    assert kept.ok and kept.data["period"]["end"] <= "2025-02-01"


def test_a_weaker_match_is_found_only_on_request(research):
    research.ingest(info(), VOLUME)
    research.rebuild_index()
    research.min_similarity = 1.1           # Nothing can reach this, so the assistant gets nothing
    assert research.search("volume") == [] and research.search("volume", min_similarity=0.0)
