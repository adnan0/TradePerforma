"""The shapes that the website and the API agreed on. Every entry is checked against them before a use case sees it.
A figure is sent twice: as a number to sort by, and as the finished text that is shown."""
from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, NaiveDatetime, model_validator
from pydantic.alias_generators import to_camel

from trade_performer.application.use_cases.performance import Selection
from trade_performer.application.use_cases.run_analysis import AnalysisFilter
from trade_performer.application.use_cases.trade_ticket import Leg, Ticket
from trade_performer.domain.algorithms import ALGORITHMS, Kind
from trade_performer.domain.enums import ImportProfile, Side


class Shape(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


# ---- entries of the user
Amount = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=8, allow_inf_nan=False)]
ShortText = Annotated[str, Field(max_length=200)]
FillKey = Annotated[str, Field(pattern=r"^[0-9a-f-]{36}$")]


class NewSession(Shape):
    name: ShortText
    is_practice: bool = False


class LegEntry(Shape):
    """One order of a ticket. Times are in New York time, as they were typed."""
    price: Amount | None = None
    filled_at: NaiveDatetime | None = None
    order_type: Literal["1", "2", "3", "4"] = "1"
    limit_price: Amount | None = None
    stop_price: Amount | None = None
    order_time: NaiveDatetime | None = None
    fees: Amount | None = None
    exec_id: ShortText = ""
    algorithm: str | None = None
    settings: dict[ShortText, ShortText] = Field(default_factory=dict, max_length=10)

    @model_validator(mode="after")
    def _known_algorithm(self) -> LegEntry:
        if self.algorithm is not None and self.algorithm not in ALGORITHMS:
            raise ValueError("unknown algorithm")
        self.typed_settings()
        return self

    def typed_settings(self) -> dict[str, object]:
        """The settings that the chosen algorithm has, each in its own type. An empty one was not given."""
        found = {}
        for s in ALGORITHMS[self.algorithm].settings if self.algorithm else ():
            text = self.settings.get(s.name, "").strip()
            if not text:
                continue
            try:
                found[s.name] = time.fromisoformat(text) if s.kind is Kind.TIME else text if s.kind in (Kind.TEXT, Kind.CHOICE) else Decimal(text)
            except (ValueError, InvalidOperation) as exc:
                raise ValueError(f"{s.name} cannot be read") from exc
            if isinstance(found[s.name], Decimal) and not (found[s.name].is_finite() and abs(found[s.name]) < 10 ** 12) or s.kind is Kind.CHOICE and text not in s.choices:
                raise ValueError(f"{s.name} cannot be used")
        return found

    def as_leg(self) -> Leg:
        return Leg(self.price, self.filled_at, self.order_type, self.limit_price, self.stop_price, self.order_time, self.fees, self.exec_id.strip(), self.algorithm,
                   self.typed_settings())


class TicketEntry(Shape):
    symbol: ShortText = ""
    side: Side
    quantity: Amount | None = None
    entry: LegEntry
    exit: LegEntry | None = None
    broker: ShortText = ""
    strategy: ShortText = ""
    planned_stop: Amount | None = None
    planned_target: Amount | None = None
    reference: str = Field(pattern=r"^TP[0-9A-F]{12}$")             # Made by the website, so that a ticket that is sent twice is stored once

    def as_ticket(self) -> Ticket:
        return Ticket(self.symbol, self.side, self.quantity, self.entry.as_leg(), self.exit.as_leg() if self.exit else None, self.broker.strip(), self.strategy.strip(),
                      self.planned_stop, self.planned_target, self.reference)


class SaveTicket(Shape):
    ticket: TicketEntry
    confirm_repeat: bool = False


class AnalysisSelection(Shape):
    """What an analysis is limited to. An empty list lets everything through."""
    files: list[UUID] | None = Field(default=None, max_length=10_000)                       # None: all
    tickets: bool = True                                                                    # With the trades that were entered by hand
    start: date | None = None
    end: date | None = None
    symbols: list[ShortText] = Field(default_factory=list, max_length=10_000)
    strategies: list[ShortText] = Field(default_factory=list, max_length=10_000)
    brokers: list[ShortText] = Field(default_factory=list, max_length=10_000)
    starting_equity: Amount | None = None
    loss_limit: Amount | None = None                                                        # For one trade

    def as_selection(self) -> Selection:
        filters = AnalysisFilter(self.start, self.end, tuple(self.symbols), tuple(self.brokers), tuple(self.strategies))
        return Selection(None if self.files is None else tuple(self.files), self.tickets, filters, self.starting_equity, self.loss_limit)


