"""Collect prices and quotes of the US market from the free Alpaca account, for scripts/train_day_pattern.py.

Usage: python scripts/collect_prices.py [listed] [daily] [choose] [minutes] [quotes] [market] [new]        (no name: everything, in this order)

listed   every instrument listed now on a US exchange (symbol directory of Nasdaq Trader, compared with Alpaca's list)
daily    daily prices of all of them
choose   about 200 stocks and funds of every turnover and price, for the pattern of the day
minutes  one-minute prices of these on every trading day
quotes   bid and ask of most of these at the moments of invented orders and their fills
market   one-minute prices of every listed instrument on ten days
new      one-minute prices of every new stock and fund on its first five trading days, and bid and ask of those listed from November on

The files are in data/external/training_material/prices, which Git ignores: the prices are for this computer only and may not be passed on. Files that are
complete are not loaded again, so an interrupted run can simply be started once more. Needs ALPACA_API_KEY and ALPACA_SECRET_KEY in .env.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import re
import sys
import time
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

from trade_performer.domain.services.sessions import SessionClock
from trade_performer.domain.symbols import canonical_symbol
from trade_performer.infrastructure.config.settings import ROOT, get_settings

FOLDER = ROOT / "data" / "external" / "training_material" / "prices"
DIRECTORY = "https://www.nasdaqtrader.com/dynamic/symdir/"
STOCKS, INSTRUMENTS = "https://data.alpaca.markets/v2/stocks/", "https://paper-api.alpaca.markets/v2/assets"
AGENT = {"User-Agent": "training-material/1.0"}
PER_MINUTE, AT_ONCE = 110, 5            # The account allows 200 requests a minute; other programs use it as well
PERIOD, DAILY_START = (date(2026, 8, 3), date(2026, 12, 28)), date(2026, 6, 15)     # The properties of a stock need the 20 trading days before
MARKET_DAYS, QUOTE_DAYS, NEW_DAYS = 10, 22, 5
NEW_QUOTES_FROM = date(2026, 11, 1)     # The training learns on the months before, so these stocks are really new to it
EXCHANGES = {"Q": "NASDAQ", "N": "NYSE", "A": "NYSE American", "P": "NYSE Arca", "Z": "Cboe BZX", "V": "IEX", "F": "TXSE"}
ALPACA_EXCHANGES = {"NASDAQ": "NASDAQ", "NYSE": "NYSE", "AMEX": "NYSE American", "ARCA": "NYSE Arca", "BATS": "Cboe BZX", "TXSE": "TXSE"}
BAR_FIELDS = {"t": "minute", "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume", "n": "trades"}        # Alpaca's names and ours
KINDS = (("warrant", r"\bwarrants?\b"), ("right", r"\brights?\b"), ("preferred", r"\bpreferred\b|\bpreference\b|\bpfd\b"),
         ("note", r"\bnotes\b|\bdebentures?\b|\bmortgage bonds?\b"))
TURNOVER, PRICES = (0, 3e5, 1e6, 4e6, 2e7, 1e8, 5e8, 2e9, np.inf), (0, 5, 20, 100, np.inf)      # USD per day, USD per share: 8 x 4 groups
MIN_TRADES = 150                        # A day. Below this there are too few minutes with trades to see a pattern
WELL_KNOWN = ("AAPL", "MSFT", "NVDA", "TSLA", "AMZN", "META", "GOOGL", "AMD", "F", "BAC", "SPY", "QQQ", "IWM")
FILLS = ((1, 20), (20, 120), (120, 900))        # Seconds between an invented order and its three fills
WINDOWS = (0.5, 10, 600)                # Seconds to look back for the last quote


class Alpaca:
    """Requests to the user's own account: a few at the same time, never more than `per_minute` in a minute."""

    def __init__(self, per_minute: int = PER_MINUTE):
        s = get_settings()
        if not (s.alpaca_api_key and s.alpaca_secret_key):
            raise SystemExit("ALPACA_API_KEY and ALPACA_SECRET_KEY are missing in .env.")
        self.http = httpx.AsyncClient(timeout=90, headers={
            **AGENT, "APCA-API-KEY-ID": s.alpaca_api_key.get_secret_value(), "APCA-API-SECRET-KEY": s.alpaca_secret_key.get_secret_value()})
        self.pause, self.next, self.gate, self.requests = 60 / per_minute, 0.0, asyncio.Semaphore(AT_ONCE), 0

    async def get(self, url: str, params: dict):
        problem = ""
        for attempt in range(9):
            async with self.gate:
                now = time.monotonic()
                at = max(self.next, now)
                self.next, self.requests = at + self.pause, self.requests + 1
                await asyncio.sleep(at - now)
                try:
                    answer = await self.http.get(url, params=params)
                except httpx.TransportError as e:
                    problem = type(e).__name__
                else:
                    if answer.status_code == 200:
                        return answer.json()
                    problem = f"HTTP {answer.status_code}"
                    if answer.status_code != 429 and answer.status_code < 500:
                        raise RuntimeError(f"{problem} from {url}: {answer.text[:200]}")
            await asyncio.sleep(min(60, 2 ** attempt))
        raise RuntimeError(f"No answer from {url} after several tries ({problem})")

    async def rows(self, what: str, symbols: Iterable[str], start: str, end: str, take: Callable[[str, list[dict]], None], **more) -> None:
        """Hand the rows of every page to `take`, symbol by symbol, in the order of time. `what` is bars or quotes."""
        params = {"symbols": ",".join(map(alpaca_symbol, symbols)), "start": start, "end": end, "feed": "sip", "limit": 10000, **more}
        while True:
            answer = await self.get(STOCKS + what, params)
            for symbol, rows in (answer.get(what) or {}).items():
                take(app_symbol(symbol), rows)
            if not (token := answer.get("next_page_token")):
                return
            params["page_token"] = token


