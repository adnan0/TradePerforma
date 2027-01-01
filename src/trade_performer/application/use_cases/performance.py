"""The stored analyses of a session, and the choice of trades for a new one. Nothing is calculated here: `RunAnalysis` and `ReadRuns` do that."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import UUID

from trade_performer.domain.enums import TradeStatus
from trade_performer.domain.models import Trade

from ..errors import InvalidEntry, NotFound
from ..ports.trades import ImportInfo
from .blotter import Blotter
from .read_run import ReadRuns, RunView, is_outdated
from .run_analysis import AnalysisFilter, RunAnalysis
from .trade_ticket import TICKET


@dataclass(frozen=True, slots=True)
class OpenedAnalysis:
    view: RunView
    is_outdated: bool                                   # Trades were added after it


@dataclass(frozen=True, slots=True)
class Choices:
    """What a new analysis can be limited to."""
    files: list[ImportInfo]                             # Only those with trades, the latest first
    tickets: int                                        # Trades entered by hand are one choice together
    symbols: list[str]
    strategies: list[str]
    brokers: list[str]
    first_day: date | None                              # None: the session has no fill
    last_day: date | None


@dataclass(frozen=True, slots=True)
class Selection:
    files: tuple[UUID, ...] | None = None               # None: all
    with_tickets: bool = True
    filters: AnalysisFilter = field(default_factory=AnalysisFilter)
    starting_equity: Decimal | None = None
    loss_limit: Decimal | None = None                   # For one trade


class Performance:
    def __init__(self, blotter: Blotter, runs: ReadRuns, analysis: RunAnalysis):
        self._blotter, self._runs, self._analysis = blotter, runs, analysis

    def open(self, session_id: UUID, run_id: UUID) -> OpenedAnalysis:
        view = self._runs.view(session_id, run_id)
        return OpenedAnalysis(view, is_outdated(view.run, self._blotter.imports(session_id)))

    def choices(self, session_id: UUID) -> Choices:
        sources, fills = self._sources(session_id), self._blotter.fills(session_id)
        days = [e.trade_date for e in fills]
        return Choices([i for i in sources if i.profile != TICKET], sum(i.profile == TICKET for i in sources), sorted({e.symbol for e in fills}),
                       sorted({e.strategy_id for e in fills if e.strategy_id}), sorted({e.broker for e in fills if e.broker}), min(days, default=None),
                       max(days, default=None))

    def matching(self, session_id: UUID, chosen: Selection) -> list[Trade]:
        """The trades that an analysis with this selection would have. Nothing is saved."""
        return self._analysis.matching(session_id, self._chosen_sources(session_id, chosen), chosen.filters)

    def start(self, session_id: UUID, chosen: Selection) -> UUID:
        """Store an analysis of these trades and return its ID."""
        if not any(x.status is TradeStatus.CLOSED for x in self.matching(session_id, chosen)):
            raise InvalidEntry("No closed trade matches this selection, and open trades have no result yet.")
        rules = {"rules": {"max_loss_per_trade": str(chosen.loss_limit)}} if chosen.loss_limit else None
        return self._analysis.execute(session_id, self._chosen_sources(session_id, chosen), filters=chosen.filters, overrides=rules,
                                      starting_equity=chosen.starting_equity or None).run_id

    def _sources(self, session_id: UUID) -> list[ImportInfo]:
        return [i for i in self._blotter.imports(session_id) if i.accepted_count]

    def _chosen_sources(self, session_id: UUID, chosen: Selection) -> list[UUID]:
        sources = self._sources(session_id)
        files = {i.import_id for i in sources if i.profile != TICKET}
        if missing := set(chosen.files or ()) - files:
            raise NotFound(f"{len(missing)} of the chosen files {'is' if len(missing) == 1 else 'are'} not in this session any more.")
        wanted = files if chosen.files is None else set(chosen.files)
        return [i.import_id for i in sources if i.import_id in wanted or (i.profile == TICKET and chosen.with_tickets)]
