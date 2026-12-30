"""Create the demo files in data/samples. The trades are invented; only the market prices around them are real.

Usage: python scripts/make_demo_data.py            writes the four files from the list of orders in data/samples/plan/orders.csv, always the same
       python scripts/make_demo_data.py --invent   invents the orders again and replaces that list. This needs the Alpaca keys in .env and half an
                                                   hour, because every order gets its price from the real bid and ask of its second

The trades have to show what the app can find, so their results are chosen: each strategy has a story (see STORY), and an idea is kept only when
the real prices afterwards give the result that the story needs. That uses knowledge of the future, so the results say nothing about real trading.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pandas as pd

from trade_performer.domain import fix_tags as tags
from trade_performer.domain.algorithms import ALGORITHMS, PARAMETERS, PARTICIPATION_RATE, Kind
from trade_performer.domain.config import RegimeConfig, VolatilityConfig
from trade_performer.domain.enums import Regime
from trade_performer.domain.models import DailyBar
from trade_performer.domain.services.regime import classify_regime
from trade_performer.domain.services.sessions import SessionClock
from trade_performer.infrastructure.config.settings import ROOT, get_settings
from trade_performer.infrastructure.ingestion.fix_parser import SOH
from trade_performer.infrastructure.ingestion.fix_writer import fix_message

OUT, PRICES = ROOT / "data" / "samples", ROOT / ".local" / "demo_prices"
NY, SECOND, MINUTE = ZoneInfo("America/New_York"), timedelta(seconds=1), timedelta(minutes=1)
SEED, FIRST, LAST = 203, date(2026, 8, 3), date(2026, 12, 28)
STEP = 5                                    # The strategies decide at the end of five-minute bars, as many real ones do

# Half of the usual quoted spread in bps, rounded. It is used while the trades are chosen, and as a limit for quotes that are far too wide
LARGE = {
    "AAPL": 0.6, "MSFT": 1.2, "NVDA": 0.5, "AMZN": 1, "GOOGL": 0.8, "META": 1.9, "TSLA": 1.3, "AVGO": 1.6, "BRK.B": 1.8, "JPM": 1.9, "LLY": 5,
    "V": 1.8, "WMT": 0.9, "XOM": 1.6, "AMD": 3, "INTC": 1, "NFLX": 1, "COST": 2.7, "BAC": 0.9, "GS": 4, "KO": 0.8, "JNJ": 2.9, "HD": 2.5,
    "NKE": 1.5, "DIS": 1.6, "CAT": 4.5, "BA": 3.3, "DAL": 3, "UBER": 1.6, "CRM": 3.6, "PLTR": 2, "COIN": 5.5, "HOOD": 3, "CVX": 1.5, "NEM": 3.2,
    "FCX": 2, "NEE": 1, "VST": 6, "PLD": 3.5, "UNH": 3, "MRNA": 7, "ASML": 2.5, "ARM": 7.5, "PDD": 2.4, "MELI": 7, "SPCX": 1.4, "CBRS": 9, "BF.B": 5}
SMALL = {"BOOT": 19, "CAKE": 12, "SHAK": 12, "CALM": 11, "PLAB": 14, "HIMS": 4, "UPST": 4.6, "WGS": 32, "UFPT": 46, "SFM": 11, "NVR": 22}
CHEAP = {"GRAB": 16, "PLUG": 26, "AMC": 18, "JBLU": 13, "LCID": 12}
FUNDS = {"QQQ": 0.2, "TLT": 0.6}
LISTED = {"ANT": 2.5}                       # On the market since 19 November 2026
SPREAD = LARGE | SMALL | CHEAP | FUNDS | LISTED
LIVELY = ("NVDA", "TSLA", "AMD", "PLTR", "COIN", "HOOD", "SPCX", "CBRS", "MRNA", "INTC", "META", "NFLX", "ARM", "BA", "AVGO", "AMZN")
ALL_HOURS = ("NVDA", "TSLA", "AAPL", "AMD", "PLTR", "AMZN", "HOOD", "INTC")                    # Traded enough before the open and after the close
OTHER_NOTATION = {"BRK.B": "BRK/B", "BF.B": "BF-B"}                                            # Brokers write share classes in different ways

# Average and variation of what an order pays, as a share of the half spread: at 1.0 a buyer pays the full ask, at 0 the middle between bid and ask.
# Small orders at US brokers usually pay less than half of it. Broker A is like them, B is expensive, and C fills close to the middle
BROKERS = {"DemoBroker A": (0.32, 0.16), "DemoBroker B": (1.50, 0.35), "DemoBroker C": (0.00, 0.13)}
# The same average as it is assumed while the trades are chosen. It stands apart, so that new costs of a broker do not lead to other trades
ASSUMED = {"DemoBroker A": 0.42, "DemoBroker B": 1.60, "DemoBroker C": 0.28}
FED_DAYS = (date(2026, 9, 16), date(2026, 10, 28), date(2026, 12, 9))                          # The decision is published at 14:00
SHORT_DAYS = (date(2026, 11, 27), date(2026, 12, 24))                                          # The exchange closes at 13:00
REPORTS = {"NFLX": date(2026, 10, 20), "NVDA": date(2026, 11, 17)}                             # Quarterly results, published after the close


@dataclass(frozen=True, slots=True)
class Strategy:
    name: str
    kind: str                               # MANUAL or ALGO
    months: tuple[int, ...]                 # Closed trades from August to December
    risk: float                             # Usual loss in USD when the stop is reached
    stop: tuple[float, float]               # Distance of the stop, as a share of the usual daily range of the stock
    reward: tuple[float, float]             # Distance of the target, in multiples of the stop
    hold: tuple[int, int]                   # Longest holding time in minutes, or in trading days for SWING-4
    least: float                            # A winning trade gains at least this multiple of the risk


STORY = {s.name: s for s in (
    # Breakout after the open. It loses in the first half hour, and earns that back later in the morning
    Strategy("ORB-1", "ALGO", (19, 19, 19, 18, 17), 90, (0.10, 0.18), (1.7, 2.3), (15, 40), 0.7),
    # Against the last move. It works until October; from November it wins less often and holds its positions for longer
    Strategy("MR-2", "ALGO", (17, 17, 17, 18, 17), 150, (0.18, 0.28), (1.65, 2.0), (15, 45), 0.5),
    # With the daily trend: the strategy with an advantage
    Strategy("TREND-3", "ALGO", (20, 20, 20, 19, 18), 170, (0.28, 0.42), (1.7, 2.6), (90, 300), 0.7),
    # Held overnight, for two to eight trading days
    Strategy("SWING-4", "MANUAL", (8, 9, 10, 9, 7), 230, (1.1, 1.9), (1.65, 2.4), (2, 8), 0.4),
    # Decided by feel: small gains and large losses, often without a stop or against the trend
    Strategy("DISC", "MANUAL", (15, 14, 14, 14, 13), 170, (0.25, 0.45), (0.8, 2.4), (30, 240), 0.05))}
BLOCK = "BLOCK-5"                           # Large orders worked by an algorithm. Only in the FIX log


def chance_to_win(name: str, day: date, minute: float) -> float:
    if name == "ORB-1":
        return 0.27 if minute < 30 else 0.60
    if name == "MR-2":
        return 0.60 if day.month < 11 else 0.26
    return {"TREND-3": 0.56, "SWING-4": 0.50, "DISC": 0.55}[name]


@dataclass(slots=True)
class Order:
    symbol: str
    side: str                               # BUY, SELL, or SELL_SHORT
    quantity: int
    sent: datetime                          # UTC
    type: str = "MARKET"                    # MARKET, LIMIT, or STOP
    limit: float | None = None
    stop: float | None = None               # Planned stop and target, on the opening order
    target: float | None = None
    touched: datetime | None = None         # The minute in which an order that waits reaches its price, or the open
    level: float | None = None              # That price
    fills: list[tuple[datetime, int, float]] = field(default_factory=list)
    id: str = ""
    file: str = "CSV"                       # CSV, JSON, or FIX
    strategy: str = ""
    broker: str = ""
    scenario: str = ""
    algorithm: str = ""                     # TargetStrategy (847)
    settings: dict[str, str] = field(default_factory=dict)

    @property
    def sign(self) -> int:
        return 1 if self.side == "BUY" else -1


# ---- real prices
class Market:
    """Prices of the whole US market from the user's free Alpaca account. They may not be passed on, so they stay in a folder that Git ignores."""
    PER_MINUTE = 38                         # The account allows 200 requests per minute, and the app may need some of them

    def __init__(self, folder: Path):
        self.folder, self.clock, self._sent = folder, SessionClock(), deque()
        (folder / "minutes").mkdir(parents=True, exist_ok=True)
        keys = get_settings()
        self._client = httpx.Client(base_url="https://data.alpaca.markets/v2/stocks", timeout=60, headers={
            "APCA-API-KEY-ID": keys.alpaca_api_key.get_secret_value(), "APCA-API-SECRET-KEY": keys.alpaca_secret_key.get_secret_value()})
        self._kept = folder / "quotes.json"
        self._known: dict[str, list | str] = json.loads(self._kept.read_text()) if self._kept.exists() else {}
        self.days = self.clock.sessions_between(FIRST, LAST)
        self._daily = self._load_daily()
        self._regimes: dict[tuple[str, date], Regime] = {}
        self._minutes: dict[date, dict[str, np.ndarray]] = {}

    def _get(self, path: str, **params) -> dict:
        for wait in (2, 5, 20, 60, None):
            while self._sent and time.monotonic() - self._sent[0] > 60:
                self._sent.popleft()
            if len(self._sent) >= self.PER_MINUTE:
                time.sleep(max(0, 60.5 - (time.monotonic() - self._sent[0])))
            self._sent.append(time.monotonic())
            try:
                r = self._client.get(path, params={**params, "feed": "sip"})
                if r.status_code < 429:
                    return r.raise_for_status().json()
            except httpx.TransportError:
                pass
            if wait is None:
                raise SystemExit("Alpaca does not answer. Start the script again later; what was loaded is kept.")
            time.sleep(wait)
        raise AssertionError("unreachable")

    def _bars(self, timeframe: str, start: str, end: str) -> pd.DataFrame:
        rows, page = [], {}
        while True:
            got = self._get("/bars", symbols=",".join(SPREAD), timeframe=timeframe, start=start, end=end, limit=10000, adjustment="raw", **page)
            rows += [(s, *(b[k] for k in "tohlcv")) for s, bars in (got.get("bars") or {}).items() for b in bars]
            if not got.get("next_page_token"):
                return pd.DataFrame(rows, columns=["symbol", "start", "open", "high", "low", "close", "volume"])
            page = {"page_token": got["next_page_token"]}

    def _load_daily(self) -> dict[str, list[DailyBar]]:
        file = self.folder / "daily.parquet"
        if not file.exists():
            self._bars("1Day", "2026-02-02", LAST.isoformat()).to_parquet(file)
        def bar(r) -> DailyBar:
            return DailyBar(date.fromisoformat(r.start[:10]), *(Decimal(str(x)) for x in (r.open, r.high, r.low, r.close, r.volume)))
        return {s: [bar(r) for r in g.itertuples()] for s, g in pd.read_parquet(file).groupby("symbol")}

    def minutes(self, symbol: str, day: date) -> np.ndarray:
        """Open, high, low, close, and volume for each minute of the regular session. A minute without a trade repeats the last price."""
        if day not in self._minutes:
            file, (opened, closed) = self.folder / "minutes" / f"{day}.parquet", self.clock.hours(day)
            if not file.exists():
                self._bars("1Min", f"{opened:%Y-%m-%dT%H:%M:%SZ}", f"{closed:%Y-%m-%dT%H:%M:%SZ}").to_parquet(file)
            table = {}
            for s, g in pd.read_parquet(file).groupby("symbol"):
                at = ((pd.to_datetime(g.start, utc=True) - opened) / MINUTE).astype(int)
                b = g.set_index(at)[["open", "high", "low", "close", "volume"]].reindex(range(self.length(day)))
                close = b.close.ffill().fillna(b.open.dropna().iloc[0])
                table[s] = np.column_stack([*(b[k].fillna(close) for k in ("open", "high", "low")), close, b.volume.fillna(0)])
            self._minutes[day] = table
        return self._minutes[day][symbol]

    def length(self, day: date) -> int:
        opened, closed = self.clock.hours(day)
        return (closed - opened) // MINUTE

    def at(self, symbol: str, moment: datetime) -> float:
        """The price at a moment of the regular session, from the one-minute bars. Outside these hours: the nearest price inside."""
        day = moment.astimezone(NY).date()
        bars, minute = self.minutes(symbol, day), (moment - self.clock.hours(day)[0]) / MINUTE
        if minute <= 0:
            return bars[0, 0]
        i = min(int(minute), len(bars) - 1)
        before = bars[i - 1, 3] if i else bars[0, 0]
        return before + (bars[i, 3] - before) * min(minute - i, 1)

    def history(self, symbol: str, day: date) -> list[DailyBar]:
        return [b for b in self._daily[symbol] if b.day < day]

    def first_close(self, symbol: str) -> float:
        """The first price of the list, to sort the stocks from cheap to expensive."""
        return float(self._daily[symbol][0].close)

    def daily_range(self, symbol: str, day: date) -> float:
        """The usual distance between the high and the low of a day, as a share of the price."""
        bars = self.history(symbol, day)[-14:]
        if not bars:                                                                # The first day of a new stock: judged by its first hour
            table = self.minutes(symbol, day)
            hour = table[(start := int((table[:, 4] > 0).argmax())):start + 60]
            return float((hour[:, 1].max() - hour[:, 2].min()) / hour[-1, 3] * math.sqrt(390 / 60))
        return float(np.mean([float((b.high - b.low) / b.close) for b in bars]))

    def trend(self, symbol: str, day: date) -> int:
        """1 when the app calls the market trend on this day bullish, -1 when bearish, otherwise 0."""
        if (symbol, day) not in self._regimes:
            self._regimes[symbol, day] = classify_regime(symbol, day, self.history(symbol, day), RegimeConfig(), VolatilityConfig()).label
        return {Regime.BULLISH: 1, Regime.BEARISH: -1}.get(self._regimes[symbol, day], 0)

    def quote(self, symbol: str, at: datetime) -> tuple[float, float]:
        """The last bid and ask up to this second."""
        key = f"{symbol} {at:%Y-%m-%dT%H:%M:%SZ}"
        if key not in self._known:
            for back in (1, 30, 600):
                got = self._get("/quotes", symbols=symbol, start=f"{at - back * MINUTE:%Y-%m-%dT%H:%M:%SZ}", end=key[-20:], limit=20, sort="desc")
                good = [(q["bp"], q["ap"]) for q in (got.get("quotes") or {}).get(symbol, []) if 0 < q["bp"] <= q["ap"] < 1.2 * q["bp"]]
                if good:
                    break
            else:
                raise SystemExit(f"There is no bid and ask for {key}. Try another seed.")
            self._keep(key, good[0])
        return tuple(self._known[key])

    def crossing(self, symbol: str, minute: datetime, level: float, rising: bool) -> datetime:
        """The second in which the price goes through a level, inside a minute in which it did."""
        start, end = (f"{x:%Y-%m-%dT%H:%M:%SZ}" for x in (minute, minute + MINUTE))
        key = f"{symbol} {start} {level:.4f}"
        if key not in self._known:
            rows = (self._get("/trades", symbols=symbol, start=start, end=end, limit=10000).get("trades") or {}).get(symbol, [])
            hits = [x["t"] for x in rows if (x["p"] >= level if rising else x["p"] <= level) and not set(x["c"]) - {"@", "F", "I", "T", " "}]
            self._keep(key, hits[0][:19] + "Z" if hits else f"{minute + 30 * SECOND:%Y-%m-%dT%H:%M:%SZ}")
        return datetime.fromisoformat(self._known[key])

    def _keep(self, key: str, value: Sequence[float] | str) -> None:
        self._known[key] = value
        if len(self._known) % 25 == 0:
            self.save()

    def save(self) -> None:
        self._kept.write_text(json.dumps(self._known))


