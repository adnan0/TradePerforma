"""What an order usually costs, and how far the price usually moves meanwhile: the trained model as plain numbers (files in data/models/order_cost).

US brokers publish every month what orders cost on average: half of the effective spread, in bps (1 bp = $1 per $10,000). Small decision trees learned from it
how wide the quoted spread of a stock usually is, and which share of it an order pays ("effective over quoted spread", the usual measure of the industry). The
share depends on the stock, the order, and the broker. The model knows no symbols. A stock is described by its price, its trading volume, its daily range, and
the days since its listing, up to 20. Everything else is calculated from them, in the same way for a stock that was listed last week and for one that has been
listed for decades.
Tables add how the spread and the price movement change during the day.
scripts/train_cost_model.py and scripts/train_day_pattern.py write the files. The app needs only numpy to use them.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_left
from calendar import monthrange
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from functools import reduce
from statistics import median

import numpy as np

from ..models import Bar
from .sessions import FULL_DAY, MINUTE, day_positions

STOCK_FEATURES = ("price", "log_dollar_volume", "log_range_bps")
SPREAD_FEATURES = (*STOCK_FEATURES, "days")     # A new listing trades a lot, but its spread is wider than that of an old stock with the same trading volume
FEATURES = ("broker", "quote_bps", *STOCK_FEATURES, "log_value", "log_shares", "log_share_of_volume", "market")
SESSIONS, LOWEST_RANGE_BPS = 20, 10.0   # The properties of a stock: from this many daily prices. A stock that hardly trades has no range, so there is a lowest one
FEWEST_MINUTES = 10                     # One-minute prices needed on the first day of trading
DAY_RANGE = 1.665                       # The daily range is this many times the volatility of a day (Parkinson)
COST_UNIT = "half spread"               # The cost trees give a share of half of the usual spread: 1 is an order that pays the quoted price, 0 one in the middle
MONTHS_AROUND = 6                       # Costs change over the years, so a trade further away from the reports gets a warning
NUMBER_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")


@dataclass(frozen=True, slots=True)
class StockFigures:
    """The properties of a stock, and what the model calculates from them. The figures in bps are averages over the trading day."""
    price: float                        # As traded. Daily prices are often adjusted for later splits, and the smallest price step depends on the price
    dollar_volume: float                # Traded on a usual day, in USD. On the first day of trading: so far
    range_bps: float                    # From the lowest to the highest price of a usual day. On the first day of trading: so far
    days: int                           # Daily prices behind these properties, at most 20. 0 on the first day of trading
    quote_bps: float                    # Half of the usual quoted spread
    move_bps: float                     # Usual price change from one minute to the next


@dataclass(frozen=True, slots=True)
class CostEstimate:
    """The usual cost of an order in bps. 9 of 10 real averages lie within `bps` +/- `error_bps`."""
    bps: float
    error_bps: float
    lowest_bps: float                   # Over the brokers of the reports
    highest_bps: float
    broker: str | None                  # None: not one of these brokers, so this is the typical one (median)
    new_stock: bool                     # Listed for only a few days, so there are few prices to calculate from
    unusual_size: bool                  # Larger than nearly all orders in the reports, or a large part of the daily volume


@dataclass(frozen=True, slots=True)
class OrderToPrice:
    """An order as the model sees it."""
    stock: StockFigures
    value: float                        # USD
    shares: float
    market: bool = True                 # False: a limit order that could be filled at once
    broker: str | None = None           # As the user's data names it
    position: int | None = None         # Minute of a full trading day, see SessionClock.position. None: the average over the day


# ---- the properties of a stock, from its prices
def daily_properties(bars: Iterable[Bar], day: date) -> tuple[float, float, int] | None:
    """(USD traded a day, daily range in bps, number of daily prices) from the last 20 daily prices before this day, so nothing is used that was not known then.
    Days without trading volume do not count. None without any."""
    before = sorted((b for b in bars if b.volume and b.start.date() < day), key=lambda b: b.start)[-SESSIONS:]
    if not before:
        return None
    return (median(float(b.close) * float(b.volume) for b in before),
            max(median(float(b.high - b.low) / float(b.close) * 10_000 for b in before), LOWEST_RANGE_BPS), len(before))


def first_day_properties(bars: Iterable[Bar], opened: datetime, at: datetime) -> tuple[float, float, int] | None:
    """The same on the first day of trading: volume and range so far, from the one-minute prices between the regular open and this moment. They are not projected
    to a full day: a listing starts with a very large auction, so after 15 minutes the projected volume would be 9 times that of the whole day. None with fewer
    than ten prices."""
    seen = sorted((b for b in bars if b.volume and opened <= b.start and b.start + MINUTE <= at), key=lambda b: b.start)
    if len(seen) < FEWEST_MINUTES:
        return None
    range_bps = float(max(b.high for b in seen) - min(b.low for b in seen)) / float(seen[-1].close) * 10_000
    return math.fsum(float(b.close) * float(b.volume) for b in seen), max(range_bps, LOWEST_RANGE_BPS), 0


# ---- reading the files: one clear sentence when something is wrong
def _numbers(values: object, name: str, least: float = -math.inf) -> list[float]:
    if not isinstance(values, Sequence) or isinstance(values, str) or not values or not all(
            isinstance(v, (int, float)) and math.isfinite(v) and v >= least for v in values):
        raise ValueError(f"{name} must have numbers{'' if least == -math.inf else f' of at least {least:g}'}")
    return [float(v) for v in values]


def _number(values: Mapping, key: str, name: str, least: float = -math.inf) -> float:
    return _numbers([values[key]], f"{name}: {key}", least)[0]


def _months_from(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


class _Trees:
    """The sum of many small decision trees, for many orders at once.

    Each leaf of a tree is one bit of a 64-bit number. A split rules out the leaves on one of its sides, whatever the other splits say. So for each feature it is
    known beforehand which leaves are still possible between two thresholds. For one order these numbers are combined, one per feature: a single leaf is left.
    """
    BITS, PART = 64, 128                # PART: orders handled together, few enough for the fast memory of the processor
    # Many calculated spreads are exactly a threshold, and exp and log differ in the last digit from one processor to another. So a threshold also holds for values
    # that are higher by this part, which is far less than any real difference. Then every computer gives the same result as the training
    LAST_DIGITS = 1e-12

    def __init__(self, x: Mapping, name: str, known: Sequence[str]):
        """`x` has the features by name, the base value, and the trees. `known`: the features that the app can calculate."""
        self._names, self._base = tuple(x["features"]), _number(x, "base", name)
        if not set(self._names) - {"broker"} or not set(self._names) <= set(known) or len(set(self._names)) != len(self._names):
            raise ValueError(f"the features of {name} must be some of {', '.join(known)}")
        if not x["trees"]:
            raise ValueError(f"{name} has no trees")
        splits: list[tuple[str, float, int, int, int]] = []             # Feature, threshold, first column, leaves on the left, leaves on the right
        values: list[list[float]] = []                                  # A column for each tree, or several for a tree with more than 64 leaves
        for number, tree in enumerate(x["trees"], 1):
            leaves: list[float] = []
            found = self._read(tree, f"{name}: tree {number}", leaves)
            splits += [(feature, threshold, len(values), left, right) for feature, threshold, left, right in found]
            values += [leaves[i:i + self.BITS] for i in range(0, len(leaves), self.BITS)]
        columns, everything = len(values), (1 << self.BITS) - 1
        self._value = np.array([[*v, *[0.0] * (self.BITS + 1 - len(v))] for v in values]).ravel()      # The last place, 0, is for "the leaf is in another column"
        self._first = np.arange(columns) * (self.BITS + 1)
        self._leaves = np.array([(1 << len(v)) - 1 for v in values], dtype=np.uint64)
        self._cuts = {feature: sorted({s[1] for s in splits if s[0] == feature}) for feature in self._names}
        self._possible = {feature: np.tile(self._leaves, (len(cuts) + 1, 1)) for feature, cuts in self._cuts.items()}
        for feature, threshold, column, left, right in splits:
            place, possible = bisect_left(self._cuts[feature], threshold) + 1, self._possible[feature]
            while left or right:
                possible[:place, column] &= np.uint64(everything ^ (right & everything))               # Up to the threshold: not the right side
                possible[place:, column] &= np.uint64(everything ^ (left & everything))
                left, right, column = left >> self.BITS, right >> self.BITS, column + 1

    def _read(self, tree: Mapping, name: str, leaves: list[float]) -> list[tuple[str, float, int, int]]:
        """The splits of a tree. `leaves` gets the values of its leaves; their order gives the bits."""
        feature, threshold, left, right, value = (_numbers(tree[k], f"{name}: {k}") for k in ("feature", "threshold", "left", "right", "value"))
        if len({len(feature), len(threshold), len(left), len(right), len(value)}) != 1:
            raise ValueError(f"{name} has lists of different lengths")
        splits, seen = [], set()

        def below(node: float) -> int:
            """The leaves under a node, one bit each."""
            i = int(node)
            if i in seen or not 0 <= i < len(feature) or not -1 <= feature[i] < len(self._names):
                raise ValueError(f"{name} has a node that leads nowhere or is reached twice")
            seen.add(i)
            if feature[i] == -1:
                leaves.append(value[i])
                return 1 << len(leaves) - 1
            sides = below(left[i]), below(right[i])
            splits.append((self._names[int(feature[i])], threshold[i] + abs(threshold[i]) * self.LAST_DIGITS, *sides))
            return sides[0] | sides[1]
        below(0)
        return splits

    def _left(self, name: str, x: np.ndarray) -> np.ndarray:
        return self._possible[name][np.searchsorted(self._cuts[name], x)]

    def predict(self, x: Mapping[str, np.ndarray], brokers: Sequence[float] = (0.0,)) -> np.ndarray:
        """A row for each order and a column for each broker. `x` has at least the features of these trees."""
        names, one = [n for n in self._names if n != "broker"], np.uint64(1)
        of_broker = self._left("broker", np.array(brokers)) if "broker" in self._names else np.tile(self._leaves, (len(brokers), 1))
        out = np.empty((len(x[names[0]]), len(brokers)))
        for start in range(0, len(out), self.PART):
            part = slice(start, start + self.PART)
            possible = reduce(np.bitwise_and, (self._left(name, x[name][part]) for name in names))
            for j, own in enumerate(of_broker):
                place = np.bitwise_count((possible & own) - one)        # The bits below the only one that is set. None is set: all 64
                out[part, j] = self._value.take(self._first + place).sum(axis=1)
        return self._base + out


class SpreadModel:
    """Half of the usual quoted spread of any stock, from its properties. The training uses it as well, so that both calculate the same."""

    def __init__(self, cost: dict):
        """`cost` is the content of model.json."""
        self._trees = _Trees(cost["spread"], "spread", SPREAD_FEATURES)

    def bps(self, price: np.ndarray, dollar_volume: np.ndarray, range_bps: np.ndarray, days: np.ndarray) -> np.ndarray:
        """One value for each stock. Quotes move in steps of one cent, below 1 USD of a hundredth of a cent (SEC Rule 612), so no spread is narrower than one step."""
        price = np.asarray(price, dtype="float64")
        usual = np.exp(self._trees.predict({"price": price, "log_dollar_volume": np.log(np.asarray(dollar_volume, dtype="float64")),
                                            "log_range_bps": np.log(np.asarray(range_bps, dtype="float64")), "days": np.asarray(days, dtype="float64")})[:, 0])
        return np.maximum(usual, 5_000 * np.where(price >= 1, 0.01, 0.0001) / price)


@dataclass(frozen=True, slots=True)
class _Pattern:
    """How one kind of stock changes during the day: a factor for each minute of a full trading day."""
    most_cents: float                   # Widest spread of this kind
    most_quote: float
    factors: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class _Broker:
    name: str
    number: float
    named: re.Pattern | None


class OrderCostModel:
    """Read-only after the start, so all pages share one."""

    def __init__(self, cost: dict, pattern: dict):
        """The contents of model.json and day_pattern.json."""
        for name, read, values in (("model.json", self._read_cost, cost), ("day_pattern.json", self._read_pattern, pattern)):
            try:
                read(values)
            except KeyError as exc:
                raise ValueError(f"{name}: the entry {exc} is missing") from exc
            except (AttributeError, IndexError, TypeError, ValueError) as exc:
                raise ValueError(f"{name}: {exc}") from exc
        self._broker_of: dict[str, int | None] = {}
        self._days: dict[tuple[int, int], tuple[np.ndarray, list[float]]] = {}

    def _read_cost(self, x: dict) -> None:
        self.version, self.period, self.source = str(x["version"]), str(x["period"]), str(x["source"])
        self.period_start, self.period_end = (date.fromisoformat(x[k]) for k in ("period_start", "period_end"))
        self._warn_before, self._warn_after = _months_from(self.period_start, -MONTHS_AROUND), _months_from(self.period_end, MONTHS_AROUND)
        if (x["sessions"], x["lowest_range_bps"]) != (SESSIONS, LOWEST_RANGE_BPS):
            raise ValueError(f"it was trained with other properties of a stock than the app calculates ({SESSIONS} daily prices, a range of at least {LOWEST_RANGE_BPS:g} bps)")
        if x["cost"]["unit"] != COST_UNIT:
            raise ValueError(f"the unit of cost must be '{COST_UNIT}', not {x['cost']['unit']!r}")
        self.spread, self._trees = SpreadModel(x), _Trees(x["cost"], "cost", FEATURES)
        if not x["brokers"]:
            raise ValueError("there are no brokers")
        self._brokers = [_Broker(str(b["name"]), _number(b, "number", str(b["name"])), re.compile(
            rf"(?<![a-z0-9])(?:{'|'.join(re.escape(n.lower()) for n in b['names'])})(?![a-z0-9])") if b["names"] else None) for b in x["brokers"].values()]
        if len({b.number for b in self._brokers}) != len(self._brokers):
            raise ValueError("two brokers have the same number")
        self.brokers = len(self._brokers)
        impact = x["impact"]
        self._impact, start, full = (_number(impact, k, "impact", 0) for k in ("y", "from_usd", "full_from_usd"))
        if not 1 <= start < full:
            raise ValueError("impact: from_usd must be at least 1 USD and below full_from_usd")
        self._impact_logs = math.log(start), math.log(full)
        self.usual_size_usd, self.usual_share_of_volume, self.new_below_days = (
            _number(x, k, "cost", 0) for k in ("usual_size_usd", "usual_share_of_volume", "new_below_days"))
        self._errors = {kind: tuple(_number(x["error_90"][kind], part, f"error_90: {kind}", 0) for part in ("bps", "of_spread", "of_cost"))
                        for kind in ("known", "unknown", "new", "average")}

    def _read_pattern(self, x: dict) -> None:
        self.pattern_version, self.pattern_period, starts = str(x["version"]), str(x["period"]), _numbers(x["minutes"], "minutes", 0)
        if starts[0] != 0 or starts != sorted(set(starts)) or starts[-1] >= FULL_DAY or any(s % 1 for s in starts):
            raise ValueError(f"minutes must be whole numbers that rise from 0 and stay below {FULL_DAY}")
        lengths = np.diff([*starts, FULL_DAY]).astype(int)

        def kinds(name: str) -> list[_Pattern]:
            found = []
            for k in x[name]:
                factors = _numbers(k["factors"], f"the factors of {name}", 0)
                if len(factors) != len(starts):
                    raise ValueError(f"{name} has {len(factors)} factors for {len(starts)} steps of the day")
                limits = (math.inf if k[limit] is None else _number(k, limit, name, 0) for limit in ("max_spread_cents", "max_quote_bps"))
                found.append(_Pattern(*limits, tuple(np.repeat(factors, lengths).tolist())))
            if not found or found[-1].most_cents < math.inf or found[-1].most_quote < math.inf:
                raise ValueError(f"the last kind of stock in {name} must have no limit")
            return found
        self._move_kinds, self._spread_kinds = kinds("move"), kinds("spread")
        self._local_weight, self.range_90, self.bounce = (_number(x, k, "pattern", 0) for k in ("local_weight", "range_90", "bounce"))
        if self._local_weight > 1:
            raise ValueError("local_weight must be at most 1")
        self._move_line = tuple(_number(x["estimate"]["move_bps"], k, "move_bps") for k in ("intercept", "log_price", "log_dollar_volume", "log_range_bps"))

    # ---- what the figures are based on
    @property
    def versions(self) -> dict[str, str]:
        """Stored with every run, so that it stays known where its figures come from."""
        return {"cost": self.version, "cost_period": self.period, "time_of_day": self.pattern_version, "time_of_day_period": self.pattern_period}

    @property
    def basis(self) -> str:
        """For the screens, for example `ten US brokers, August to October 2026`."""
        return f"{NUMBER_WORDS[self.brokers] if self.brokers < len(NUMBER_WORDS) else self.brokers} US broker{'' if self.brokers == 1 else 's'}, {self.period}"

    def is_other_period(self, day: date) -> bool:
        """More than six months before or after the months of the reports."""
        return not self._warn_before <= day <= self._warn_after

    # ---- stocks
    def stock(self, price: float, dollar_volume: float, range_bps: float, days: int = SESSIONS) -> StockFigures:
        """`price` is the price of the order. The others come from `daily_properties` or, on the first day of trading, from `first_day_properties`."""
        return self.stocks([(price, dollar_volume, range_bps, days)])[0]

    def stocks(self, properties: Sequence[tuple[float, float, float, int]]) -> list[StockFigures]:
        """The same for the stocks of a whole run together, which is much faster than one by one."""
        if not properties:
            return []
        price, dollar_volume, range_bps, days = np.array(properties, dtype="float64").T
        quote, (start, by_price, by_volume, by_range) = self.spread.bps(price, dollar_volume, range_bps, days), self._move_line
        move = np.exp(start + by_price * np.log(price) + by_volume * np.log(dollar_volume) + by_range * np.log(range_bps))
        return [StockFigures(*map(float, p[:3]), p[3], q, m) for p, q, m in zip(properties, quote.tolist(), move.tolist())]

    # ---- cost
    def expected_cost(self, stock: StockFigures, value: float, shares: float, *, market: bool = True, broker: str | None = None,
                      position: int | None = None) -> CostEstimate:
        return self.expected_costs([OrderToPrice(stock, value, shares, market, broker, position)])[0]

    def expected_costs(self, orders: Sequence[OrderToPrice]) -> list[CostEstimate]:
        """The same for all orders of a run together, which is much faster than one by one."""
        if not orders:
            return []
        value, volume, range_bps = (np.array(x, dtype="float64") for x in zip(*((x.value, x.stock.dollar_volume, x.stock.range_bps) for x in orders)))
        log_value, log_volume = np.log(np.maximum(value, 1.0)), np.log(volume)
        quote = np.array([x.stock.quote_bps for x in orders])
        costs = quote[:, None] * self._trees.predict({
            "quote_bps": quote, "price": np.array([x.stock.price for x in orders]), "log_dollar_volume": log_volume,
            "log_range_bps": np.log(range_bps), "log_value": log_value, "log_shares": np.log([max(x.shares, 0.001) for x in orders]),
            "log_share_of_volume": log_value - log_volume, "market": np.array([float(x.market) for x in orders])}, [b.number for b in self._brokers])
        at_that_time = np.array([1.0 if x.position is None else self.spread_factor(x.stock, x.position) for x in orders])
        costs = np.where(costs > 0, costs * at_that_time[:, None], costs)       # Below 0: filled better than the middle. A wider spread does not make that better
        # The square-root law: a large order moves the price itself, by the volatility of a day times the root of its share of the daily volume
        costs += (self._impact * np.interp(log_value, self._impact_logs, (0, 1)) * range_bps / DAY_RANGE * np.sqrt(value / volume))[:, None]
        out = []
        for x, row, typical, half_spread in zip(orders, costs.tolist(), np.median(costs, axis=1).tolist(), (quote * at_that_time).tolist()):
            own, is_new = self._find_broker(x.broker), x.stock.days < self.new_below_days
            bps = typical if own is None else row[own]
            error = self._error("new" if is_new else "unknown" if own is None else "known", half_spread, bps)
            unusual = x.value > self.usual_size_usd or x.value > self.usual_share_of_volume * x.stock.dollar_volume
            out.append(CostEstimate(bps, error, min(row), max(row), None if own is None else self._brokers[own].name, is_new, unusual))
        return out

    def _error(self, kind: str, half_spread: float, cost: float) -> float:
        fixed, of_spread, of_cost = self._errors[kind]
        return fixed + of_spread * half_spread + of_cost * max(cost, 0.0)

    def common_error(self, half_spread: float, cost: float) -> float:
        """How far the average cost of orders in many different stocks can be wrong, in bps. Errors of single stocks even out, but not those that all stocks share,
        for example when a broker or a whole month was cheaper than the others. Half of the spread and the cost are averages over these orders."""
        return self._error("average", half_spread, cost)

    def _find_broker(self, text: str | None) -> int | None:
        """The broker that the text names. None when it fits none of them, or more than one. The name of a broker alone always counts, also when the file does not
        list it because it can be a part of other names: `Public`, but not `Public Bank`."""
        key = (text or "").strip().lower()
        if key not in self._broker_of:
            found = [i for i, b in enumerate(self._brokers) if key == b.name.lower() or b.named and b.named.search(key)]
            self._broker_of[key] = found[0] if len(found) == 1 else None
        return self._broker_of[key]

    # ---- time of day
    @staticmethod
    def _kind(kinds: Sequence[_Pattern], stock: StockFigures) -> int:
        cents = 2 * stock.quote_bps / 10_000 * stock.price * 100
        return next(i for i, k in enumerate(kinds) if cents <= k.most_cents and stock.quote_bps <= k.most_quote)

    def move_factor(self, stock: StockFigures, position: int) -> float:
        """1.0 is the average minute of the trading day."""
        return self._move_kinds[self._kind(self._move_kinds, stock)].factors[position]

    def spread_factor(self, stock: StockFigures, position: int) -> float:
        """1.0 is the average over all orders of the trading day."""
        return self._spread_kinds[self._kind(self._spread_kinds, stock)].factors[position]

    def half_spread(self, stock: StockFigures, position: int) -> float:
        """Half of the usual quoted spread at this time of day, in bps."""
        return stock.quote_bps * self.spread_factor(stock, position)

    def usual_move(self, stock: StockFigures, position: int, local_bps: float | None = None) -> float:
        """Usual price change from one minute to the next at this time of day, in bps. `local_bps` is what was measured in the hour around the order, already
        divided by the factors of its minutes."""
        return self._level(stock, local_bps) * self.move_factor(stock, position)

    def _level(self, stock: StockFigures, local_bps: float | None) -> float:
        """The movement in an average minute: the usual one of such a stock, and that of the hour around the order, weighted."""
        return stock.move_bps if local_bps is None else stock.move_bps ** (1 - self._local_weight) * local_bps ** self._local_weight

    def _day(self, stock: StockFigures, minutes: int) -> tuple[np.ndarray, list[float]]:
        """For a trading day with this many minutes: the factor of each minute, and the sum of their squares from the open to each minute."""
        key = self._kind(self._move_kinds, stock), minutes
        if key not in self._days:
            factors = np.array(self._move_kinds[key[0]].factors)[list(day_positions(minutes))]
            self._days[key] = factors, [0.0, *np.cumsum(factors ** 2).tolist()]
        return self._days[key]

    def move_factors(self, stock: StockFigures, minutes: int) -> np.ndarray:
        """The factor for each minute of a trading day with this many minutes: 390, or 210 when it ends at 13:00."""
        return self._day(stock, minutes)[0]

    def random_bps(self, stock: StockFigures, minutes: int, start: float, fills: Sequence[tuple[float, float]], local_bps: float | None = None) -> float:
        """How far the price movement alone takes 9 of 10 orders away from their expected cost, in bps.

        `start` is the time of the reference price. `fills` has, for each fill, its share of the order and its time, earliest first. Times are in minutes after
        the open of a day with this many `minutes`. The movement is added up minute by minute, because a minute at the open moves the price more than one at noon.
        What was filled early had less time to move than what was filled late.
        """
        squares = self._day(stock, minutes)[1]

        def until(at: float) -> float:
            minute = min(max(int(at), 0), minutes - 1)
            return squares[minute] + (at - minute) * (squares[minute + 1] - squares[minute])
        variance, reached, still_open, begin = 0.0, 0.0, 1.0, until(start)
        for share, at in fills:
            now = max(until(at) - begin, reached)
            variance += (now - reached) * still_open ** 2
            reached, still_open = now, still_open - share
        first = day_positions(minutes)[min(max(int(fills[0][1]), 0), minutes - 1)]
        return math.hypot(self.range_90 * self._level(stock, local_bps) * math.sqrt(variance), self.bounce * self.half_spread(stock, first))
