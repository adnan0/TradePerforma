"""The use cases as `bootstrap` connects them, for tests that choose the database, the prices, and the settings themselves."""
from trade_performer.agent.tools.toolbox import Toolbox
from trade_performer.application.use_cases.ask_assistant import AskAssistant
from trade_performer.application.use_cases.blotter import Blotter
from trade_performer.application.use_cases.compare_event import CompareHistoricalEvent, FeatureFlags
from trade_performer.application.use_cases.import_fix import ImportFix
from trade_performer.application.use_cases.import_trades import ImportTrades
from trade_performer.application.use_cases.read_run import ReadRuns
from trade_performer.application.use_cases.run_analysis import RunAnalysis
from trade_performer.application.use_cases.trade_ticket import TradeTickets
from trade_performer.bootstrap import make_research
from trade_performer.infrastructure.ingestion.tabular import read_table
from trade_performer.infrastructure.persistence.conversation_store import SqlConversationStore
from trade_performer.infrastructure.persistence.event_store import SqlEventStore, SqlFlagStore
from trade_performer.infrastructure.persistence.run_store import SqlRunStore
from trade_performer.infrastructure.persistence.trade_store import SqlTradeStore

__all__ = ["load_run", "make_analysis", "make_ask", "make_blotter", "make_events", "make_flags", "make_import_fix", "make_import_trades", "make_research", "make_runs",
           "make_tickets", "make_toolbox"]


def make_import_trades(db, clock, *args):
    return ImportTrades(SqlTradeStore(db), read_table, clock, *args)


def make_import_fix(db, clock, *args):
    return ImportFix(SqlTradeStore(db), clock, *args)


def make_tickets(db, import_fix, *args, **kw):
    return TradeTickets(SqlTradeStore(db), import_fix, *args, **kw)


def make_blotter(db, clock):
    return Blotter(SqlTradeStore(db), clock)


def make_analysis(db, router, *args):
    return RunAnalysis(SqlTradeStore(db), SqlRunStore(db), router, *args)


def make_runs(db):
    return ReadRuns(SqlRunStore(db))


def load_run(db, session_id, run_id):
    return make_runs(db).view(session_id, run_id)


def make_flags(db, initial):
    return FeatureFlags(SqlFlagStore(db), initial)


def make_events(db, router, *args):
    return CompareHistoricalEvent(SqlEventStore(db), SqlRunStore(db), router, *args)


def make_toolbox(db, *args):
    return Toolbox(SqlRunStore(db), SqlTradeStore(db), *args)


def make_ask(db, *args):
    return AskAssistant(SqlConversationStore(db), SqlRunStore(db), *args)