# ---- notation
def alpaca_symbol(symbol: str) -> str:
    return re.sub(r"\.WS\.([A-Z])$", r".WS\1", symbol)       # Second series of warrants: NE.WS.A is NE.WSA there


def app_symbol(symbol: str) -> str:
    return canonical_symbol(re.sub(r"\.WS([A-Z])$", r".WS.\1", symbol))


def directory_symbol(cqs: str) -> str:
    """The notation of the consolidated tape in ours: ABRpD -> ABR.PRD (preferred), AIIAr -> AIIA.RT (right), XYZw -> XYZ.WI (when issued)."""
    return canonical_symbol(re.sub(r"^([A-Z]+)([prw])", lambda m: m[1] + {"p": ".PR", "r": ".RT", "w": ".WI"}[m[2]], cqs.strip()))


def kind_of(symbol: str, name: str, etf: bool) -> str:
    """stock, ETF, warrant, unit, right, preferred, or note: only what the symbol and the name of the security say."""
    base, _, end = symbol.partition(".")
    text = name.split(" - ", 1)[-1].strip().lower()         # NASDAQ writes "Company - Type of security"
    if etf:
        return "ETF"
    if end.startswith(("WS", "RT", "PR")) or end == "U":
        return {"W": "warrant", "R": "right", "P": "preferred", "U": "unit"}[end[0]]
    if re.search(r"\bunits?\b", text) and (re.search(r"^units?$|consist|each representing one|warrant", text) or (len(base) == 5 and base[-1] == "U")):
        return "unit"
    if re.search(r"\bcommon (stock|shares?)\b|\bordinary shares?\b", text) and not re.search(r"^(redeemable )?(warrants?|rights?)\b|\bwarrants?( |$)", text):
        return "stock" if not re.search(r"\bpreferred stock\b|\bpreferred shares?\b", text) else "preferred"
    return next((kind for kind, pattern in KINDS if re.search(pattern, text)), "stock")