class NewRun(Shape):
    """Trades that were ticked in the blotter, or a selection. With neither, all trades of the session."""
    trades: list[FillKey] | None = Field(default=None, min_length=1, max_length=20_000)
    selection: AnalysisSelection | None = None

    @model_validator(mode="after")
    def _only_one(self) -> NewRun:
        if self.trades is not None and self.selection is not None:
            raise ValueError("either trades or a selection")
        return self


class FileRules(Shape):
    """How the rows of a file are read."""
    profile: ImportProfile
    mapping: dict[ShortText, ShortText] = Field(max_length=40)
    time_zone: str | None = None
    date_format: Annotated[str, Field(max_length=60)] | None = None
    sell_may_open_short: bool = False


class ImportChoices(Shape):
    """What the user decided after the check."""
    accept_rows: list[int] = Field(default_factory=list, max_length=200_000)
    confirm_repeat: bool = False
    is_demo: bool = False


# ---- answers
class Figure(Shape):
    value: float | None
    text: str


class Moment(Shape):
    at: datetime
    text: str                                                       # For a table, for example `28 Dec 14:35`
    full: str


class Problem(Shape):
    """Something did not work, but the rest of the answer can be used."""
    code: str
    message: str
    reasons: list[str]


class SettingInfo(Shape):
    name: str
    label: str
    kind: str
    required: bool
    help: str
    choices: list[str]


class AlgorithmInfo(Shape):
    code: str
    name: str
    text: str
    settings: list[SettingInfo]


class Choice(Shape):
    code: str
    name: str


class AppInfo(Shape):
    role: Literal["user", "administrator"]
    time_zone: str
    disclaimer: str
    upload_max_mb: int
    historical_events: bool
    sides: list[Choice]
    order_types: list[Choice]
    algorithms: list[AlgorithmInfo]


class SessionView(Shape):
    id: UUID
    name: str
    is_practice: bool
    created_at: Moment


class RunItem(Shape):
    id: UUID
    started_at: Moment
    label: str


class CurveDay(Shape):
    day: date
    text: str                                                       # For example `16 Oct, $5,530.12`
    trades: int                                                     # Closed by the end of this day


class MarkedPoint(Shape):
    trade: int                                                      # Its number in the order of the exits. The first one is 1
    text: str


class PnlCurve(Shape):
    totals: list[float]                                             # The running total after each closed trade, in the order of the exits
    days: list[CurveDay]
    mark: MarkedPoint | None                                        # The highest point, or the lowest one of a drawdown
    words: str


class FindingCount(Shape):
    name: str
    level: Literal["review", "info"]
    count: int
    in_blotter: bool                                                # False: it describes several trades together


class GroupBar(Shape):
    name: str
    pnl: Figure
    trades: str


class SessionResults(Shape):
    run_id: UUID
    pnl_label: str
    total: Figure
    facts: list[Choice]
    curve: PnlCurve
    review: str                                                     # The figures stand between two stars on each side
    findings: list[FindingCount]
    figures: list[Line]
    strategies: list[GroupBar]
    strategies_note: str
    is_demo: bool
    is_outdated: bool                                               # Trades were added after this analysis


class ImportItem(Shape):
    id: UUID
    file: str
    format: str
    status: str
    is_stored: bool                                                 # At least one of its rows or messages was accepted
    accepted: int
    rejected: int
    duplicates: int
    imported: Moment
    is_demo: bool


class RunSummary(Shape):
    id: UUID
    started: Moment
    type: str
    status: str
    notices: int
    is_analysis: bool                                               # False: a comparison with a historical event


class OverviewAnswer(Shape):
    results: SessionResults | None
    next_step: Literal["import", "analysis"] | None
    imports: list[ImportItem]
    tickets: int
    runs: list[RunSummary]


class FindingName(Shape):
    name: str
    level: Literal["review", "info"]


