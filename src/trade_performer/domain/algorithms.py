"""The execution algorithms of the trade ticket: the settings of each one, and the FIX tag in which every value is written.

The settings are the ones that brokers commonly offer. FIX 4.4 has a tag for most of the values. The others stand together in
TargetStrategyParameters (848), whose contents FIX leaves to the two parties, for example `SliceMinutes=5` or `Urgency=High`."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from . import fix_tags as tags

EFFECTIVE_TIME, EXPIRE_TIME, MIN_QTY, MAX_FLOOR, PARAMETERS, PARTICIPATION_RATE = 168, 126, 110, 111, 848, 849


class Kind(StrEnum):
    TIME = "TIME"                                       # A time of day. The day is the one of the fill
    PERCENT = "PERCENT"
    SHARES = "SHARES"
    MINUTES = "MINUTES"
    CHOICE = "CHOICE"
    TEXT = "TEXT"


@dataclass(frozen=True, slots=True)
class Setting:
    name: str
    label: str
    kind: Kind
    tag: int = PARAMETERS
    required: bool = False
    help: str | None = None
    choices: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Algorithm:
    code: str                                           # TargetStrategy (847)
    text: str
    settings: tuple[Setting, ...]

    @property
    def name(self) -> str:
        return tags.meaning("847", self.code, own=True)


NAME = Setting("Name", "Name of the algorithm", Kind.TEXT)                     # Shown in the blotter in place of `Other algorithm`
START = Setting("StartTime", "Start time", Kind.TIME, EFFECTIVE_TIME, help="New York time, on the day of the fill")
END = Setting("EndTime", "End time", Kind.TIME, EXPIRE_TIME, help="New York time, on the day of the fill")
# FIX defines tag 849 as the target of a POV order, and as an upper limit for every other algorithm.
TARGET = Setting("TargetPercent", "Target % of volume", Kind.PERCENT, PARTICIPATION_RATE, required=True, help="The share of the market volume that the algorithm aims for")
CEILING = Setting("MaxPercent", "Max % of volume", Kind.PERCENT, PARTICIPATION_RATE, help="The algorithm stays below this share of the market volume")
POV_FLOOR = Setting("MinPercent", "Min % of volume", Kind.PERCENT, help="The share may fall to this value when the price is unfavourable")
POV_CEILING = Setting("MaxPercent", "Max % of volume", Kind.PERCENT, help="The share may rise to this value when the price is favourable")
SLICE = Setting("SliceMinutes", "Slice every (minutes)", Kind.MINUTES, help="The time between two parts of the order")
URGENCY = Setting("Urgency", "Urgency", Kind.CHOICE, help="High trades faster and moves the price more. Low waits longer and risks that the price moves away.", choices=("Low", "Medium", "High"))
DISPLAY = Setting("DisplayQuantity", "Display quantity", Kind.SHARES, MAX_FLOOR, required=True, help="The part of the order that the market can see")
MIN_FILL = Setting("MinFill", "Minimum fill quantity", Kind.SHARES, MIN_QTY, help="Smaller offers are ignored, because they could reveal the order")

ALGORITHMS = {x.code: x for x in (
    Algorithm(tags.VWAP, "Follows the usual volume of the day, to fill close to the volume-weighted average price.", (START, END, CEILING)),
    Algorithm(tags.TWAP, "Trades evenly over time, to fill close to the time-weighted average price.", (START, END, SLICE, CEILING)),
    Algorithm(tags.POV, "Percentage of volume: trades along with the market at a chosen share of its volume.", (TARGET, POV_FLOOR, POV_CEILING, START, END)),
    Algorithm(tags.SHORTFALL, "Weighs speed against market impact, to fill close to the price at the time of the order.", (URGENCY, CEILING, START, END)),
    Algorithm(tags.TARGET_CLOSE, "Trades towards the closing auction, to fill close to the closing price.", (START, URGENCY, CEILING)),
    Algorithm(tags.ICEBERG, "Shows the market only a small part of the order at a time.", (DISPLAY, START, END)),
    Algorithm(tags.LIQUIDITY, "Looks for large blocks, also in dark pools, without showing the order.", (MIN_FILL, URGENCY, START, END)),
    Algorithm(tags.MINIMISE_IMPACT, "Trades slowly in small parts, to move the price as little as possible.", (CEILING, START, END)),
    Algorithm(tags.OTHER, "Another algorithm of your broker, or your own automated strategy.",
              (NAME, Setting("Settings", "Settings", Kind.TEXT, help="In your own words, for example: aggression 3, dark only"))),
)}
