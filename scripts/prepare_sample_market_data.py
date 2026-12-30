"""Make the file with the offline prices, data/samples/market/prices.zip, from two public Kaggle sets, for the stocks and days of the demo trades.

Usage: python scripts/prepare_sample_market_data.py [--files FOLDER]

Run it again when the demo trades have changed or when the prices are out of date, and then restart the app. It downloads 300 MB. The file that is there
stays until the new one is complete, and also when Kaggle no longer has all days of the demo trades. The downloads are in .local/kaggle_prices until then,
so an interrupted run can go on when it is started again within a day. FOLDER keeps the downloads, and what is already in it is not loaded again. Git
ignores the prices.

Only real prices, and nothing is filled in. For every stock and day the finest prices that cover the whole day are taken: one-minute bars, otherwise
bars of two or five minutes. Each bar is stored under its LAST minute, so the app learns the closing price of a longer bar when the market did, and
never earlier. Volumes that are obviously wrong become 0. The sources, their licence, and known gaps are described in data/samples/SOURCES.md.
"""
from __future__ import annotations

import argparse
import io
import json
import shutil
import time
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
from make_demo_data import OUT, read_plan

from trade_performer.domain.services.sessions import SessionClock
from trade_performer.domain.symbols import canonical_symbol
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.market_data.sources import PACK

FILES, NEW_YORK = ROOT / ".local" / "kaggle_prices", ZoneInfo("America/New_York")
BASE = "https://www.kaggle.com/api/v1/datasets/download/benjaminpo"
ABOUT = {"volume": True, "daily_adjustment": "splits",
         "coverage": "Public sample (CC0), unofficial prices, regular hours only. On some days there is one price every two or five minutes"}
DAYS_BEFORE = 125                                   # Daily prices before the first demo trade. The market trend needs 60 to 120 trading days, the expected cost 20
EVENT_DAYS = {"MSFT": ("2019-10-01", "2020-06-30")}  # For the comparison with the COVID-19 market crash
INCOMPLETE = {"SPCX": ["2026-06-16"]}               # The set has a bar for this day that ended before the market closed
STEPS, ENOUGH = (1, 2, 5), 0.9                      # Minutes per bar. A set needs at least this share of the minutes that the best one has
PRICES = ["open", "high", "low", "close"]


def read(folder: Path, interval: str, symbol: str) -> pd.DataFrame:
    """One file of the sets, from the folder or from Kaggle. Its times are the starts of the bars, in UTC."""
    file = folder / interval / f"{symbol}.csv"
    if not file.exists():
        name = "finance-dataset" if interval == "1d" else "finance-dataset-intraday"
        body = _download(f"{BASE}/{name}/" + quote(f"stocks_us/{interval}/{symbol.replace('.', '-')}.csv", safe=""))
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(body)
    table = pd.read_csv(file, usecols=["Datetime", "Open", "High", "Low", "Close", "Volume"], index_col="Datetime").rename(columns=str.lower)
    table.index = pd.to_datetime(table.index, utc=True)
    table = table[~table.index.duplicated()].sort_index().dropna()
    table[PRICES] = table[PRICES].round(4).where(table[PRICES] < 1000, table[PRICES].round(3))      # Without the noise of short binary fractions
    return table.astype({"volume": "int64"})[[*PRICES, "volume"]]


def _download(url: str) -> bytes:
    for wait in (3, 10, None):
        try:
            r = httpx.get(url, headers={"User-Agent": "training-material/1.0"}, timeout=120, follow_redirects=True).raise_for_status()
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if wait is None or getattr(getattr(exc, "response", None), "status_code", 0) == 404:
                raise SystemExit(f"Kaggle does not give {url}: {exc}") from None
            time.sleep(wait)
            continue
        if r.content[:2] != b"PK":                                                  # Some answers are zip files
            return r.content
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            return z.read(z.namelist()[0])
    raise AssertionError("unreachable")


def finest(tables: dict[int, pd.DataFrame], opened: datetime, closed: datetime) -> tuple[int, pd.DataFrame]:
    """Minutes per bar, and the bars of one day under their last minute."""
    of_day = {step: table.loc[opened:closed - timedelta(seconds=1)] for step, table in tables.items()}
    most = max(len(bars) * step for step, bars in of_day.items())
    step = next(step for step, bars in of_day.items() if len(bars) * step >= ENOUGH * most)
    return step, of_day[step].set_axis(of_day[step].index + pd.Timedelta(minutes=step - 1))