# ---- small helpers
def write(path: Path, save: Callable[[Path], object]) -> None:
    """A file appears under its real name only when it is complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    save(part)
    part.replace(path)


def say(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def chunks(items: list, size: int) -> list[list]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def spread_out(days: list[date], count: int, rng: np.random.Generator | None = None) -> list[date]:
    """`count` days spread evenly over a period: the middle of each part, or a random day of it."""
    return [days[int(rng.choice(part)) if rng else int(part[len(part) // 2])] for part in np.array_split(np.arange(len(days)), count)]


# ---- which instruments are listed
def read_directory(text: str) -> pd.DataFrame:
    table = pd.read_csv(io.StringIO(text), sep="|", dtype=str, keep_default_na=False)
    return table[~table.iloc[:, 0].str.startswith("File Creation Time") & (table["Test Issue"] == "N")]


def listed_instruments(nasdaq: str, other: str, alpaca: list[dict]) -> pd.DataFrame:
    """The official directory plus what Alpaca trades on an exchange and the directory does not have (yet). Without test issues and OTC."""
    a, b = read_directory(nasdaq), read_directory(other)
    a = pd.DataFrame({"symbol": a["Symbol"].map(canonical_symbol), "exchange": "NASDAQ", "name": a["Security Name"], "etf": a["ETF"] == "Y"})
    b = pd.DataFrame({"symbol": b["CQS Symbol"].map(directory_symbol), "exchange": b["Exchange"].map(EXCHANGES), "name": b["Security Name"], "etf": b["ETF"] == "Y"})
    table = pd.concat([a, b[b.exchange.notna()]], ignore_index=True)
    known = set(table.symbol)
    more = [{"symbol": app_symbol(x["symbol"]), "exchange": ALPACA_EXCHANGES[x["exchange"]], "name": x["name"], "etf": bool(re.search(r"\bETF\b", x["name"]))}
            for x in alpaca if x["status"] == "active" and x["tradable"] and x["exchange"] in ALPACA_EXCHANGES and app_symbol(x["symbol"]) not in known]
    table = pd.concat([table, pd.DataFrame(more, columns=table.columns)], ignore_index=True).drop_duplicates("symbol").sort_values("symbol", ignore_index=True)
    table["name"] = table.name.str.replace(r"\s+", " ", regex=True).str.strip()
    table["kind"] = [kind_of(*x) for x in zip(table.symbol, table.name, table.etf)]
    return table[["symbol", "exchange", "name", "kind"]]


async def collect_listed(api: Alpaca) -> None:
    pages = [httpx.get(DIRECTORY + f, headers=AGENT, timeout=60, follow_redirects=True).raise_for_status().text for f in ("nasdaqlisted.txt", "otherlisted.txt")]
    alpaca = await api.get(INSTRUMENTS, {"asset_class": "us_equity"})
    table = listed_instruments(*pages, alpaca)
    active = {app_symbol(x["symbol"]) for x in alpaca if x["status"] == "active" and x["exchange"] in ALPACA_EXCHANGES}
    write(FOLDER / "listed.csv", lambda p: table.to_csv(p, index=False, encoding="utf-8", lineterminator="\n"))
    say(f"listed: {len(table)} instruments, {table.kind.value_counts().to_dict()}; Alpaca has no active entry for {len(set(table.symbol) - active)} of them")


def listed() -> pd.DataFrame:
    return pd.read_csv(FOLDER / "listed.csv", keep_default_na=False)


# ---- daily and one-minute prices
async def load_bars(api: Alpaca, symbols: list[str], size: int, start: str, end: str, timeframe: str, fields: str) -> pd.DataFrame:
    """One row per bar: symbol, then the fields in Alpaca's short names (t time, o, h, l, c prices, v volume, n trades, vw average price)."""
    names, rows = fields.split(), []

    def take(symbol: str, found: list[dict]) -> None:
        rows.extend((symbol, *(x[f] for f in names)) for x in found)
    await asyncio.gather(*(api.rows("bars", part, start, end, take, timeframe=timeframe, adjustment="raw") for part in chunks(symbols, size)))
    return pd.DataFrame(rows, columns=["symbol", *names])