class TradeRow(Shape):
    key: str
    symbol: str
    side: str
    status: Literal["Closed", "Open", "Unmatched"]
    quantity: Figure
    opened: Moment | None
    closed: Moment | None
    entry: Figure | None
    exit: Figure | None
    pnl: Figure | None
    findings: list[FindingName]
    check: Literal["checked", "prices-missing", "not-checked"]
    execution: list[str]                                            # By the name of the algorithm where it is known
    execution_filter: list[str]                                     # The same, and Manual or Algorithmic
    sources: list[str]
    broker: str | None
    strategy: str | None
    is_demo: bool


class BlotterAnswer(Shape):
    pnl_label: str
    rows: list[TradeRow]
    has_demo: bool
    problem: Problem | None


class Point(Shape):
    title: str
    text: str
    level: Literal["review", "info", "ok", "skipped"]


class CheckAnswer(Shape):
    points: list[Point]                                             # Findings first, then what is in order
    nothing_found: str | None
    skipped: list[Point]
    together: list[Point]
    again: str | None


class Line(Shape):
    label: str
    value: Figure
    note: str = ""
    meaning: str = ""
    signed: bool = False                                            # A gain or a loss, which gets a colour


class ChartPoint(Shape):
    minute: float
    time: str
    close: float
    high: float
    low: float


class ChartFill(Shape):
    minute: float
    time: str
    price: float
    price_text: str
    quantity: str
    side: str
    label: str


class ChartDay(Shape):
    day: str
    points: list[ChartPoint]
    fills: list[ChartFill]


class CostRange(Shape):
    """Slippage beside what is normal for the same orders, in bps."""
    verdict: Literal["above", "normal", "below"]
    label: str
    slippage: Figure
    expected: Figure
    low: Figure
    high: Figure


class SlippageAnswer(CostRange):
    text: str                                                       # The figures stand between two stars on each side
    notes: list[str]


class FillLine(Shape):
    time: str
    side: str
    quantity: str
    price: str
    fees: str
    limit_price: str
    order_time: str
    exec_id: str


class AlgorithmLines(Shape):
    title: str
    settings: list[Choice]


class TicketItem(Shape):
    id: UUID
    entered: str


class ClosingTicket(Shape):
    """What is known already about the order that closes an open position."""
    symbol: str
    side: Side
    quantity: str
    broker: str
    strategy: str


class AnalysisAnswer(Shape):
    charts: list[ChartDay]
    chart_note: str
    result: list[Line]
    slippage: SlippageAnswer | None
    slippage_note: str                                              # Why there is no comparison
    scores: list[Line]
    measures: list[Line]
    timing_note: str
    market: list[Line]
    warnings: list[str]


class TradeAnswer(Shape):
    row: TradeRow
    pnl_label: str
    headline: str                                                   # When it was opened and closed, and how long it was held
    check: CheckAnswer | None
    advice: str | None
    analysis: AnalysisAnswer | None
    problem: Problem | None
    fills: list[FillLine]
    details: list[Choice]
    algorithms: list[AlgorithmLines]
    records_label: Literal["FIX messages", "File rows"]
    tickets: list[TicketItem]
    closing: ClosingTicket | None


class RecordField(Shape):
    tag: str
    name: str
    value: str
    meaning: str
    main: bool                                                      # False: technical, for example a message number


class RecordAnswer(Shape):
    title: str
    time: str
    fields: list[RecordField]


class TicketCheck(Shape):
    problems: list[str]
    messages: list[RecordAnswer]


class SavedTicket(Shape):
    key: str


class SavedRun(Shape):
    id: UUID


class FieldOptions(Shape):
    name: str
    label: str
    required: bool
    column: str | None
    options: list[str]                                              # More than one column fits, so the user has to choose


class FileAnswer(Shape):
    rows: int
    columns: list[str]
    profile: ImportProfile
    time_zone: str | None
    fields: list[FieldOptions]
    first_rows: list[dict[str, str]]


class RejectedRow(Shape):
    row: int
    field: str
    value: str
    reason: str
    code: str
    title: str                                                      # The field and its value, as they are called on screen
    text: str


class AcceptedRow(Shape):
    time: str
    symbol: str
    side: str
    quantity: Figure
    price: Figure
    fees: Figure
    session: str
    broker: str
    strategy: str


class FileCheck(Shape):
    accepted: int
    rejected: int
    duplicates: int
    candidates: list[int]
    first_rows: list[AcceptedRow]
    rejected_rows: list[RejectedRow]
    fees_missing: bool
    is_repeat: bool


