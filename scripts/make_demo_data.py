"""Create the synthetic demo files in data/samples. The trades are invented; only the market prices around them are real.

Usage: python scripts/make_demo_data.py      (the same files are produced every time)
"""
import csv
import json
import random
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from trade_performer.infrastructure.market_data.sources import _read_sample

OUT = Path(__file__).resolve().parents[1] / "data" / "samples"
SEED = 1                      # Chosen because one strategy gains and one loses, which shows more in a demo
NY, CENT, SOH = ZoneInfo("America/New_York"), Decimal("0.01"), "\x01"
# name, kind, broker, holding minutes, trades, chance of trading with the 30-minute move, first hour of the day used
STRATEGIES = [("ORB-1", "ALGO", "DemoBroker A", (3, 45), 42, 0.8, (9, 11)), ("MR-2", "ALGO", "DemoBroker B", (10, 90), 34, 0.2, (10, 15)),
              ("DISC", "MANUAL", "DemoBroker A", (20, 180), 24, 0.55, (9, 15))]


def main(seed: int = SEED) -> None:
    rng = random.Random(seed)
    bars = {}
    for symbol in ("AAPL", "MSFT", "TSLA"):
        for b in _read_sample(OUT / "market" / f"{symbol}_1m.csv.gz"):
            bars.setdefault((symbol, b.start.astimezone(NY).date()), []).append(b)
    keys, rows, n = sorted(bars), [], 0
    busy = {}                                   # Keeps two trades of one strategy from overlapping in the same symbol

    def order(symbol, side, qty, bar, kind, broker, strategy, plan=None, limit=False):
        nonlocal n
        n += 1
        sign = 1 if side == "BUY" else -1
        at = bar.start.astimezone(NY) + timedelta(seconds=rng.randint(5, 50))
        price = bar.low + (bar.high - bar.low) * Decimal(str(round(rng.uniform(0.2, 0.8), 3)))
        price = (price + sign * price * Decimal(rng.randint(0, 4)) / 10_000).quantize(CENT)
        parts = [qty] if rng.random() < 0.75 else [qty // 2, qty - qty // 2]
        for i, part in enumerate(parts, 1):
            rows.append({
                "exec_id": f"DX{n:04d}-{i}", "symbol": symbol, "side": side, "quantity": part, "price": price + CENT * sign * (i - 1),
                "executed_at": (at + timedelta(seconds=i - 1)).strftime("%Y-%m-%d %H:%M:%S"),
                "order_time": (at - timedelta(seconds=rng.randint(1, 4))).strftime("%Y-%m-%d %H:%M:%S"), "order_id": f"DO{n:04d}",
                "order_type": "LIMIT" if limit else "MARKET", "limit_price": price + sign * CENT * rng.randint(1, 6) if limit else "",
                "fees": (Decimal("0.35") + Decimal(part) * Decimal("0.0035")).quantize(CENT), "broker": broker, "strategy_id": strategy,
                "trader": "Demo Trader", "execution_type": kind, "planned_stop_price": plan[0] if plan else "",
                "planned_target_price": plan[1] if plan else ""})
        return price

    for name, kind, broker, hold, count, follow, hours in STRATEGIES:
        for _ in range(count):
            while True:
                symbol, day = rng.choice(keys)
                series = bars[symbol, day]
                starts = [i for i, b in enumerate(series) if i >= 5 and hours[0] <= b.start.astimezone(NY).hour <= hours[1]]
                i = rng.choice(starts)
                j = i + rng.randint(*hold)
                taken = busy.setdefault((name, symbol, day), [])
                if j < len(series) and all(j + 2 < a or i > b + 2 for a, b in taken):
                    taken.append((i, j))
                    break
            rising = series[i].close >= series[max(0, i - 30)].close
            long = rising if rng.random() < follow else not rising
            qty = rng.choice([20, 40, 50, 60, 100])
            step = series[i].close * Decimal(str(rng.choice([0.004, 0.006, 0.01])))
            reward = Decimal(str(rng.choice([1, 1.2, 1.5, 2, 2.5])))
            sign = 1 if long else -1
            plan = ((series[i].close - sign * step).quantize(CENT), (series[i].close + sign * step * reward).quantize(CENT))
            limit = rng.random() < 0.4
            order(symbol, "BUY" if long else "SELL_SHORT", qty, series[i], kind, broker, name, plan if rng.random() < 0.8 else None, limit)
            order(symbol, "SELL" if long else "BUY", qty, series[j], kind, broker, name, None, limit)
    rows.sort(key=lambda r: (r["executed_at"], r["exec_id"]))
    write_csv("demo_executions.csv", rows)

    bad = [dict(r) for r in rows[:6]]
    bad[1]["price"], bad[2]["symbol"], bad[3]["executed_at"], bad[4]["quantity"] = "", "AAPL250321C00240000", "2025-01-06", "-5"
    bad[5]["exec_id"] = bad[0]["exec_id"] = "ERR-1"
    bad[5] = dict(bad[0])
    write_csv("demo_with_errors.csv", bad)

    b = bars["MSFT", keys[-1][1]]
    trips = [{"symbol": "MSFT", "direction": d, "quantity": q, "entry_price": str(b[i].close), "exit_price": str(b[j].close),
              "entry_at": b[i].start.isoformat(), "exit_at": b[j].start.isoformat(), "fees": "1.20", "strategy_id": "DISC",
              "broker": "DemoBroker A", "execution_type": "MANUAL"} for d, q, i, j in (("LONG", 25, 40, 95), ("SHORT", 30, 150, 210))]
    (OUT / "demo_round_trips.json").write_text(json.dumps({"profile": "ROUND_TRIP", "source_timezone": "UTC", "records": trips}, indent=2) + "\n",
                                               encoding="utf-8", newline="\n")
    (OUT / "demo_orders.fix").write_text(fix_log(bars["AAPL", keys[-1][1]]), encoding="ascii", newline="\n")
    print(len(rows), "executions written")


def write_csv(name: str, rows: list[dict]) -> None:
    with open(OUT / name, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys(), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def fix_log(series) -> str:
    """A FIX 4.4 session with a two-part fill, a replay, a replace, a cancelled fill, a corrected fill, a rejection, and a damaged line."""
    seq, lines = {"C": 1, "B": 1}, []

    def send(who: str, kind: str, at: datetime, *fields: tuple[int, object]) -> str:
        seq[who] += 1
        ids = ("DEMOCLIENT", "DEMOBROKER") if who == "C" else ("DEMOBROKER", "DEMOCLIENT")
        body = [(35, kind), (49, ids[0]), (56, ids[1]), (34, seq[who]), (52, stamp(at)), *fields, (60, stamp(at))]
        return add(body)

    def add(body) -> str:
        b = "".join(f"{k}={v}{SOH}" for k, v in body)
        m = f"8=FIX.4.4{SOH}9={len(b)}{SOH}{b}"
        lines.append((m + f"10={sum(m.encode()) % 256:03d}{SOH}").replace(SOH, "|"))
        return lines[-1]

    def stamp(at: datetime) -> str:
        return at.strftime("%Y%m%d-%H:%M:%S.000")

    def new(oid, side, qty, at, *extra):
        send("C", "D", at, (11, oid), (55, "AAPL"), (54, side), (38, qty), *extra)
        send("B", "8", at + timedelta(milliseconds=500), (37, "B" + oid), (11, oid), (17, "A" + oid), (150, 0), (39, 0), (55, "AAPL"), (54, side),
             (38, qty), (151, qty), (14, 0), (6, 0))

    def fill(oid, eid, side, total, qty, price, done, at, kind="F", *extra):
        return send("B", "8", at, (37, "B" + oid), (11, oid), (17, eid), (150, kind), (39, 2 if done >= total else 1), (55, "AAPL"), (54, side),
                    (38, total), (32, qty), (31, price), (14, done), (151, total - done), *extra)

    def at(i, s=0):
        return series[i].start + timedelta(seconds=s)

    a, b, c, d = (series[i].close for i in (30, 75, 130, 200))
    new("F1", 1, 200, at(30), (40, 1))
    first = fill("F1", "X1", 1, 200, 100, a, 100, at(30, 2))
    fill("F1", "X2", 1, 200, 100, a + CENT, 200, at(30, 3))
    # The broker sends X1 again after a reconnect
    replay = [tuple(p.split("=", 1)) for p in first.split("|")[2:-2]]
    replay = [(k, stamp(at(31)) if k == "52" else v) for k, v in replay]
    replay[4:4] = [("43", "Y")]
    replay.append(("122", stamp(at(30, 2))))
    add(replay)
    new("F2", 2, 200, at(75), (40, 2), (44, b))
    send("C", "G", at(75, 20), (11, "F2R"), (41, "F2"), (55, "AAPL"), (54, 2), (38, 200), (40, 2), (44, b - CENT * 2))
    send("B", "8", at(75, 21), (37, "BF2"), (11, "F2R"), (41, "F2"), (17, "R2"), (150, 5), (39, 0), (55, "AAPL"), (54, 2), (38, 200),
         (44, b - CENT * 2), (151, 200), (14, 0))
    fill("F2R", "X3", 2, 200, 200, b - CENT, 200, at(76))
    new("F3", 5, 100, at(130), (40, 1))
    fill("F3", "X4", 5, 100, 100, c, 100, at(130, 2))
    fill("F3", "X5", 5, 100, 100, c + CENT * 3, 100, at(131), "G", (19, "X4"))
    new("F4", 1, 100, at(200), (40, 1))
    fill("F4", "X6", 1, 100, 100, d, 100, at(200, 2))
    fill("F4", "X7", 1, 100, 100, d, 0, at(201), "H", (19, "X6"))
    fill("F4", "X8", 1, 100, 100, d - CENT, 100, at(202))
    send("C", "D", at(210), (11, "F5"), (55, "AAPL"), (54, 1), (38, 100000), (40, 1))
    send("B", "8", at(210, 1), (37, "BF5"), (11, "F5"), (17, "J5"), (150, 8), (39, 8), (55, "AAPL"), (54, 1), (58, "Over demo limit"), (151, 0), (14, 0))
    lines.append(lines[1].replace("AAPL", "AAPX"))         # Damaged on purpose: the checksum no longer matches
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else SEED)
