"""A session at a glance: the results of one stored analysis, and what was imported and analysed so far. Nothing is calculated here."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from ..ports.runs import StoredRun
from ..ports.trades import ImportInfo
from .blotter import Blotter
from .read_run import ReadRuns, RunView
from .trade_ticket import TICKET

LATEST = 10                                             # As many analyses are listed


@dataclass(frozen=True, slots=True)
class SessionOverview:
    files: list[ImportInfo]                             # The latest first, also those that failed
    tickets: int                                        # Trades entered by hand are not listed one by one
    runs: list[StoredRun]                               # The latest analyses and event comparisons
    results: RunView | None                             # None: no analysis was chosen, or it has no closed trade
    next_step: Literal["import", "analysis"] | None     # What is missing before there are results
    is_outdated: bool                                   # Trades were added after this analysis


class Overview:
    def __init__(self, blotter: Blotter, runs: ReadRuns):
        self._blotter, self._runs = blotter, runs

    def view(self, session_id: UUID, run_id: UUID | None = None) -> SessionOverview:
        """With the chosen analysis if the session has it, otherwise with the latest one."""
        imports, analyses = self._blotter.imports(session_id), self._runs.analyses(session_id)
        brought = [i for i in imports if i.accepted_count]
        chosen = next((r for r in analyses if r.run_id == run_id), analyses[0] if analyses else None)
        results = self._runs.view(session_id, chosen.run_id) if chosen else None
        if results and not any(x.status == "CLOSED" for x in results.trades):
            results = None
        return SessionOverview(
            files=[i for i in imports if i.profile != TICKET], tickets=sum(i.profile == TICKET for i in brought), runs=self._runs.list(session_id)[:LATEST], results=results,
            next_step=None if results else "analysis" if brought else "import",
            is_outdated=results is not None and any(i.created_at > results.run.started_at and i.import_id not in results.run.import_ids for i in brought))
