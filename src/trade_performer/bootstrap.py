"""Build the application from its settings. This is the only place where the parts are connected."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from .agent.graph import Assistant
from .agent.tools.toolbox import Toolbox
from .application.ports.research import Embedder
from .application.use_cases.ask_assistant import AskAssistant
from .application.use_cases.blotter import Blotter
from .application.use_cases.blotter_desk import BlotterDesk
from .application.use_cases.compare_event import CompareHistoricalEvent, FeatureFlags
from .application.use_cases.import_fix import ImportFix
from .application.use_cases.import_trades import ImportTrades
from .application.use_cases.overview import Overview
from .application.use_cases.performance import Performance
from .application.use_cases.read_run import ReadRuns
from .application.use_cases.research import Research, index_settings
from .application.use_cases.run_analysis import RunAnalysis
from .application.use_cases.sessions import Sessions
from .application.use_cases.trade_ticket import TradeTickets
from .domain.services.order_cost import OrderCostModel
from .domain.services.sessions import SessionClock
from .infrastructure.config.settings import Settings, get_settings, load_analysis_defaults, load_symbol_map
from .infrastructure.ingestion.pdf_text import extract
from .infrastructure.ingestion.tabular import read_table
from .infrastructure.llm.budget import Budget
from .infrastructure.llm.chat import make_chat_models
from .infrastructure.llm.embeddings import make_embedder
from .infrastructure.market_data.router import MarketDataRouter
from .infrastructure.market_data.sources import (
    AlpacaLatest,
    SampleFileSource,
    TwelveDataSource,
    alpaca_sources,
    databento_sources,
)
from .infrastructure.models.order_cost_files import load_order_cost_model
from .infrastructure.persistence.conversation_store import SqlConversationStore
from .infrastructure.persistence.database import Database
from .infrastructure.persistence.event_store import SqlEventStore, SqlFlagStore
from .infrastructure.persistence.repository import SqlBarCache
from .infrastructure.persistence.research_store import SqlResearchStore
from .infrastructure.persistence.run_store import SqlRunStore
from .infrastructure.persistence.session_store import SqlSessionStore
from .infrastructure.persistence.trade_store import SqlTradeStore
from .infrastructure.vector_store.faiss_index import FaissIndex

log = logging.getLogger(__name__)


@dataclass(slots=True)
class App:
    settings: Settings
    db: Database
    clock: SessionClock
    router: MarketDataRouter
    order_cost: OrderCostModel | None                   # None: its files are missing. Everything else still works
    import_trades: ImportTrades
    import_fix: ImportFix
    tickets: TradeTickets
    blotter: Blotter
    run_analysis: RunAnalysis
    runs: ReadRuns
    research: Research
    flags: FeatureFlags
    events: CompareHistoricalEvent
    toolbox: Toolbox
    ask: AskAssistant
    budget: Budget
    sessions: Sessions
    desk: BlotterDesk
    overview: Overview
    performance: Performance


def make_router(s: Settings, db: Database, clock: SessionClock) -> MarketDataRouter:
    """The first source that has the prices is used: the whole market from Alpaca, which is free, then Databento, Twelve Data, and the files on this computer."""
    online, alpaca = not s.market_data_offline, None
    if online and s.alpaca_api_key and s.alpaca_secret_key:
        alpaca = s.alpaca_api_key.get_secret_value(), s.alpaca_secret_key.get_secret_value()
    sources: list = alpaca_sources(*alpaca) if alpaca else []
    if online and s.databento_api_key:
        sources += databento_sources(s.databento_api_key.get_secret_value())
    if online and s.twelve_data_api_key:
        sources.append(TwelveDataSource(s.twelve_data_api_key.get_secret_value()))
    if s.market_sample_dir:
        sample = SampleFileSource(s.path(s.market_sample_dir))
        if sample.has_prices:
            sources.append(sample)
        else:
            log.warning("There are no offline prices in %s. scripts/prepare_sample_market_data.py makes them.", s.market_sample_dir)
    return MarketDataRouter(sources, clock, SqlBarCache(db), AlpacaLatest(*alpaca) if alpaca else None, load_symbol_map(s.path(s.symbol_map_path)))


def make_research(db: Database, embedder: Embedder, folder: Path, *, is_maintainer: bool = False, min_similarity: float = 0.0) -> Research:
    """The documents are in the database, and their search index is in this folder."""
    return Research(SqlResearchStore(db), FaissIndex(folder, index_settings(embedder)), embedder, extract, is_maintainer=is_maintainer, min_similarity=min_similarity)


def build(s: Settings) -> App:
    db = Database(s.database_url.get_secret_value())
    trades, runs = SqlTradeStore(db), SqlRunStore(db)
    defaults = load_analysis_defaults(s.path(s.analysis_defaults_path))
    clock = SessionClock(defaults.session)
    router, order_cost = make_router(s, db, clock), load_order_cost_model(s.path(s.order_cost_path))
    analysis, import_fix, blotter = RunAnalysis(trades, runs, router, clock, defaults, order_cost), ImportFix(trades, clock, s.upload_max_mb), Blotter(trades, clock)
    read_runs = ReadRuns(runs)
    research = make_research(db, make_embedder(s), s.path(s.faiss_index_path), is_maintainer=s.is_maintainer, min_similarity=s.min_similarity)
    flags = FeatureFlags(SqlFlagStore(db), s.historical_event_comparison_enabled)
    events = CompareHistoricalEvent(SqlEventStore(db), runs, router, clock, defaults.events, flags)
    toolbox, budget = Toolbox(runs, trades, analysis, router, research, events, order_cost), Budget(db, s.llm_model, s.llm_daily_budget, s.llm_total_budget)
    return App(
        settings=s, db=db, clock=clock, router=router, order_cost=order_cost, import_trades=ImportTrades(trades, read_table, clock, s.upload_max_mb), import_fix=import_fix,
        tickets=TradeTickets(trades, import_fix, s.app_timezone), blotter=blotter, run_analysis=analysis, runs=read_runs, research=research, flags=flags, events=events,
        toolbox=toolbox, ask=AskAssistant(SqlConversationStore(db), runs, lambda: Assistant(make_chat_models(s, budget), toolbox), budget.check), budget=budget,
        sessions=Sessions(SqlSessionStore(db), s.is_maintainer), desk=BlotterDesk(blotter, analysis),
        overview=Overview(blotter, read_runs), performance=Performance(blotter, read_runs, analysis))


def start() -> App:
    """The application with the settings of this computer, from the .env file and the environment."""
    return build(get_settings())
