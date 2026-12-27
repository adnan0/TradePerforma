"""Cut a small offline price sample from the public Kaggle files listed in data/samples/SOURCES.md.

Usage: python scripts/prepare_sample_market_data.py <folder with AAPL_1min.csv, AAPL_1D.csv, ...>

The source timestamps are New York local time plus five hours all year, not UTC. This was confirmed with the Federal Reserve
announcements at 14:00 on 2024-11-07, 2024-12-18, and 2025-01-29. The source has no volume and leaves out the first and last
five minutes of each session. Its split adjustment is inconsistent: AAPL and TSLA are not adjusted for their splits of 2020-08-31.
Only ranges without a split are used, and only MSFT has the 2020 range for the event comparison.
"""
import sys
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parents[1] / "data" / "samples" / "market"
MINUTES, DAYS = ("2025-01-06", "2025-03-07"), ("2024-03-01", "2025-03-07")
EVENT_DAYS = ("2019-10-01", "2020-06-30")
PRICES = ["open", "high", "low", "close"]


def main(source: Path) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for symbol in ("AAPL", "MSFT", "TSLA"):
        daily = pd.read_csv(next(source.rglob(f"{symbol}_1D.csv")), index_col="datetime", parse_dates=True).sort_index()
        ranges = [DAYS, EVENT_DAYS] if symbol == "MSFT" else [DAYS]
        daily = pd.concat([daily.loc[a:b, PRICES] for a, b in ranges]).sort_index()
        daily.index.name = "day"
        daily.to_csv(OUT / f"{symbol}_1d.csv", lineterminator="\n")
        minute = pd.read_csv(next(source.rglob(f"{symbol}_1min.csv")), index_col="datetime", parse_dates=True).sort_index()
        minute.index = (minute.index - pd.Timedelta(hours=5)).tz_localize("America/New_York", ambiguous="NaT", nonexistent="NaT")
        minute = minute.loc[MINUTES[0]:MINUTES[1], PRICES].tz_convert("UTC")
        minute.index = minute.index.strftime("%Y-%m-%dT%H:%M:%SZ")
        minute.index.name = "start_utc"
        minute.to_csv(OUT / f"{symbol}_1m.csv.gz", lineterminator="\n", compression={"method": "gzip", "mtime": 0})
        print(symbol, len(daily), "daily bars,", len(minute), "one-minute bars")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