class ImportDone(Shape):
    id: UUID
    accepted: int
    rejected: int
    duplicates: int


class NewFinding(Shape):
    key: str                                                        # Of its trade in the blotter
    symbol: str
    opened: Moment
    name: str
    level: Literal["review", "info"]
    text: str


class NewFindings(Shape):
    """What was found in the trades that an import brought or changed."""
    summary: str                                                    # Empty: the import brought no trade
    missing_prices: str
    findings: list[NewFinding]
    problem: Problem | None


class FixOrderLine(Shape):
    order: str
    symbol: str
    side: str
    status: str
    ordered: Figure
    filled: Figure
    average_price: Figure
    fills: int
    sent: str
    notes: str


class FixMessageLine(Shape):
    number: int
    type: str
    result: str
    reason: str
    order: str


class FixCheck(Shape):
    summary: str
    messages: int
    valid: int
    rejected: int
    repeats: int
    not_used: list[Point]
    orders: list[FixOrderLine]
    lines: list[FixMessageLine]
    warnings: list[str]
    is_repeat: bool


class FixDone(Shape):
    id: UUID
    messages: int
    fills: int


# ---- one analysis and its five parts
class GroupLine(Shape):
    name: str
    trades: int
    win_rate: Figure
    average: Figure                                                 # Of one trade
    pnl: Figure
    slippage: Figure                                                # Of all trades. That in `cost` is only of those with an expected cost
    excess: Figure
    efficiency: Figure
    cost: CostRange | None


class ChanceNote(Shape):
    title: str
    text: str
    may_be_chance: bool


class Breakdown(Shape):
    code: str
    name: str
    groups: list[GroupLine]
    notes: list[str]
    chance: ChanceNote | None


class FindingLine(Shape):
    key: str | None                                                 # Of its trade in the blotter. None: it describes several trades, or its trade was deleted
    trade: str                                                      # The symbol, or how many trades
    about: str                                                      # For example `Short 250`
    opened: Moment                                                  # Of the latest trade, and for several trades with the period as its text
    name: str
    level: Literal["review", "info"]
    text: str
    strategy: str | None


class AnalysedTrade(Shape):
    key: str | None
    symbol: str
    side: str
    status: Literal["Closed", "Open"]
    quantity: Figure
    opened: Moment
    closed: Moment | None
    entry: Figure
    exit: Figure | None
    pnl: Figure | None
    slippage: Figure
    expected: Figure
    verdict: Literal["above", "normal", "below"] | None
    verdict_text: str
    efficiency: Figure
    trend: str
    strategy: str | None
    broker: str | None


class PriceGroup(Shape):
    """Prices of one kind from one place, for all symbols together."""
    prices: str
    symbols: str
    period: str
    provider: str
    coverage: str


class PriceSeriesLine(Shape):
    symbol: str
    prices: str
    start: str
    end: str
    provider: str
    adjustment: str
    dataset: str
    coverage: str
    notes: str


class PerformanceAnswer(Shape):
    run_id: UUID
    pnl_label: str
    facts: list[str]
    few_trades: str                                                 # Empty: enough of them
    is_demo: bool
    is_outdated: bool                                               # Trades were added after this analysis
    results: list[Line]                                             # Empty: no closed trade
    quality: list[Line]                                             # Each from 0 to 100
    quality_note: str
    arrival: Line                                                   # The slippage of all trades
    slippage: SlippageAnswer | None
    slippage_note: str                                              # Why there is no comparison
    curve: PnlCurve | None
    drawdown: PnlCurve | None
    breakdowns: list[Breakdown]
    findings: list[FindingLine]
    nothing_found: str
    not_checked: str
    trades: list[AnalysedTrade]
    prices: list[PriceGroup]
    series: list[PriceSeriesLine]
    notices: list[str]
    method: list[str]
    version: str
    settings: list[Choice]


class SourceItem(Shape):
    id: UUID
    file: str
    accepted: int


class AnalysisChoices(Shape):
    """What a new analysis can be limited to."""
    files: list[SourceItem]
    tickets: int
    symbols: list[str]
    strategies: list[str]
    brokers: list[str]
    first_day: date | None
    last_day: date | None


class AnalysisMatch(Shape):
    trades: int
    closed: int
    text: str
