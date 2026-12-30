"""Build the application from its settings. This is the only place where the parts are connected."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .agent.graph import Assistant
from .agent.tools.toolbox import Toolbox
from .application.use_cases.ask_assistant import AskAssistant
from .application.use_cases.blotter import Blotter
from .application.use_cases.compare_event import CompareHistoricalEvent, FeatureFlags
from .application.use_cases.import_fix import ImportFix
from .application.use_cases.import_trades import ImportTrades
from .application.use_cases.research import Research
from .application.use_cases.run_analysis import RunAnalysis
from .application.use_cases.trade_ticket import TradeTickets
from .domain.services.order_cost import OrderCostModel
from .domain.services.sessions import SessionClock
from .infrastructure.config.settings import Settings, load_analysis_defaults, load_symbol_map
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
from .infrastructure.persistence.database import Database
from .infrastructure.persistence.repository import SqlBarCache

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
    research: Research
    flags: FeatureFlags
    events: CompareHistoricalEvent
    toolbox: Toolbox
    ask: AskAssistant
    budget: Budget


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


def build(s: Settings) -> App:
    db = Database(s.database_url.get_secret_value())
    defaults = load_analysis_defaults(s.path(s.analysis_defaults_path))
    clock = SessionClock(defaults.session)
    router, order_cost = make_router(s, db, clock), load_order_cost_model(s.path(s.order_cost_path))
    analysis, import_fix = RunAnalysis(db, router, clock, defaults, order_cost), ImportFix(db, clock, s.upload_max_mb)
    research = Research(db, make_embedder(s), s.path(s.faiss_index_path), is_maintainer=s.is_maintainer, min_similarity=s.min_similarity)
    flags = FeatureFlags(db, s.historical_event_comparison_enabled)
    events = CompareHistoricalEvent(db, router, clock, defaults.events, flags)
    toolbox = Toolbox(db, analysis, router, research, events, order_cost)
    budget = Budget(db, s.llm_model, s.llm_daily_budget, s.llm_total_budget)
    return App(s, db, clock, router, order_cost, ImportTrades(db, clock, s.upload_max_mb), import_fix, TradeTickets(db, import_fix, s.app_timezone),
               Blotter(db, clock), analysis, research, flags, events, toolbox, AskAssistant(db, lambda: Assistant(make_chat_models(s, budget), toolbox), budget.check), budget)