async def collect_daily(api: Alpaca) -> None:
    """Days without a trade are left out: Alpaca repeats the last price there."""
    symbols = listed().symbol.tolist()
    table = await load_bars(api, symbols, 500, DAILY_START.isoformat(), PERIOD[1].isoformat(), "1Day", "t o h l c v n vw")
    table.columns = ["symbol", "day", "open", "high", "low", "close", "volume", "trades", "vwap"]
    table["day"] = pd.to_datetime(table.day, utc=True).dt.tz_convert("America/New_York").dt.tz_localize(None).dt.normalize()
    empty = (table.trades == 0) | (table.volume == 0)
    table = table[~empty].astype({"volume": "int64", "trades": "int32"}).sort_values(["symbol", "day"], ignore_index=True)
    write(FOLDER / "daily_bars.parquet", lambda p: table.to_parquet(p, index=False, compression="zstd"))
    say(f"daily: {len(table)} rows of {table.symbol.nunique()} symbols, {table.day.min():%Y-%m-%d} to {table.day.max():%Y-%m-%d}; {int(empty.sum())} days without a trade "
        f"left out; {len(set(symbols) - set(table.symbol))} symbols without any trade")


async def collect_days(api: Alpaca, folder: str, days: Iterable[tuple[date, list[str]]], size: int, fields: str = "t o c n") -> None:
    """The symbols of each day in regular hours, one file per day, only minutes with trades. `minute` is counted from the open."""
    clock = SessionClock()
    for day, symbols in days:
        path = FOLDER / folder / f"{day}.parquet"
        if path.exists():
            continue
        opened, closed = clock.hours(day)
        table = await load_bars(api, symbols, size, stamp(opened), stamp(closed - timedelta(seconds=1)), "1Min", fields)
        table.columns = ["symbol", *(BAR_FIELDS[f] for f in fields.split())]
        table["minute"] = table.minute.str[11:13].astype("int16") * 60 + table.minute.str[14:16].astype("int16") - opened.hour * 60 - opened.minute
        table = table[table.trades > 0].astype({"minute": "int16", "trades": "int32", **{c: "float32" for c in ("open", "high", "low", "close") if c in table}})
        table = table.sort_values(["symbol", "minute"], ignore_index=True).astype({"symbol": "category"})
        write(path, lambda p, table=table: table.to_parquet(p, index=False, compression="zstd"))
        say(f"{folder} {day}: {len(table)} rows of {table.symbol.nunique()} symbols, {api.requests} requests so far")


async def collect_minutes(api: Alpaca) -> None:
    symbols = chosen().symbol.tolist()
    await collect_days(api, "minutes", ((d, symbols) for d in SessionClock().sessions_between(*PERIOD)), 30)


async def collect_market(api: Alpaca) -> None:
    clock, symbols = SessionClock(), listed().symbol.tolist()
    full = [d for d in clock.sessions_between(*PERIOD) if (h := clock.hours(d))[1] - h[0] == timedelta(minutes=390)]
    await collect_days(api, "market_minutes", ((d, symbols) for d in spread_out(full, MARKET_DAYS)), 500)


def new_listings(daily: pd.DataFrame, kinds: dict[str, str], sessions: list[date]) -> list[tuple[date, list[str]]]:
    """(day, the stocks and funds that had their first trade on this day or on one of the four trading days before). Other kinds are left out, because old
    warrants and preferred stocks can go without a trade for weeks and would look new. The first session says nothing about what is new."""
    first = daily.groupby("symbol").day.min().dt.date
    first = first[[kinds.get(s) in ("stock", "ETF") and sessions[0] < d for s, d in first.items()]]
    days = [(d, sorted(first.index[(first <= d) & (first >= sessions[max(k - NEW_DAYS + 1, 0)])])) for k, d in enumerate(sessions)]
    return [(d, symbols) for d, symbols in days if symbols]


