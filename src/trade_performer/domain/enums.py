"""Controlled vocabularies used across the domain (SRS Sections 5.3, 7.5, 8.2, 8.5, 8.6)."""
from enum import StrEnum


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    SELL_SHORT = "SELL_SHORT"

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1


class Direction(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"

    @property
    def sign(self) -> int:
        return 1 if self is Direction.LONG else -1


class ExecutionType(StrEnum):
    MANUAL = "MANUAL"
    ALGO = "ALGO"
    MIXED = "MIXED"                                     # Only for a trade: it has fills of both kinds
    UNKNOWN = "UNKNOWN"


class ExecutionState(StrEnum):
    ACTIVE = "ACTIVE"
    CANCELLED = "CANCELLED"
    SUPERSEDED = "SUPERSEDED"


class SourceFormat(StrEnum):
    CSV = "CSV"
    JSON = "JSON"
    FIX = "FIX"


class ImportProfile(StrEnum):
    EXECUTION = "EXECUTION"
    ROUND_TRIP = "ROUND_TRIP"


class RecordStatus(StrEnum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    DUPLICATE = "DUPLICATE"
    CANDIDATE = "CANDIDATE"


class MarketSession(StrEnum):
    PRE = "PRE"
    REGULAR_OPENING = "REGULAR_OPENING"
    REGULAR_MIDDAY = "REGULAR_MIDDAY"
    REGULAR_CLOSING = "REGULAR_CLOSING"
    POST = "POST"
    OVERNIGHT = "OVERNIGHT"

    @property
    def is_peak(self) -> bool:
        return self in (MarketSession.REGULAR_OPENING, MarketSession.REGULAR_CLOSING)

    @property
    def is_regular(self) -> bool:
        return self.name.startswith("REGULAR")


class TradeStatus(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"


class Regime(StrEnum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"
    UNAVAILABLE = "UNAVAILABLE"


class VolatilityState(StrEnum):
    HIGH = "HIGH"
    NORMAL = "NORMAL"
    UNAVAILABLE = "UNAVAILABLE"


class MetricStatus(StrEnum):
    OK = "OK"
    UNAVAILABLE = "UNAVAILABLE"


class PnlBasis(StrEnum):
    NET = "NET"
    GROSS = "GROSS"


class FindingType(StrEnum):
    COUNTER_REGIME = "COUNTER_REGIME"
    LOW_RISK_REWARD = "LOW_RISK_REWARD"
    RULE_VIOLATION = "RULE_VIOLATION"
    ANOMALOUS_RESULT = "ANOMALOUS_RESULT"
    REPEATED_COUNTER_TREND = "REPEATED_COUNTER_TREND"
    PREMATURE_EXIT = "PREMATURE_EXIT"
    FALSE_SIGNAL_PATTERN = "FALSE_SIGNAL_PATTERN"
    POSSIBLE_DRIFT = "POSSIBLE_DRIFT"
    OFF_MARKET_PRICE = "OFF_MARKET_PRICE"
    HIGH_SLIPPAGE = "HIGH_SLIPPAGE"
    NO_OPENING_TRADE = "NO_OPENING_TRADE"               # Only in the blotter, because a run has no result for such a sell


class Severity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"


class OrderStatus(StrEnum):
    PENDING_NEW = "PENDING_NEW"
    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    DONE_FOR_DAY = "DONE_FOR_DAY"
    UNKNOWN = "UNKNOWN"


class FixStatus(StrEnum):
    VALID = "VALID"
    DUPLICATE = "DUPLICATE"
    REPLAY = "REPLAY"
    BAD_FRAMING = "BAD_FRAMING"
    BAD_LENGTH = "BAD_LENGTH"
    BAD_CHECKSUM = "BAD_CHECKSUM"
    UNSUPPORTED_VERSION = "UNSUPPORTED_VERSION"
    UNSUPPORTED_TYPE = "UNSUPPORTED_TYPE"
    INCOMPLETE = "INCOMPLETE"


class RunType(StrEnum):
    TRADE_ANALYSIS = "TRADE_ANALYSIS"
    EVENT_COMPARISON = "EVENT_COMPARISON"