# ---- choosing the trades
def cents(price: float, up: bool | None = None) -> float:
    """A price that an exchange accepts for an order: whole cents, or four decimals below one dollar."""
    size = 100 if price >= 1 else 10_000
    return (round(price * size) if up is None else math.ceil(price * size - 1e-6) if up else math.floor(price * size + 1e-6)) / size


def usual_quantity(rng: random.Random, value: float, price: float, volume: float = math.inf) -> int:
    """People like round numbers. Expensive shares and some small orders give odd lots."""
    q = min(value / price, volume / 4)
    if rng.random() < 0.08:
        return max(1, int(q))
    step = next((s for limit, s in ((2000, 500), (500, 100), (150, 50), (40, 10), (12, 5)) if q >= limit), 1)
    return max(1, round(q / step) * step)


class Inventor:
    """Chooses the trades from the one-minute prices. The same seed gives the same trades."""

    def __init__(self, market: Market, seed: int):
        self.m, self.rng, self.used = market, random.Random(seed), Counter()
        # The times of the positions of each strategy in each stock. Two at the same time would be one trade
        self.busy: dict[tuple[str, str], list[tuple[datetime, datetime]]] = defaultdict(list)
        self.decks: dict[tuple, list] = defaultdict(list)
        self.by_price = sorted(SPREAD, key=lambda s: market.first_close(s))
        change = {d: market.minutes("QQQ", d)[-1, 3] / market.minutes("QQQ", d)[0, 0] for d in market.days}
        self.bad_days = set(sorted(change, key=change.get)[:5])                                     # The weakest days: nearly everything goes wrong

    # ---- helpers
    def moment(self, day: date, minute: float, seconds: float = 0) -> datetime:
        return self.m.clock.hours(day)[0] + minute * MINUTE + round(seconds) * SECOND

    def price(self, symbol: str, day: date, minute: int) -> float:
        bars = self.m.minutes(symbol, day)
        return bars[minute - 1, 3] if minute else bars[0, 0]

    def deal(self, key: tuple, cards: Sequence) -> object:
        """Choose at random, but like a dealer of cards: each card comes once before one of them comes again."""
        if not self.decks[key]:
            self.decks[key] = self.rng.sample(cards, len(cards))
        return self.decks[key].pop()

    def broker(self, strategy: str, symbol: str) -> str:
        """Dealt, so that every broker gets the same mix of strategies and of stocks with a narrow and with a wide spread."""
        return self.deal((strategy, SPREAD[symbol] >= 10), ["DemoBroker A"] * 4 + ["DemoBroker B"] * 3 + ["DemoBroker C"] * 3)

    def symbol(self, strategy: str, fifth: int | None = None) -> str:
        """Every stock gets its turn, but each strategy has its favourites. `fifth`: only from this part of the list, sorted by price."""
        weights = {s: 0.0 if s in LISTED else 1.0 if s in LARGE or s in FUNDS else 1.6 for s in SPREAD}
        if strategy == "ORB-1":
            weights |= {s: 2.5 for s in LIVELY} | {s: 0.4 for s in ("TLT", "KO", "JNJ", "NVR", "BF.B")}
        if strategy == "DISC":
            weights |= {s: 2.0 for s in (*CHEAP, "SPCX", "TSLA", "NVDA", "HIMS", "UPST")}
        edges = np.cumsum([weights[s] / (1 + self.used[s]) ** 1.5 for s in self.by_price])
        place = self.rng.random() if fifth is None else (fifth + self.rng.random()) / 5
        return self.by_price[int(np.searchsorted(edges, place * edges[-1], side="right"))]

    def free(self, strategy: str, symbol: str, start: datetime, end: datetime) -> bool:
        return all(end + 2 * MINUTE < a or start > b + 2 * MINUTE for a, b in self.busy[strategy, symbol])

    def result(self, orders: Sequence[Order], broker: str) -> float:
        """Estimated profit after costs. The real bid and ask follow later, when the choice is made."""
        def one(o: Order) -> float:
            price = o.level or self.m.at(o.symbol, o.touched or o.sent)
            return -o.sign * o.quantity * price - o.quantity * price * SPREAD[o.symbol] * ASSUMED[broker] / 10_000 - 0.35 - 0.0035 * o.quantity
        return sum(map(one, orders))

    def delay(self, name: str) -> float:
        """Seconds between the decision and the order: a program is quick, a person needs a moment."""
        return self.rng.uniform(1, 3) if STORY[name].kind == "ALGO" else self.rng.uniform(6, 170)

    # ---- one idea of each kind
    def intraday(self, s: Strategy, symbol: str, day: date, minute: int | None = None) -> list[Order] | None:
        """A position that is opened and closed on one day."""
        rng, length = self.rng, self.m.length(day)
        end, daily, trend = length - STEP, self.m.daily_range(symbol, day), self.m.trend(symbol, day)
        steps = {"MR-2": (9, (length - 25) // STEP), "TREND-3": (6, (length - 90) // STEP), "DISC": (1, (length - 30) // STEP)}
        g = STEP * rng.randint(*steps[s.name]) if minute is None else minute - minute % STEP
        now, opened = self.price(symbol, day, g), self.price(symbol, day, 0)
        lose, reward, hold = (rng.uniform(*x) for x in (s.stop, s.reward, s.hold))
        lose *= daily
        if s.name == "ORB-1":
            sign = 1 if now > opened else -1
        elif s.name == "MR-2":
            move = now / self.price(symbol, day, max(0, g - 30)) - 1
            if abs(move) < 0.12 * daily:
                return None
            sign = -1 if move > 0 else 1
            if day.month >= 11:
                lose, hold = lose * 1.3, rng.uniform(75, 190)
        elif s.name == "TREND-3":
            sign = trend
            if sign * (now - opened) <= 0:                                          # Only when the day goes the same way
                return None
        else:
            sign = -trend if trend and rng.random() < 0.55 else rng.choice((1, -1))
        win, planned = lose * reward, s.name != "DISC" or rng.random() < 0.6
        out_win, out_lose = win, lose
        if s.name == "DISC":                                                        # Takes small gains, and without a stop waits far too long
            out_win, out_lose = daily * rng.uniform(0.10, 0.22), lose if planned else daily * rng.uniform(0.45, 0.80)
        last = min(end, g + STEP * round(hold / STEP))
        if last < g + STEP:
            return None
        change = ((k, sign * (self.price(symbol, day, k) / now - 1)) for k in range(g + STEP, last + 1, STEP))
        out = next((k for k, r in change if r <= -out_lose or r >= out_win), last)
        value, ceiling = s.risk * rng.lognormvariate(0, 0.3) / lose, 90_000
        if rng.random() < 0.03:                                                     # Now and then far more than usual
            value, ceiling = value * 2.5, 150_000
        volume = self.m.minutes(symbol, day)[max(0, g - 15):g + 15, 4].sum() / 6 + 1            # What the market trades in five minutes
        q = usual_quantity(rng, min(value, ceiling), now, volume)
        opening = Order(symbol, "BUY" if sign > 0 else "SELL_SHORT", q, self.moment(day, g, self.delay(s.name)))
        if planned:
            opening.stop, opening.target = cents(now * (1 - sign * lose)), cents(now * (1 + sign * win))
        return [opening, Order(symbol, "SELL" if sign > 0 else "BUY", q, self.moment(day, out, self.delay(s.name)))]

    def swing(self, symbol: str, day: date) -> list[Order] | None:
        """A position that is held overnight, for two to eight trading days."""
        rng, s, m = self.rng, STORY["SWING-4"], self.m
        daily, trend = m.daily_range(symbol, day), m.trend(symbol, day)
        g = min(STEP * (rng.randint(66, 76) if rng.random() < 0.5 else rng.randint(7, 60)), m.length(day) - STEP)
        sign = trend if trend and rng.random() < 0.7 else rng.choice((1, 1, -1))
        now, lose, i = self.price(symbol, day, g), rng.uniform(*s.stop) * daily, m.days.index(day)
        win, count = lose * rng.uniform(*s.reward), rng.randint(*s.hold)
        days = m.days[i + 1:i + 1 + count]
        if len(days) < count:
            return None
        change = ((d, k, sign * (self.price(symbol, d, k) / now - 1)) for d in days for k in range(STEP, m.length(d), STEP))
        out = next(((d, k) for d, k, r in change if r <= -lose or r >= win), (days[-1], m.length(days[-1]) - STEP * rng.randint(2, 12)))
        q = usual_quantity(rng, s.risk * rng.lognormvariate(0, 0.3) / lose, now)
        opening = Order(symbol, "BUY" if sign > 0 else "SELL_SHORT", q, self.moment(day, g, self.delay(s.name)), stop=cents(now * (1 - sign * lose)),
                        target=cents(now * (1 + sign * win)))
        return [opening, Order(symbol, "SELL" if sign > 0 else "BUY", q, self.moment(*out, self.delay(s.name)))]

    # ---- variations: more steps, and orders that wait for their price
    def in_steps(self, name: str, orders: list[Order]) -> tuple[list[Order], str]:
        """Some positions are built or closed in two steps."""
        rng, (first, last), m = self.rng, orders, self.m
        draw, entry = rng.random(), m.at(first.symbol, first.sent)
        if first.quantity < 8 or last.sent - first.sent < 40 * MINUTE:
            return orders, ""
        gain = abs(m.at(last.symbol, last.sent) / entry - 1)
        days = m.clock.sessions_between(first.sent.astimezone(NY).date(), last.sent.astimezone(NY).date())
        times = (self.moment(d, g) for d in days for g in range(STEP, m.length(d), STEP))
        steps = [t for t in times if first.sent + 10 * MINUTE < t < last.sent - 10 * MINUTE]

        def when(change: float) -> datetime | None:
            """The first step at which the position has gained this much, or lost it when the number is negative."""
            moves = ((t, first.sign * (m.at(first.symbol, t) / entry - 1)) for t in steps)
            found = next((t for t, r in moves if (r >= change if change > 0 else r <= change)), None)
            return found and found + round(self.delay(name)) * SECOND
        if draw < {"SWING-4": 0.30, "TREND-3": 0.15, "DISC": 0.12}.get(name, 0):                    # DISC buys more of a position that loses
            t = when((-0.4 if name == "DISC" else 0.35) * gain)
            if t:
                more = max(1, round(first.quantity * rng.choice((0.5, 0.5, 1))))
                added = replace(first, quantity=more, sent=t, stop=None, target=None)
                return [first, added, replace(last, quantity=first.quantity + more)], "built in steps"
        elif draw < {"SWING-4": 0.55, "TREND-3": 0.30, "DISC": 0.20, "MR-2": 0.08}.get(name, 0):
            t = when(0.45 * gain)
            if t:
                part = first.quantity // 2
                return [first, replace(last, quantity=part, sent=t), replace(last, quantity=first.quantity - part)], "closed in steps"
        return orders, ""

    def waiting(self, o: Order, better: float) -> Order | None:
        """The same order with a limit away from the market. It is filled in the first minute in which the price goes through the limit."""
        day, buys = o.sent.astimezone(NY).date(), o.side == "BUY"
        bars, start = self.m.minutes(o.symbol, day), (o.sent - self.m.clock.hours(day)[0]) // MINUTE
        limit = cents(self.m.at(o.symbol, o.sent) * (1 - o.sign * better), up=not buys)
        through = limit - o.sign * (0.01 if limit >= 1 else 0.0001)
        k = next((k for k in range(start + 1, min(start + 45, len(bars) - 1)) if (bars[k, 2] <= through if buys else bars[k, 1] >= through)), None)
        return k and replace(o, type="LIMIT", limit=limit, touched=self.moment(day, k), level=limit)

    def stop_order(self, orders: list[Order]) -> list[Order] | None:
        """The same trade with a stop order that waits at the exchange from the first minute on, for a position that reached its stop."""
        first, last = orders
        if first.stop is None:
            return None
        day, sells = first.sent.astimezone(NY).date(), last.side == "SELL"
        bars, start = self.m.minutes(first.symbol, day), (first.sent - self.m.clock.hours(day)[0]) // MINUTE
        k = next((k for k in range(start + 1, len(bars) - 5) if (bars[k, 2] <= first.stop if sells else bars[k, 1] >= first.stop)), None)
        if k is None or k < start + 8 or self.moment(day, k) > last.sent:                           # Later than five minutes: it clearly waited
            return None
        return [first, replace(last, type="STOP", sent=first.sent + 5 * SECOND, touched=self.moment(day, k), level=first.stop)]

    def for_the_open(self, orders: list[Order]) -> list[Order]:
        """The opening order is sent before the open and filled in the opening auction."""
        opened = self.m.clock.hours(orders[0].sent.astimezone(NY).date())[0]
        return [replace(orders[0], sent=opened - self.rng.randint(9, 70) * MINUTE, touched=opened), *orders[1:]]

    # ---- keeping an idea
    def keep(self, name: str, orders: list[Order], scenario: str, until: datetime | None = None, broker: str = "") -> list[Order]:
        symbol, kind = orders[0].symbol, STORY[name].kind
        self.busy[name, symbol].append((orders[0].sent, until or orders[-1].touched or orders[-1].sent))
        self.used[symbol] += 1
        broker = broker or self.broker(name, symbol)
        for o in orders:
            o.strategy, o.broker, o.scenario = name, broker, scenario
            if not o.touched and self.rng.random() < (0.30 if kind == "ALGO" else 0.35):
                o.type = "LIMIT"                                                                    # Filled at once, its limit follows from the fill
        return orders

    def idea(self, name: str, day: date, symbol: str | None = None, minute: int | None = None, scenario: str = "", tries: int = 800,
             change: Callable[[list[Order]], list[Order] | None] | None = None, wanted: bool | None = None) -> list[Order]:
        """Look for a trade on this day until the result fits. The result is drawn before the search, so losing trades are not simply skipped."""
        rng, m, early, story = self.rng, self.m, self.rng.random() < 0.55, STORY[name]
        fifth = None if symbol else self.deal((name,), range(5))                                    # Keeps the usual number of shares the same
        for attempt in range(tries):
            strict = attempt < tries // 3
            s = symbol or self.symbol(name, fifth if strict else None)
            if (name == "TREND-3" and not m.trend(s, day)) or (not symbol and len(m.history(s, day)) < 20):
                continue
            start = minute
            if name == "ORB-1" and minute is None:
                start = STEP * rng.randint(*((1, 5) if early else (6, 17)))
            elif name == "TREND-3" and minute is None and early and strict:                         # Mostly soon after the first half hour
                start = STEP * rng.randint(6, 11)
            orders = self.swing(s, day) if name == "SWING-4" else self.intraday(story, s, day, start)
            if not orders:
                continue
            after_open = (orders[0].sent - m.clock.hours(day)[0]) / MINUTE
            if wanted is None:
                wanted = rng.random() < chance_to_win(name, day, after_open) * (0.3 if day in self.bad_days else 1)
            elif attempt == tries // 2 and not change:                                              # A fixed stock and minute can allow only one
                wanted = not wanted
            steps = ""
            if change:
                orders = change(orders)
            else:
                orders, steps = self.in_steps(name, orders)
                if story.kind == "MANUAL" and rng.random() < 0.28:                                  # Waits for a better price at the entry
                    patient = self.waiting(orders[0], m.daily_range(s, day) * rng.uniform(0.04, 0.12))
                    if not patient or patient.touched + 5 * MINUTE > orders[1].sent:
                        continue
                    orders[0], steps = patient, steps or "resting limit order"
            if not orders or not self.free(name, s, orders[0].sent, orders[-1].touched or orders[-1].sent):
                continue
            if name == "ORB-1" and not wanted and orders[-1].sent - orders[0].sent > 6 * MINUTE and rng.random() < (0.95 if after_open < 30 else 0.5):
                continue                                                                            # Most losses after the open come at once
            broker = self.broker(name, s)
            profit = self.result(orders, broker)
            if profit >= story.least * story.risk if wanted else profit <= -0.06 * story.risk:
                return self.keep(name, orders, scenario or steps, broker=broker)
            self.decks[name, SPREAD[s] >= 10].append(broker)
        raise SystemExit(f"No {name} trade fits on {day}. Try another seed.")

    # ---- situations that must be in the data, whatever the seed
    def reversal(self, day: date) -> list[Order]:
        """One order closes a position and opens the opposite one."""
        rng, m = self.rng, self.m
        for _ in range(2000):
            s, a = self.symbol("DISC"), STEP * rng.randint(8, 30)
            b, c = a + STEP * rng.randint(4, 12), a + STEP * rng.randint(16, 34)
            if SPREAD[s] >= 10 or c > m.length(day) - STEP or len(m.history(s, day)) < 20:
                continue
            p, sign = [self.price(s, day, g) for g in (a, b, c)], rng.choice((1, -1))
            moves = [sign * (x / y - 1) / m.daily_range(s, day) for x, y in ((p[1], p[0]), (p[1], p[2]))]
            times = [self.moment(day, g, self.delay("DISC")) for g in (a, b, c)]
            if -0.35 < moves[0] < -0.10 and 0.08 < moves[1] < 0.35 and self.free("DISC", s, times[0], times[2]):       # Wrong at first, then right
                q, sides = usual_quantity(rng, 14_000, p[0]), ("BUY", "SELL_SHORT", "BUY") if sign > 0 else ("SELL_SHORT", "BUY", "SELL")
                return self.keep("DISC", [Order(s, side, n, t) for side, n, t in zip(sides, (q, 2 * q, q), times)], "reversal")
        raise SystemExit(f"No reversal fits on {day}. Try another seed.")

    def outside_hours(self, day: date, early: bool) -> list[Order]:
        """Entry before the open, or exit after the close."""
        rng, m = self.rng, self.m
        while True:
            s, (opened, closed) = rng.choice(ALL_HOURS), m.clock.hours(day)
            start = opened - rng.randint(12, 85) * MINUTE if early else self.moment(day, STEP * rng.randint(50, 72))
            end = self.moment(day, STEP * rng.randint(4, 30)) if early else closed + rng.randint(4, 75) * MINUTE
            start, end = (t + round(self.delay("DISC")) * SECOND for t in (start, end))
            if self.free("DISC", s, start, end):
                sign, q = rng.choice((1, 1, -1)), usual_quantity(rng, 12_000, m.at(s, start))
                return self.keep("DISC", [Order(s, "BUY" if sign > 0 else "SELL_SHORT", q, start), Order(s, "SELL" if sign > 0 else "BUY", q, end)],
                                 "before the open" if early else "after the close")

    def over_the_report(self, symbol: str, day: date) -> list[Order]:
        """Bought before the company reports and sold the next morning."""
        after = self.m.days[self.m.days.index(day) + 1]
        start, end = self.moment(day, 375, 20), self.moment(after, 25, 40)
        now = self.m.at(symbol, start)
        q = usual_quantity(self.rng, 9_000, now)
        return self.keep("SWING-4", [Order(symbol, "BUY", q, start, stop=cents(now * 0.95), target=cents(now * 1.09)), Order(symbol, "SELL", q, end)],
                         "held over a company report")

    def still_open(self, name: str, day: date, part: str = "") -> list[Order]:
        while True:
            s = self.symbol(name)
            if not self.free(name, s, self.moment(day, 0), self.moment(LAST, 390)):
                continue
            g = min(STEP * self.rng.randint(12, 70), self.m.length(day) - STEP)
            now, sign, wide = self.price(s, day, g), -1 if part == "short" else 1, 1.4 * self.m.daily_range(s, day)
            q = max(2, usual_quantity(self.rng, 9_000, now))
            orders = [Order(s, "BUY" if sign > 0 else "SELL_SHORT", q, self.moment(day, g, self.delay(name)), stop=cents(now * (1 - sign * wide)),
                            target=cents(now * (1 + sign * 2 * wide)))]
            if part == "partly closed":
                later = self.m.days[self.m.days.index(day) + 2]
                orders.append(Order(s, "SELL", q // 2, self.moment(later, STEP * self.rng.randint(12, 70), self.delay(name))))
            return self.keep(name, orders, f"open {part}".strip(), until=self.moment(LAST, 390))

    def situations(self) -> list[list[Order]]:
        out, days, rng = [], self.m.days, self.rng
        for day in FED_DAYS:                                                                        # 14:00 is 270 minutes after the open
            out += [self.idea("DISC", day, s, 270, "Fed decision") for s in rng.sample(("NVDA", "TSLA", "JPM", "AMZN"), 2)]
            out += [self.idea("MR-2", day, None, 285, "Fed day"), self.idea("TREND-3", day, None, 60, "Fed day")]
        for day in SHORT_DAYS:
            out += [self.idea(name, day, None, minute, "short day")
                    for name, minute in (("ORB-1", 10), ("TREND-3", 45), ("MR-2", None), ("DISC", 165))]
        for symbol, day in REPORTS.items():
            out += [self.over_the_report(symbol, day), self.idea("DISC", days[days.index(day) + 1], symbol, 40, "after a company report")]
        out += [self.idea(name, days[days.index(date(2026, 11, 19)) + later], "ANT", minute, "newly listed") for name, later, minute in (
            ("DISC", 0, 210), ("ORB-1", 1, None), ("MR-2", 3, None), ("DISC", 8, None), ("ORB-1", 12, None), ("MR-2", 16, None), ("DISC", 21, None))]
        out += [self.reversal(days[i]) for i in (12, 47, 83)]
        out += [self.outside_hours(days[i], early)
                for i, early in ((6, True), (19, False), (30, True), (44, False), (58, True), (69, False), (85, True))]
        out += [self.idea("DISC", days[i], None, 0, "sent before the open", change=self.for_the_open) for i in (24, 52, 90)]
        out += [self.idea("DISC", days[i], None, None, "stop order", change=self.stop_order, wanted=False) for i in (9, 27, 50, 66, 88)]
        out += [self.still_open("SWING-4", days[-13], "partly closed"), self.still_open("SWING-4", days[-9], "short"),
                *(self.still_open("SWING-4", days[-i]) for i in (7, 5, 1)), *(self.still_open("DISC", days[-i]) for i in (10, 6, 4))]
        return out

    def everything(self) -> list[Order]:
        trades, months, done = self.situations(), [[d for d in self.m.days if d.month == month] for month in range(8, 13)], Counter()
        for x in trades:
            if not x[0].scenario.startswith("open"):
                done[x[0].strategy, x[-1].sent.astimezone(NY).month] += 2 if x[0].scenario == "reversal" else 1
        for name, story in STORY.items():
            for month, days, count in zip(range(8, 13), months, story.months):
                count = max(0, count - done[name, month])
                for day in sorted(self.rng.sample(days, min(count, len(days))) + self.rng.choices(days, k=max(0, count - len(days)))):
                    if name == "SWING-4":                                                           # Counted in the month in which it is closed
                        day = self.m.days[max(0, min(self.m.days.index(day), len(self.m.days) - 5) - self.rng.randint(2, 5))]
                    trades.append(self.idea(name, day))
        return sorted((o for x in trades for o in x), key=lambda o: (o.sent, o.symbol, o.strategy))


# ---- large orders and the single orders of the FIX log
# Symbol, first side, the two algorithms, value in USD, month, days until the exit, wanted result
BLOCKS = (
    ("MSFT", "BUY", tags.VWAP, tags.TWAP, 2_700_000, 8, 0, 1), ("CAKE", "BUY", tags.POV, tags.VWAP, 420_000, 8, 0, -1),
    ("JPM", "SELL_SHORT", tags.TWAP, tags.SHORTFALL, 600_000, 9, 0, 1), ("XOM", "BUY", tags.SHORTFALL, tags.TARGET_CLOSE, 500_000, 9, 0, 1),
    ("DAL", "BUY", tags.ICEBERG, tags.LIQUIDITY, 400_000, 10, 0, -1), ("SHAK", "SELL_SHORT", tags.LIQUIDITY, tags.POV, 260_000, 10, 0, 1),
    ("NEE", "BUY", tags.MINIMISE_IMPACT, tags.ICEBERG, 550_000, 11, 1, -1),
    ("WMT", "BUY", tags.TARGET_CLOSE, tags.MINIMISE_IMPACT, 480_000, 11, 1, 1), ("AMD", "SELL_SHORT", tags.OTHER, tags.OTHER, 350_000, 12, 0, -1))


def large_orders(market: Market, rng: random.Random) -> list[Order]:
    out = []
    for n, (symbol, side, first, second, value, month, later, wanted) in enumerate(BLOCKS, 1):
        days, sign = [d for d in market.days if d.month == month and market.length(d) == 390], 1 if side == "BUY" else -1
        while True:
            day = rng.choice(days[:len(days) - later])
            after, start, end = market.days[market.days.index(day) + later], STEP * rng.randint(5, 14), STEP * rng.randint(44, 52)
            if after not in days:
                continue
            windows = [(300, 389) if code == tags.TARGET_CLOSE else (g, g + rng.choice((60, 90, 120))) for code, g in ((first, start), (second, end))]
            a, b = (float(market.minutes(symbol, d)[slice(*w), 3].mean()) for d, w in ((day, windows[0]), (after, windows[1])))
            q = round(value / a / 100) * 100
            if 150 <= wanted * sign * q * (b - a) <= 1500:
                break
        for leg, code, d, window, of_side in ((1, first, day, windows[0], side), (2, second, after, windows[1], "SELL" if sign > 0 else "BUY")):
            sent = market.clock.hours(d)[0] + window[0] * MINUTE + rng.randint(1, 3) * SECOND
            o = Order(symbol, of_side, q, sent, id=f"BL{n}-{leg}", file="FIX", strategy=BLOCK, broker=("DemoBroker A", "DemoBroker C")[n % 2],
                      scenario="large order", algorithm=code)
            if leg == 1:
                o.stop, o.target = cents(a * (1 - 0.02 * sign)), cents(a * (1 + 0.035 * sign))
            work(market, rng, o, *window)
            out.append(o)
    return out


def work(market: Market, rng: random.Random, o: Order, start: int, end: int) -> None:
    """Divide the order into many fills, the way its algorithm would, and note its settings. `start` and `end` are minutes after the open."""
    day, opened, count, length = o.sent.astimezone(NY).date(), o.sent.replace(second=0) - start * MINUTE, rng.randint(16, 30), end - start
    earlier = [d for d in market.days[:market.days.index(day)] if market.length(d) == 390][-5:] or [day]
    usual, today = np.mean([market.minutes(o.symbol, d)[start:end, 4] for d in earlier], axis=0), market.minutes(o.symbol, day)[start:end, 4]
    weights, share = np.ones(length), np.arange(length) / length
    window: dict[str, object] = {"StartTime": o.sent + SECOND, "EndTime": opened + end * MINUTE}
    if o.algorithm == tags.VWAP:
        weights, settings = usual, {**window, "MaxPercent": 15}
    elif o.algorithm == tags.TWAP:
        count, settings = length // 5, {**window, "SliceMinutes": 5}
    elif o.algorithm == tags.POV:                                                   # It ends when a tenth of the market volume was enough
        enough, settings = np.cumsum(today) * 0.1 >= o.quantity, {"TargetPercent": 10, "MinPercent": 5, "MaxPercent": 20, **window}
        weights = today[:int(enough.argmax()) + 1] if enough.any() else today
        count = min(count, len(weights))
    elif o.algorithm == tags.SHORTFALL:
        weights, settings = np.exp(-3 * share), {"Urgency": "High", "MaxPercent": 20, **window}
    elif o.algorithm == tags.TARGET_CLOSE:
        weights, settings = np.exp(3 * share), {"StartTime": window["StartTime"], "Urgency": "Medium", "MaxPercent": 20}
    elif o.algorithm == tags.ICEBERG:
        shown = max(100, round(o.quantity / count / 100) * 100)
        count, settings = math.ceil(o.quantity / shown), {"DisplayQuantity": shown, **window}
    elif o.algorithm == tags.LIQUIDITY:
        count = rng.randint(6, 9)
        weights = np.repeat([rng.uniform(0.5, 2) for _ in range(count)], math.ceil(length / count))[:length]
        settings = {"MinFill": max(100, round(o.quantity / count / 400) * 100), "Urgency": "Low", **window}
    elif o.algorithm == tags.MINIMISE_IMPACT:
        weights, settings = usual, {"MaxPercent": 5, **window}
    else:
        settings = {"Name": "Momentum slicer", "Settings": "aggression 2, dark first"}
    o.settings = {k: f"{v:%Y-%m-%dT%H:%M:%SZ}" if isinstance(v, datetime) else str(v) for k, v in settings.items()}
    edges = np.linspace(0, len(weights), count + 1)
    if o.algorithm == tags.ICEBERG:
        totals = [min(o.quantity, shown * (i + 1)) for i in range(count)]
    else:
        done = np.interp(edges[1:], np.arange(len(weights) + 1), [0, *np.cumsum(weights)])
        totals = [round(x / done[-1] * o.quantity / 10) * 10 for x in done[:-1]] + [o.quantity]
    o.fills = []
    for a, b, before, total in zip(edges, edges[1:], [0, *totals], totals):
        at = opened + (start + a + (b - a) * (0.02 if o.algorithm == tags.TWAP else rng.uniform(0.1, 0.9))) * MINUTE
        if total > before:
            o.fills.append((max(at.replace(microsecond=0), o.sent + 2 * SECOND), total - before, 0.0))


REJECTED = "F5"                             # The broker refuses this order, so it has no fill


def single_orders(market: Market) -> list[Order]:
    """Seven orders whose messages show the life of an order (see fix_log), and two finished trades for the JSON file."""
    def at(day: date, minute: int, second: int) -> datetime:
        return market.clock.hours(day)[0] + minute * MINUTE + second * SECOND
    day, other = date(2026, 12, 15), date(2026, 12, 17)
    common = {"file": "FIX", "broker": "DemoBroker A", "scenario": "life of an order"}
    out = [Order("AAPL", "BUY", 200, at(day, 30, 0), id="F1", fills=[(at(day, 30, 2), 100, 0), (at(day, 30, 3), 100, 0)], **common),
           Order("AAPL", "SELL", 200, at(day, 75, 0), "LIMIT", id="F2", fills=[(at(day, 76, 0), 200, 0)], **common),
           Order("AAPL", "SELL_SHORT", 100, at(day, 130, 0), id="F3", fills=[(at(day, 130, 2), 100, 0)], **common),
           Order("AAPL", "BUY", 100, at(day, 200, 0), id="F4", fills=[(at(day, 202, 2), 100, 0)], **common),
           Order("AAPL", "BUY", 100_000, at(day, 210, 0), id=REJECTED, **common),
           Order("DIS", "BUY", 300, at(day, 240, 0), "LIMIT", id="F6", fills=[(at(day, 240, 1), 120, 0)], **common),
           Order("DIS", "SELL", 120, at(day, 241, 0), "STOP", id="F7", **common)]
    stop, bought, lows = out[-1], market.minutes("DIS", day)[240, 3], market.minutes("DIS", day)[250:360, 2]
    stop.level = cents(lows.min() + 0.3 * (bought - lows.min()))                    # Between the entry and the lowest price of the next two hours
    stop.touched = at(day, 250 + int((lows <= stop.level).argmax()), 0)
    common = {"file": "JSON", "strategy": "DISC", "broker": "DemoBroker A", "scenario": "finished trades"}
    for n, (symbol, side, exit_side, q, a, b) in enumerate((("MSFT", "BUY", "SELL", 25, 40, 95), ("XOM", "SELL_SHORT", "BUY", 60, 150, 210)), 1):
        out += [Order(symbol, s, q, at(other, g, 4), id=f"RT{n}-{leg}", fills=[(at(other, g, 5), q, 0)], **common)
                for leg, s, g in ((1, side, a), (2, exit_side, b))]
    return out


# ---- the prices of the fills
def fill(market: Market, o: Order) -> None:
    """Give every order a price from the real bid and ask of its second and from what its broker usually costs."""
    if o.id == REJECTED:
        return
    rng = random.Random(f"{o.symbol} {o.side} {o.sent} {o.strategy}")               # Each order has its own, so a change elsewhere does not move it
    average, variation = BROKERS.get(o.broker, BROKERS["DemoBroker A"])

    def price(at: datetime, share: float) -> float:
        bid, ask = market.quote(o.symbol, at)
        middle, half = (bid + ask) / 2, (ask - bid) / 2                             # Some quotes right after the open are absurdly wide
        paid = min(share * min(half, 4 * SPREAD[o.symbol] * middle / 10_000), 0.006 * middle)
        return round(middle + o.sign * paid, 4)

    if o.algorithm:                                                                 # Many small fills, some on the better side of the spread. Their
        for i, (at, q, _) in enumerate(o.fills):                                    # base is the one-minute price, which saves many requests
            paid = min(1.3, max(-0.9, rng.gauss(0.35, 0.45))) * SPREAD[o.symbol] / 10_000
            o.fills[i] = at, q, round(market.at(o.symbol, at) * (1 + o.sign * paid), 4)
        return
    if o.fills:                                                                     # The single orders of the FIX log and of the JSON file
        o.fills = [(at, q, price(at, average)) for at, q, _ in o.fills]
        if o.type == "LIMIT":
            o.limit = cents(o.fills[0][2], up=o.sign > 0)
        return
    regular = market.clock.position(o.touched or o.sent) is not None
    if o.level:                                                                     # A limit is filled when the price goes through it, a stop at it
        beyond = (0.01 if o.level >= 1 else 0.0001) if o.type == "LIMIT" else 0
        rising = (o.side != "BUY") == (o.type == "LIMIT")
        at = market.crossing(o.symbol, o.touched, o.level + (beyond if rising else -beyond), rising) + (o.type == "STOP") * SECOND
    elif o.touched:
        at = o.touched + rng.randint(0, 2) * SECOND
    else:
        at = o.sent + rng.randint(*((2, 6) if o.broker == "DemoBroker B" else (0, 2))) * SECOND
    if o.type == "LIMIT" and o.level:
        first = o.level
    elif o.touched and not o.level:                                                 # In the opening auction both sides pay about the same
        first = price(at, rng.uniform(-0.2, 0.2))
    else:
        size = max(0.85, (o.quantity * market.at(o.symbol, at) / 30_000) ** 0.08)   # Larger orders cost a little more
        first = price(at, max(-0.5, rng.gauss(average, variation)) * size if regular else rng.uniform(0.6, 1.0))
        if o.type == "LIMIT" or not regular:                                        # A limit beyond the market, only as a protection
            o.type, o.limit = "LIMIT", cents(first * (1 + o.sign * rng.uniform(0.0018, 0.0045)), up=o.sign > 0)
    tick, fills = 0 if o.touched else 0.01 if first >= 20 else 0.0001 * first, []   # Each further part of an order gets a slightly worse price
    for i, q in enumerate(split(rng, o.quantity)):
        fills.append((at, q, round(first + o.sign * tick * i, 4)))
        at += rng.choice((0, 1, 1, 2)) * SECOND
    o.fills = fills


def split(rng: random.Random, quantity: int) -> list[int]:
    """Three of four orders are filled at once, the others in two to four parts."""
    count = rng.choices((1, 2, 3, 4), (73, 20, 5, 2))[0]
    if quantity < 10 * count:
        return [quantity]
    size = 100 if quantity >= 1000 else 1
    edges = [0, *(round(quantity * x / 10 / size) * size for x in sorted(rng.sample(range(1, 10), count - 1))), quantity]
    return [b - a for a, b in zip(edges, edges[1:]) if b > a]


def invent(market: Market, seed: int) -> list[Order]:
    orders = Inventor(market, seed).everything()
    for n, o in enumerate(orders, 1):
        o.id = f"DO{n:04d}"
    orders += large_orders(market, random.Random(seed)) + single_orders(market)
    for n, o in enumerate(orders, 1):
        fill(market, o)
        if n % 50 == 0:
            print(n, "of", len(orders), "orders have prices", flush=True)
    market.save()
    turn = Counter()
    for o in orders:
        if o.symbol in OTHER_NOTATION and o.side == "SELL":                         # The app must see that both names are the same share
            turn[o.symbol] += 1
            o.symbol = OTHER_NOTATION[o.symbol] if turn[o.symbol] % 2 else o.symbol
    return orders


# ---- the list of orders
COLUMNS = ("id", "file", "scenario", "strategy", "broker", "symbol", "side", "quantity", "type", "limit", "trigger", "stop", "target", "sent",
           "algorithm", "settings", "fills")


def money(x: float | None) -> str:
    """At least two decimals, and four when they are needed."""
    if x is None:
        return ""
    text = f"{x:.4f}"
    return text[:-2] if text.endswith("00") else text


def write_plan(orders: Iterable[Order], folder: Path = OUT) -> None:
    """One line per order. Fills are written as seconds after the order, shares, and price."""
    (folder / "plan").mkdir(exist_ok=True)
    write_csv(folder / "plan" / "orders.csv", [dict(zip(COLUMNS, (
        o.id, o.file, o.scenario, o.strategy, o.broker, o.symbol, o.side, o.quantity, o.type, money(o.limit),
        money(o.level if o.type == "STOP" else None), money(o.stop), money(o.target),
        f"{o.sent:%Y-%m-%dT%H:%M:%SZ}", o.algorithm, "; ".join(f"{k}={v}" for k, v in o.settings.items()),
        " ".join(f"{(at - o.sent) // SECOND}:{q}@{money(p)}" for at, q, p in o.fills)))) for o in orders])


def read_plan(folder: Path = OUT) -> list[Order]:
    out = []
    with open(folder / "plan" / "orders.csv", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            sent, fills = datetime.fromisoformat(r["sent"]), []
            for text in r["fills"].split():
                seconds, rest = text.split(":")
                q, p = rest.split("@")
                fills.append((sent + int(seconds) * SECOND, int(q), float(p)))
            limit, trigger, stop, target = (float(r[k]) if r[k] else None for k in ("limit", "trigger", "stop", "target"))
            settings = dict(x.split("=", 1) for x in r["settings"].split("; ") if x)
            out.append(Order(r["symbol"], r["side"], int(r["quantity"]), sent, r["type"], limit, stop, target, None, trigger, fills, r["id"],
                             r["file"], r["strategy"], r["broker"], r["scenario"], r["algorithm"], settings))
    return out


# ---- the demo files
def write_files(orders: Sequence[Order], folder: Path = OUT) -> None:
    rows = [row for o in orders if o.file == "CSV" for row in csv_rows(o)]
    rows.sort(key=lambda r: (r["executed_at"], r["exec_id"]))
    write_csv(folder / "demo_executions.csv", rows)

    # One good trade in two rows, the first of them twice, and four rows with a mistake. Its own strategy keeps it apart from the main file
    closing = {"BUY": "SELL", "SELL_SHORT": "BUY"}[rows[0]["side"]]
    out = next(r for r in rows if (r["symbol"], r["side"]) == (rows[0]["symbol"], closing))
    bad = [*rows[:5], out | {k: rows[0][k] for k in ("quantity", "fees", "broker")}]
    bad = [r | {"strategy_id": "IMPORT-TEST", "exec_id": f"ERR-{n}", "order_id": f"EO{n}"} for n, r in enumerate(bad, 1)]
    bad[1]["price"], bad[2]["symbol"], bad[3]["executed_at"], bad[4]["quantity"] = "", "AAPL270115C00300000", rows[3]["executed_at"][:10], "-5"
    write_csv(folder / "demo_with_errors.csv", [*bad, bad[0]])

    trips = [o for o in orders if o.file == "JSON"]
    records = [{"symbol": a.symbol, "direction": "LONG" if a.sign > 0 else "SHORT", "quantity": a.quantity, "entry_price": money(a.fills[0][2]),
                "exit_price": money(b.fills[0][2]), "entry_at": a.fills[0][0].isoformat(), "exit_at": b.fills[0][0].isoformat(), "fees": "1.20",
                "strategy_id": a.strategy, "broker": a.broker, "execution_type": "MANUAL"} for a, b in zip(trips[::2], trips[1::2])]
    text = json.dumps({"profile": "ROUND_TRIP", "source_timezone": "UTC", "records": records}, indent=2)
    (folder / "demo_round_trips.json").write_text(text + "\n", encoding="utf-8", newline="\n")
    (folder / "demo_orders.fix").write_text(fix_log([o for o in orders if o.file == "FIX"]), encoding="ascii", newline="\n")


def write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys(), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def fees(quantity: int) -> Decimal:
    return (Decimal("0.35") + quantity * Decimal("0.0035")).quantize(Decimal("0.01"))


def csv_rows(o: Order) -> list[dict]:
    def local(at: datetime) -> str:
        return at.astimezone(NY).strftime("%Y-%m-%d %H:%M:%S")
    return [{"exec_id": f"{o.id.replace('DO', 'DX')}-{i}", "symbol": o.symbol, "side": o.side, "quantity": q, "price": money(p),
             "executed_at": local(at), "order_time": local(o.sent), "order_id": o.id, "order_type": o.type, "limit_price": money(o.limit),
             "fees": fees(q), "broker": o.broker, "strategy_id": o.strategy, "trader": "Demo Trader", "execution_type": STORY[o.strategy].kind,
             "planned_stop_price": money(o.stop), "planned_target_price": money(o.target)} for i, (at, q, p) in enumerate(o.fills, 1)]


def fix_log(orders: Sequence[Order]) -> str:
    """Two FIX 4.4 sessions. The first shows the life of single orders: a fill in two parts, a replay, a replace, a corrected fill, a cancelled fill,
    a rejection, the cancellation of the rest of an order, and a damaged line. The second has the large orders that an algorithm worked."""
    sides, seq, lines = {"BUY": 1, "SELL": 2, "SELL_SHORT": 5}, Counter(), []
    client, broker = "DEMOCLIENT", "DemoBroker A"

    def exact(x: float | None) -> Decimal | None:
        return None if x is None else Decimal(money(x))

    def add(sender: str, target: str, kind: str, at: datetime, *fields: tuple[int, object], late: float = 0, again: int = 0) -> None:
        """`late`: seconds between the event and the message. `again`: the number of an earlier message that is sent once more."""
        seq[sender, target] += not again
        repeat = [(43, "Y"), (122, at)] if again else []
        header = (35, kind), (49, sender), (56, target), (34, again or seq[sender, target]), *repeat, (52, at + late * SECOND)
        lines.append(fix_message(*header, *fields, (60, at)).replace(SOH, "|"))

    def about(o: Order) -> tuple[tuple[int, object], ...]:
        return (55, o.symbol), (54, sides[o.side]), (38, o.quantity)

    def filled(o: Order, exec_id: str, q: int, p: float, done: int, kind: str = "F", *more: tuple[int, object]) -> tuple[tuple[int, object], ...]:
        return ((37, "B" + o.id), (11, o.id), (17, exec_id), (150, kind), (39, 2 if done >= o.quantity else 1), *about(o), (32, q), (31, exact(p)),
                (14, done), (151, o.quantity - done), (12, fees(q)), (13, 3), *more)

    def new(o: Order, *price: tuple[int, object]) -> None:
        add(client, broker, "D", o.sent, (11, o.id), *about(o), (40, {"MARKET": 1, "LIMIT": 2, "STOP": 3}[o.type]), *price)
        add(broker, client, "8", o.sent, (37, "B" + o.id), (11, o.id), (17, "A" + o.id), (150, 0), (39, 0), *about(o), (151, o.quantity), (14, 0),
            (6, 0), late=0.5)

    f1, f2, f3, f4, f5, f6, f7 = (o for o in orders if not o.algorithm)
    new(f1)
    (a, qa, pa), (b, qb, pb) = f1.fills
    add(broker, client, "8", a, *filled(f1, "X1", qa, pa, qa))
    number = seq[broker, client]
    add(broker, client, "8", b, *filled(f1, "X2", qb, pb, qa + qb))
    add(broker, client, "8", a, *filled(f1, "X1", qa, pa, qa), late=60, again=number)              # The broker sends X1 again after a reconnect

    ((a, q, p),), limit = f2.fills, exact(f2.limit)                                 # Too expensive at first, so the limit is lowered
    changed = (11, "F2R"), (41, "F2"), *about(f2), (40, 2), (44, limit)
    new(f2, (44, limit + Decimal("0.50")))
    add(client, broker, "G", f2.sent + 20 * SECOND, *changed)
    add(broker, client, "8", f2.sent + 21 * SECOND, (37, "BF2"), *changed, (17, "R2"), (150, 5), (39, 0), (151, f2.quantity), (14, 0))
    add(broker, client, "8", a, *((k, "F2R" if k == 11 else v) for k, v in filled(f2, "X3", q, p, q)))

    (a, q, p), = f3.fills                                                           # The first report has a wrong price
    new(f3)
    add(broker, client, "8", a, *filled(f3, "X4", q, p - 0.03, q))
    add(broker, client, "8", a + MINUTE, *filled(f3, "X5", q, p, q, "G", (19, "X4")))

    (a, q, p), = f4.fills                                                           # A fill that the broker takes back, and the one that counts
    new(f4)
    add(broker, client, "8", a - 2 * MINUTE, *filled(f4, "X6", q, p, q))
    add(broker, client, "8", a - MINUTE, (37, "BF4"), (11, "F4"), (17, "X7"), (150, "H"), (39, 0), *about(f4), (19, "X6"), (14, 0), (151, q))
    add(broker, client, "8", a, *filled(f4, "X8", q, p, q))

    add(client, broker, "D", f5.sent, (11, "F5"), *about(f5), (40, 1))
    add(broker, client, "8", f5.sent + SECOND, (37, "BF5"), (11, "F5"), (17, "J5"), (150, 8), (39, 8), *about(f5), (58, "Over demo limit"), (151, 0),
        (14, 0))

    (a, q, p), = f6.fills                                                           # Only a part is filled, and the rest is cancelled
    new(f6, (44, exact(f6.limit)))
    add(broker, client, "8", a, *filled(f6, "X9", q, p, q))
    add(client, broker, "F", a + 90 * SECOND, (11, "F6C"), (41, "F6"), *about(f6))
    add(broker, client, "8", a + 91 * SECOND, (37, "BF6"), (11, "F6C"), (41, "F6"), (17, "C6"), (150, 4), (39, 4), *about(f6), (151, 0), (14, q))
    new(f7, (99, exact(f7.level)))                                                  # A stop order that waits for its price
    done = 0
    for i, (a, q, p) in enumerate(f7.fills, 10):
        done += q
        add(broker, client, "8", a, *filled(f7, f"X{i}", q, p, done))
    lines.append(lines[1].replace("AAPL", "AAPX"))                                  # Damaged on purpose: the checksum no longer matches

    for o in (o for o in orders if o.algorithm):
        own = (tags.STRATEGY, o.strategy), (tags.PLANNED_STOP, exact(o.stop)), (tags.PLANNED_TARGET, exact(o.target))
        add(tags.APP_ID, o.broker, "D", o.sent, (11, o.id), (55, o.symbol), (460, 5), (54, sides[o.side]), (38, o.quantity), (40, 1), (15, "USD"),
            *handling(o), *own)
        add(o.broker, tags.APP_ID, "8", o.sent, (37, "B" + o.id), (11, o.id), (17, f"{o.id}-A"), (150, 0), (39, 0), *about(o), (847, o.algorithm),
            (151, o.quantity), (14, 0), (6, 0), late=0.2)
        done, total = 0, Decimal(0)
        for i, (at, q, p) in enumerate(o.fills, 1):
            done, total = done + q, total + q * exact(p)
            add(o.broker, tags.APP_ID, "8", at, *filled(o, f"{o.id}-{i}", q, p, done, "F", (847, o.algorithm), (6, round(total / done, 6))))
    return "\n".join(lines) + "\n"


def handling(o: Order) -> list[tuple[int, object]]:
    """The algorithm with its settings, in the tags that the trade ticket of the app uses as well."""
    fields, together = [(21, 1), (847, o.algorithm)], []
    for s in ALGORITHMS[o.algorithm].settings:
        if (value := o.settings.get(s.name)) is None:
            continue
        if s.tag == PARAMETERS:
            together.append(f"{s.name}={value}")
        else:
            share = 100 if s.tag == PARTICIPATION_RATE else 1
            fields.append((s.tag, datetime.fromisoformat(value) if s.kind is Kind.TIME else Decimal(value) / share))
    return [*fields, (PARAMETERS, "; ".join(together))]


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--invent", action="store_true", help="invent the orders again")
    ask.add_argument("--seed", type=int, default=SEED)
    ask.add_argument("--prices", type=Path, default=PRICES, help="folder for the downloaded prices")
    x = ask.parse_args()
    if x.invent:
        write_plan(invent(Market(x.prices), x.seed))
    orders = read_plan()
    write_files(orders)
    print(len(orders), "orders,", sum(len(o.fills) for o in orders), "fills written")


if __name__ == "__main__":
    main()