async def collect_new(api: Alpaca) -> None:
    clock, names = SessionClock(), listed()
    daily = pd.read_parquet(FOLDER / "daily_bars.parquet", columns=["symbol", "day"])
    found = new_listings(daily, dict(zip(names.symbol, names.kind)), clock.sessions_between(*PERIOD))
    await collect_days(api, "new_minutes", found, 500, "t o h l c v n")
    first = daily.groupby("symbol").day.min().dt.date
    for number, (day, symbols) in enumerate(found):
        if symbols := [s for s in symbols if first[s] >= NEW_QUOTES_FROM]:
            await collect_moments(api, "new_quotes", day, symbols, lambda seconds, n=number: new_moments(seconds, np.random.default_rng([13, n])), clock)


# ---- the stocks for the pattern of the day
def choose_stocks(daily: pd.DataFrame, kinds: dict[str, str], sessions: int, seed: int = 7) -> pd.DataFrame:
    """Up to five stocks and three funds from every group of daily turnover and price, plus the best known names."""
    s = (daily.assign(dollars=daily.close * daily.volume).groupby("symbol")
         .agg(days=("day", "size"), price=("close", "median"), dollars=("dollars", "median"), trades=("trades", "median")).reset_index())
    s = s[((s.days >= sessions - 2) & (s.trades >= MIN_TRADES)) | s.symbol.isin(WELL_KNOWN)].copy()
    s["fund"] = s.symbol.map(kinds).eq("ETF")
    s["turnover"], s["level"] = (pd.cut(s[c], edges, labels=False) for c, edges in (("dollars", TURNOVER), ("price", PRICES)))
    s = s.sample(frac=1, random_state=seed)
    s["other"] = ~s.symbol.isin(WELL_KNOWN)
    s = s.sort_values("other", kind="stable")
    s["place"] = s.groupby(["turnover", "level", "fund"]).cumcount()
    s = s[(s.place < np.where(s.fund, 3, 5)) | ~s.other]
    s["quotes"] = (s.place < np.where(s.fund, 2, 4)) | ~s.other
    return s.assign(kind=s.symbol.map(kinds)).sort_values("symbol")[["symbol", "kind", "price", "dollars", "trades", "turnover", "level", "quotes"]].reset_index(drop=True)


async def collect_choice(api: Alpaca) -> None:
    daily = pd.read_parquet(FOLDER / "daily_bars.parquet")
    daily = daily[(daily.day >= pd.Timestamp(PERIOD[0])) & (daily.day <= pd.Timestamp(PERIOD[1]))]
    names = listed()
    table = choose_stocks(daily, dict(zip(names.symbol, names.kind)), len(SessionClock().sessions_between(*PERIOD)))
    write(FOLDER / "chosen.csv", lambda p: table.to_csv(p, index=False, lineterminator="\n"))
    say(f"choose: {len(table)} symbols, {table.kind.value_counts().to_dict()}, {int(table.quotes.sum())} of them with quotes")


def chosen() -> pd.DataFrame:
    return pd.read_csv(FOLDER / "chosen.csv", keep_default_na=False)


# ---- bid and ask at the moments of invented orders
def order_moments(seconds: int, rng: np.random.Generator) -> list[tuple[int, int, float, float]]:
    """(order, fill, second of the order, second of the fill) after the open. More orders just after the open and before the close, because
    most is happening there; three fills each, a few seconds up to a quarter of an hour later."""
    return with_fills(((0, 60, 1), (60, 300, 3), (300, 1800, 3), (1800, seconds - 1800, 4), (seconds - 1800, seconds - 20, 3)), seconds, rng)


def new_moments(seconds: int, rng: np.random.Generator) -> list[tuple[int, int, float, float]]:
    """The same for new stocks: a few orders, spread over the whole day, because the first trade of a new stock is often around noon."""
    edges = np.linspace(600, seconds - 20, 7)
    return with_fills([(a, b, 1) for a, b in zip(edges, edges[1:])], seconds, rng)