def without_totals(bars: pd.DataFrame) -> pd.DataFrame:
    """In some minutes the publisher has the volume of the whole day so far, not the one of the minute. Such a volume is more than half of all before
    it, and more than ten times as high as the lower ones around it. It becomes 0, which the publisher also writes for a volume that is not known."""
    lower = bars["volume"].where(bars["volume"] > 0).rolling(13, center=True, min_periods=1).quantile(0.35)     # Several totals can be close together
    so_far, volumes = 0, []
    for volume, around in zip(bars["volume"], lower):
        volumes.append(0 if so_far and volume > so_far / 2 and volume > 10 * around else volume)
        so_far += volumes[-1]
    return bars.assign(volume=volumes)


def demo_days() -> dict[str, set[date]]:
    """The days on which the demo files have an order or a fill, for each stock."""
    days = defaultdict(set)
    for o in read_plan():
        days[canonical_symbol(o.symbol)] |= {at.astimezone(NEW_YORK).date() for at in (o.sent, *(f[0] for f in o.fills))}
    return days


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--files", type=Path, default=FILES, help="folder that keeps the downloaded files")
    folder, pack, clock, used = ask.parse_args().files, OUT / "market" / PACK, SessionClock(), Counter()
    demo, unfinished, missing = demo_days(), pack.with_suffix(".new"), []
    first, last = clock.session_offset(min(map(min, demo.values())), -DAYS_BEFORE), max(map(max, demo.values()))
    pack.parent.mkdir(parents=True, exist_ok=True)
    if folder == FILES and folder.exists() and time.time() - folder.stat().st_mtime > 86_400:      # From a run that stopped on another day
        shutil.rmtree(folder)
    with zipfile.ZipFile(unfinished, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for symbol, days in sorted(demo.items()):
            daily = read(folder, "1d", symbol)
            daily.index = daily.index.strftime("%Y-%m-%d").rename("day")
            ranges = [EVENT_DAYS[symbol]] if symbol in EVENT_DAYS else []
            daily = pd.concat([daily.loc[a:b] for a, b in [*ranges, (str(first), str(last))]]).drop(INCOMPLETE.get(symbol, []), errors="ignore")
            z.writestr(f"{symbol}_1d.csv", daily.to_csv(float_format="%.10g", lineterminator="\n"))

            tables, parts = {step: read(folder, f"{step}m", symbol) for step in STEPS}, []
            for day in sorted(days):
                step, bars = finest(tables, *clock.hours(day))
                if bars.empty:
                    missing.append(f"{symbol} on {day}")
                else:
                    used[step] += 1
                if str(day) == daily.index[0]:                                      # Newly listed: there is one price from before the first trade
                    bars = bars[bars["volume"].cumsum() > 0]
                parts.append(without_totals(bars))
            minutes = pd.concat(parts)
            minutes.index = minutes.index.strftime("%Y-%m-%dT%H:%M:%SZ").rename("start_utc")
            z.writestr(f"{symbol}_1m.csv", minutes.to_csv(float_format="%.10g", lineterminator="\n"))
        # The database keeps the prices that it has seen under this name. With the day in it, those of an older file are not used any more
        z.writestr("about.json", json.dumps({"dataset": f"kaggle-benjaminpo-{datetime.now(UTC):%Y-%m-%d}"} | ABOUT, indent=2) + "\n")
    if missing:
        print(f"Kaggle has no prices during the day for {len(missing)} of {len(missing) + used.total()} days of a stock, for example {missing[0]}.")
        if pack.exists():
            unfinished.unlink()
            raise SystemExit("The old file stays. If you want the new one anyway, delete the old one and run this again.")
    unfinished.replace(pack)
    if folder == FILES:                                                             # The next run is for newer prices
        shutil.rmtree(folder)
    print(f"{pack}: {len(demo)} stocks and funds, {used.total()} days of a stock, {pack.stat().st_size / 1e6:.2f} MB")
    print(", ".join(f"{n} days with a price every {step} min" for step, n in sorted(used.items())))


if __name__ == "__main__":
    main()
