"""The blotter as a page needs it: every trade with its findings, one trade with its analysis, and an analysis of several chosen trades.
Nothing is calculated here. It puts together what `Blotter` and `RunAnalysis` say, so that every website asks in the same way."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from threading import Lock
from uuid import UUID

from trade_performer.domain.enums import PnlBasis, TradeStatus
from trade_performer.domain.services.metrics import choose_basis

from ..errors import AppError, InvalidEntry, NotFound
from .blotter import Blotter, BlotterRow, Record
from .run_analysis import AnalysisFilter, RunAnalysis, TradeAnalysis, TradeCheck


@dataclass(frozen=True, slots=True)
class BlotterView:
    rows: list[BlotterRow]
    checks: dict[str, TradeCheck]                       # By the key of a row. Empty when the check failed
    net: bool                                           # False: at least one trade has unknown fees, so all results are shown gross
    problem: AppError | None = None                     # Why the trades could not be checked

    def find(self, fill: str) -> BlotterRow:
        """The trade that this fill opened, or the one that it belongs to."""
        found = (next((r for r in self.rows if r.key == fill), None)
                 or next((r for r in self.rows if fill in {str(f.execution.execution_id) for f in r.fills}), None))
        if found is None:
            raise NotFound("This trade is not in the blotter any more.")
        return found

    def of_import(self, import_id: UUID) -> list[tuple[BlotterRow, TradeCheck]]:
        """The trades that an import brought or changed, as far as they were checked."""
        return [(r, self.checks[r.key]) for r in self.rows if r.key in self.checks and any(i.import_id == import_id for i in r.imports)]


@dataclass(frozen=True, slots=True)
class OpenedTrade:
    row: BlotterRow
    check: TradeCheck | None
    net: bool
    analysis: TradeAnalysis | None = None               # None for a sell that closes nothing, or when it could not be calculated
    problem: AppError | None = None


class BlotterDesk:
    def __init__(self, blotter: Blotter, analysis: RunAnalysis):
        self._blotter, self._analysis = blotter, analysis
        self._one_at_a_time = Lock()

    def view(self, session_id: UUID) -> BlotterView:
        rows, checks, problem = self._blotter.rows(session_id), {}, None
        trades = [r.trade for r in rows if r.trade]
        with self._one_at_a_time:                       # Two requests at once would load the same prices twice, and some providers charge for them
            try:
                checks = self._analysis.check(session_id, trades, [r.fills[0] for r in rows if r.trade is None])
            except AppError as exc:
                problem = exc
        return BlotterView(rows, checks, choose_basis(trades) is PnlBasis.NET, problem)

    def open(self, session_id: UUID, fill: str) -> OpenedTrade:
        view = self.view(session_id)
        row = view.find(fill)
        analysis, problem = None, view.problem
        if row.trade:
            try:
                analysis = self._analysis.one_trade(row.trade)
            except AppError as exc:
                problem = exc
        return OpenedTrade(row, view.checks.get(row.key), view.net, analysis, problem)

    def records(self, session_id: UUID, fill: str) -> list[Record]:
        return self._blotter.records(session_id, BlotterView(self._blotter.rows(session_id), {}, True).find(fill))

    def analyse(self, session_id: UUID, keys: Sequence[str] | None = None) -> UUID:
        """Store an analysis of the chosen trades, or of all, and return its ID."""
        rows = {r.key: r for r in self._blotter.rows(session_id)}
        if keys is None:
            if not any(r.trade and r.trade.status is TradeStatus.CLOSED for r in rows.values()):
                raise InvalidEntry("There is no closed trade yet, and open trades have no result.")
            return self._analysis.execute(session_id).run_id
        if missing := [k for k in keys if k not in rows]:
            raise NotFound(f"{len(missing)} of the chosen trades {'is' if len(missing) == 1 else 'are'} not in the blotter any more.")
        chosen = [rows[k].trade for k in dict.fromkeys(keys) if rows[k].trade]
        if not any(x.status is TradeStatus.CLOSED for x in chosen):
            raise InvalidEntry("Choose at least one closed trade, because open trades have no result yet.")
        return self._analysis.execute(session_id, filters=AnalysisFilter(trades=tuple(str(x.first.execution_id) for x in chosen))).run_id