def with_fills(parts: Iterable[tuple[float, float, int]], seconds: int, rng: np.random.Generator) -> list[tuple[int, int, float, float]]:
    """parts: (from, to, number of orders), in seconds after the open."""
    moments, number = [], 0
    for start, end, count in parts:
        for at in np.sort(rng.uniform(start, end, count)):
            waits = [np.exp(rng.uniform(np.log(low), np.log(high))) for low, high in FILLS]
            moments += [(number, k, float(at), float(at + wait)) for k, wait in enumerate(waits) if at + wait < seconds - 1]
            number += 1
    return moments


async def last_quotes(api: Alpaca, symbols: list[str], moment: datetime) -> dict[str, dict]:
    """The quote that counts at a moment is the last one before it. Busy stocks have one in the last half second; for the others the window grows."""
    found: dict[str, dict] = {}
    for seconds in WINDOWS:
        if missing := [s for s in symbols if s not in found]:
            await api.rows("quotes", missing, stamp(moment - timedelta(seconds=seconds)), stamp(moment), lambda s, rows: found.update({s: rows[-1]}))
    return found


async def collect_moments(api: Alpaca, folder: str, day: date, symbols: list[str], moments_of: Callable[[int], list[tuple[int, int, float, float]]], clock: SessionClock) -> None:
    """Bid and ask of these symbols at the fills of the invented orders of one day, one file per day."""
    path = FOLDER / folder / f"{day}.parquet"
    if path.exists():
        return
    opened, closed = clock.hours(day)
    moments = moments_of(int((closed - opened).total_seconds()))

    async def load(m: tuple[int, int, float, float]) -> list[tuple]:
        at = opened + timedelta(seconds=m[3])
        return [(s, *m, q["bp"], q["ap"], q["bs"], q["as"], (at - datetime.fromisoformat(q["t"][:26].rstrip("Z") + "+00:00")).total_seconds(), "".join(q["c"]))
                for s, q in (await last_quotes(api, symbols, at)).items()]
    rows = [r for part in await asyncio.gather(*map(load, moments)) for r in part]
    quotes = pd.DataFrame(rows, columns="symbol order fill order_second second bid ask bid_size ask_size age condition".split())
    write(path, lambda p: quotes.to_parquet(p, index=False, compression="zstd"))
    say(f"{folder} {day}: {len(quotes)} quotes at {len(moments)} moments ({len(quotes) / len(moments) / len(symbols):.1%} of what was asked), {api.requests} requests so far")


async def collect_quotes(api: Alpaca) -> None:
    clock, table = SessionClock(), chosen()
    symbols = table.symbol[table.quotes].tolist()
    days = enumerate(spread_out(clock.sessions_between(*PERIOD), QUOTE_DAYS, np.random.default_rng(11)))
    for number, day in sorted(days, key=lambda x: (x[0] % 5, x[0])):            # Every fifth day first, so that a part of the collection already has all months
        await collect_moments(api, "quotes", day, symbols, lambda seconds, n=number: order_moments(seconds, np.random.default_rng([11, n])), clock)


PARTS: dict[str, Callable[[Alpaca], Awaitable[None]]] = {
    "listed": collect_listed, "daily": collect_daily, "choose": collect_choice, "minutes": collect_minutes, "quotes": collect_quotes, "market": collect_market, "new": collect_new}


async def run(names: Iterable[str], per_minute: int) -> None:
    api = Alpaca(per_minute)
    async with api.http:
        for name in names:
            await PARTS[name](api)
    say(f"done, {api.requests} requests")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("parts", nargs="*", metavar="PART", help=f"{', '.join(PARTS)} (default: all)")
    parser.add_argument("--per-minute", type=int, default=PER_MINUTE, help="most requests in one minute")
    args = parser.parse_args(argv)
    if unknown := [p for p in args.parts if p not in PARTS]:
        parser.error(f"unknown: {', '.join(unknown)}")
    asyncio.run(run(args.parts or PARTS, args.per_minute))
    return 0


if __name__ == "__main__":
    sys.exit(main())
