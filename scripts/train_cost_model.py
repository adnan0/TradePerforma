"""Train the order cost model: what an order costs at a US broker, for any listed stock. Writes data/models/order_cost/model.json.

Usage: python scripts/train_cost_model.py [--track NAME]                 learn, test, and write the file
       python scripts/train_cost_model.py --final-test [--track NAME]    test the finished file with the reports of November

It learns from the monthly execution reports of ten US brokers (SEC Rule 605), which scripts/collect_training_material.py downloads. Each row of a
report is the average of all orders of one broker in one stock, size class, and order type. The model knows no symbols. It calculates
1. half of the quoted spread, from the price of the stock, its trading volume per day, its daily range, and the days since its listing, up to 20
   (scripts/collect_prices.py),
2. the share of it that the order pays, which depends on the broker and the order. The industry calls it E/Q, effective over quoted spread,
3. what a large order costs on top because it moves the price: the square-root law of market impact.
So it works for a stock that was listed yesterday in the same way as for an old one.
Learning needs scikit-learn (requirements-mlops.lock), the app needs only the file. After the final test nothing may be changed any more.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

from trade_performer.application.errors import AppError
from trade_performer.domain.services.order_cost import (
    DAY_RANGE,
    LOWEST_RANGE_BPS,
    SESSIONS,
    SPREAD_FEATURES,
    STOCK_FEATURES,
    SpreadModel,
)
from trade_performer.domain.symbols import canonical_symbol
from trade_performer.infrastructure.config.settings import ROOT

MATERIAL, OUT = ROOT / "data" / "external" / "training_material", ROOT / "data" / "models" / "order_cost" / "model.json"
REPORTS, TABLE, PRICES = MATERIAL / "execution_reports", MATERIAL / "order_costs", MATERIAL / "prices"
MONTHS, NOVEMBER = ("202608", "202609", "202610"), "202611"

# The name for the screens, and the words that identify the broker in the data of a user. Only words that cannot mean anybody else
BROKERS = {
    "HOOD": ("Robinhood", ["robinhood", "hood"]),
    "FIBS": ("Fidelity", ["fidelity", "fibs"]),
    "WBUS": ("Webull", ["webull", "wbus"]),
    "VGRD": ("Vanguard", ["vanguard", "vgrd"]),
    "ETOR": ("eToro", ["etoro", "etor"]),
    "MSSB": ("Morgan Stanley and E*TRADE", ["morgan stanley", "e*trade", "etrade", "e-trade", "e trade", "mssb"]),
    "SOFI": ("SoFi", ["sofi"]),
    "TTSI": ("Public", ["public.com", "public investing", "ttsi"]),
    "TWTT": ("tastytrade", ["tastytrade", "tastyworks", "twtt"]),
    "TPTG": ("Cash App", ["cash app", "cashapp", "tptg"])}

COLUMNS = {"RprtEntityCd": "firm", "RptDate": "month", "Symbol": "symbol", "LotSizeFlag": "lot", "OrderSize": "size", "OrderType": "type",
           "CvrdOrderCnt": "orders", "CvrdOrderSize": "value", "CvrdOrderQty": "shares", "CvrdOrderExctdQty": "filled",
           "CvrdOrderExctdAwayQty": "filled_away", "ExctdOrderMidPtAvg": "price", "ExctdOrderAvgQuotSprd": "spread", "AvgEffctvSprdPct": "paid"}
TYPES = {"MXXNN": 1, "LYNNN": 0}            # Market orders, and limit orders that could be filled at once

FEATURES = ["broker", "quote_bps", *STOCK_FEATURES, "log_value", "log_shares", "market"]
SPREAD_SETTINGS = {"loss": "squared_error", "max_iter": 150, "learning_rate": 0.06, "max_leaf_nodes": 15, "min_samples_leaf": 20,
                   "early_stopping": False, "random_state": 0}
COST_SETTINGS = {"loss": "squared_error", "max_iter": 150, "learning_rate": 0.1, "max_leaf_nodes": 31, "min_samples_leaf": 60,
                 "early_stopping": False, "random_state": 0}
DIGITS = 9                                  # Decimals of the features
LIMITS = (-1, 5)                            # Shares of the half spread that count when it learns. The few outside come from a very wrong spread
FEW, BUSY, QUIET = 20, 20_000, 1_000        # Orders in one stock in a month: enough for an average, at least, and below
SMALL = (1_000, 10_000)                     # USD. Such orders do not move the price
IMPACT_FROM, IMPACT_FULL = 10_000, 500_000  # USD. The square-root law begins at the first and counts fully from the second on
SIZES = [10_000, 50_000, 200_000, 500_000, math.inf]
USUAL_SIZE, USUAL_SHARE = 2_000_000, 0.1    # USD, and share of the daily volume. Of 1,000 orders in the reports 998 are smaller than both
NEW_BELOW = SESSIONS                        # Days of prices. A stock with fewer has its own error line
FIRST_DAYS = (1, 3, 5, 10)
WIDTHS = [0, 1, 5, 20, 50, 200, 400, math.inf]                                          # Calculated half spread in bps, from narrow to wide
PARTS, BASKET = 5, 50                       # Parts of the stocks for the test, and stocks in a basket
KINDS = {"stock": "stocks", "ETF": "funds"}

Predict = Callable[[np.ndarray], np.ndarray]            # From the features of many orders to the share of the half spread that they pay


# ---- the reports
def app_symbol(text: str) -> str:
    """The reports write BAC-L for a preferred share, GME+ for a warrant, and ABC-RT for a right. The prices have BAC.PRL, GME.WS, and ABC.RT."""
    return canonical_symbol(re.sub(r"-([A-Z]?)$", r".PR\1", re.sub(r"\+(?=\.|$)", ".WS", text)))


def read_report(path: Path) -> pd.DataFrame:
    """The market orders and marketable limit orders of one report that were filled. Costs in bps: half of the spread, 1 bp = $1 per $10,000."""
    with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as f:          # NA is a stock, not a missing value
        d = pd.read_csv(f, sep="|", usecols=list(COLUMNS), dtype={"Symbol": str, "RptDate": str}, keep_default_na=False, na_values=[""])
    d = d.rename(columns=COLUMNS)
    d = d[d.type.isin(TYPES) & (d.filled.fillna(0) + d.filled_away.fillna(0) > 0) & d.paid.notna() & (d.spread > 0) & (d.price > 0)]
    return pd.DataFrame({
        "firm": d.firm, "month": d.month, "symbol": d.symbol.map({s: app_symbol(s) for s in d.symbol.unique()}), "lot": d.lot, "size": d["size"],
        "market": d.type.map(TYPES).astype("int8"), "orders": d.orders, "value": d.value / d.orders, "shares": d.shares / d.orders, "price": d.price,
        "quote_bps": d.spread / d.price * 5_000, "cost_bps": d.paid * 5_000}).reset_index(drop=True)


def load(month: str) -> pd.DataFrame:
    """All reports of a month. A copy of what is needed is kept, because the reports are large and slow to read."""
    parts = []
    for report in sorted(REPORTS.glob(f"*{month}.zip")):
        copy = TABLE / f"{report.stem}.parquet"
        if not copy.exists() or copy.stat().st_mtime < report.stat().st_mtime:
            TABLE.mkdir(parents=True, exist_ok=True)
            read_report(report).to_parquet(copy)
        parts.append(pd.read_parquet(copy))
    if not parts:
        raise AppError(f"There are no reports for {month}. Run: python scripts/collect_training_material.py", "REPORTS_MISSING")
    return pd.concat(parts, ignore_index=True)


# ---- what is known about a stock. The app calculates the same for every order (domain/services/order_cost.py)
def daily_bars() -> pd.DataFrame:
    path = PRICES / "daily_bars.parquet"
    if not path.exists():
        raise AppError("The daily prices are missing. Run: python scripts/collect_prices.py", "PRICES_MISSING")
    bars = pd.read_parquet(path, columns=["symbol", "day", "high", "low", "close", "volume"])
    bars = bars[bars.volume > 0].sort_values(["symbol", "day"], ignore_index=True)
    return bars.assign(dollar_volume=bars.close * bars.volume, range_bps=(bars.high - bars.low) / bars.close * 10_000)


def known_on_each_day(bars: pd.DataFrame) -> pd.DataFrame:
    """What the app would know about a stock on this day: the middle trading volume in USD and daily range of the last 20 days before it."""
    g = bars.groupby("symbol")
    middle = g[["dollar_volume", "range_bps"]].rolling(SESSIONS, min_periods=1).median().reset_index(level=0, drop=True)
    known = pd.DataFrame({"dollar_volume": middle.dollar_volume, "range_bps": middle.range_bps.clip(lower=LOWEST_RANGE_BPS),
                          "days": (g.cumcount() + 1.0).clip(upper=SESSIONS)})
    return bars[["symbol", "day"]].join(known.groupby(bars.symbol).shift()).dropna()


def known_in(known: pd.DataFrame, month: str) -> pd.DataFrame:
    """The average of it over the days of a month, because a report is an average over the month too."""
    x = known[known.day.dt.strftime("%Y%m") == month]
    return np.exp(np.log(x[["dollar_volume", "range_bps"]]).groupby(x.symbol).mean()).join(x.groupby("symbol").days.mean())


def first_listed(bars: pd.DataFrame, months: Sequence[str]) -> pd.Series:
    """Stocks whose first daily price is in one of these months -> that month. One that trades on fewer than half of the days may be an old one."""
    days = pd.Series(range(bars.day.nunique()), index=np.sort(bars.day.unique()))
    g = bars.groupby("symbol").day
    first, traded = g.min(), g.size() / (len(days) - g.min().map(days))
    month = first.dt.strftime("%Y%m")
    return month[month.isin(months) & (traded >= 0.5)]


def examples(rows: pd.DataFrame, known: pd.DataFrame) -> pd.DataFrame:
    """The averages of the reports with what was known about each stock. A stock without daily prices is left out."""
    x = rows.merge(known, left_on="symbol", right_index=True).rename(columns={"quote_bps": "real_quote_bps", "cost_bps": "real"})
    logs = {f"log_{name}": np.log(x[column].clip(lower=least)).round(DIGITS) for name, column, least in (
        ("dollar_volume", "dollar_volume", None), ("range_bps", "range_bps", None), ("value", "value", 1), ("shares", "shares", 1e-3))}
    return x.assign(**logs, stock_orders=x.groupby(["month", "symbol"]).orders.transform("sum"),
                    part=pd.util.hash_array(x.symbol.to_numpy(dtype=object)) % PARTS).reset_index(drop=True)


def all_stocks(orders: Mapping[str, pd.DataFrame], bars: pd.DataFrame) -> pd.DataFrame:
    known = known_on_each_day(bars)
    return pd.concat([examples(rows, known_in(known, month)) for month, rows in orders.items()], ignore_index=True)


def new_stocks(orders: Mapping[str, pd.DataFrame], bars: pd.DataFrame) -> pd.DataFrame:
    """The orders in stocks and funds in the month of their first listing, as if only the prices of their first 1, 3, 5, or 10 days were known."""
    first = first_listed(bars, list(orders))
    rows = pd.concat([r[r.symbol.map(first) == month] for month, r in orders.items()])
    bars = bars[bars.day.dt.strftime("%Y%m") == bars.symbol.map(first)]
    parts = []
    for n in FIRST_DAYS:
        g = bars.groupby("symbol").head(n).groupby("symbol")
        known = pd.DataFrame({"dollar_volume": g.dollar_volume.median(), "range_bps": g.range_bps.median().clip(lower=LOWEST_RANGE_BPS),
                              "days": g.size()})
        parts.append(examples(rows, known).assign(first_days=n))
    x = pd.concat(parts, ignore_index=True)
    kind = pd.read_csv(PRICES / "listed.csv", keep_default_na=False).set_index("symbol").kind
    return x.assign(kind=x.symbol.map(kind).map(KINDS).fillna("warrants, units, and others"))


# ---- the model
def half_spread(spread: SpreadModel, x: pd.DataFrame) -> np.ndarray:
    """In bps, calculated by the code of the app from the properties of the stocks."""
    return spread.bps(x.price.to_numpy(), x.dollar_volume.to_numpy(), x.range_bps.to_numpy(), x.days.to_numpy()).round(DIGITS)


def root_law(x: pd.DataFrame) -> np.ndarray:
    """Daily volatility in bps x root of the order's share of the daily trading volume."""
    return (x.range_bps / DAY_RANGE * np.sqrt(x.value / x.dollar_volume)).to_numpy()


def impact(x: pd.DataFrame, factor: float) -> np.ndarray:
    """What an order costs on top because of its size, in bps."""
    return factor * np.interp(np.log(x.value.clip(lower=1)), np.log([IMPACT_FROM, IMPACT_FULL]), (0, 1)) * root_law(x)


def matrix(x: pd.DataFrame, brokers: Mapping[str, int], broker: int | None = None) -> np.ndarray:
    """The features of the orders. `broker`: as if they had been sent to this one."""
    return x.assign(broker=x.firm.map(brokers) if broker is None else broker)[FEATURES].to_numpy(dtype=float)


@dataclass(frozen=True)
class Model:
    """What was learned, ready to use."""
    spread: SpreadModel
    share: Predict
    brokers: Mapping[str, int]              # In the order of what they cost: neighbours are alike, so one split of a tree parts cheap from dear
    factor: float                           # Of the square-root law

    def costs(self, x: pd.DataFrame) -> np.ndarray:
        """Expected cost in bps: a row for each order, a column for each broker."""
        x = x.assign(quote_bps=half_spread(self.spread, x))
        shares = np.column_stack([self.share(matrix(x, self.brokers, n)) for n in self.brokers.values()])
        return shares * x.quote_bps.to_numpy()[:, None] + impact(x, self.factor)[:, None]


def follow_trees(part: Mapping, x: np.ndarray) -> np.ndarray:
    """The same as predict in scikit-learn, from the plain lists of the file."""
    total, everybody = np.full(len(x), float(part["base"])), np.arange(len(x))
    for tree in part["trees"]:
        feature, threshold, left, right, value = (np.array(tree[k]) for k in ("feature", "threshold", "left", "right", "value"))
        node, rows = np.zeros(len(x), dtype=int), everybody
        while len(rows := rows[feature[node[rows]] >= 0]):
            at = node[rows]
            node[rows] = np.where(x[rows, feature[at]] <= threshold[at], left[at], right[at])
        total += value[node]
    return total


# ---- learning
def _regressor(settings: Mapping):
    try:
        from sklearn.ensemble import HistGradientBoostingRegressor
    except ModuleNotFoundError as exc:
        raise AppError("scikit-learn is not installed. Run: python -m pip install -r requirements-mlops.lock", "SKLEARN_MISSING") from exc
    return HistGradientBoostingRegressor(**settings)


def stock_months(x: pd.DataFrame, *more: str, by: Sequence[str] = ("month", "symbol")) -> pd.DataFrame:
    """One row for each stock and month: average quoted spread and price over all its orders. Averages of fewer than 20 orders are chance."""
    x, averages, by = x[x.stock_orders >= FEW], ["real_quote_bps", "price", *more], list(by)
    s = x[[*by, "orders"]].join(x[averages].mul(x.orders, axis=0)).groupby(by).sum()
    first = x.groupby(by)[["log_dollar_volume", "log_range_bps", "days"]].first()
    return s[averages].div(s.orders, axis=0).round(DIGITS).join(s.orders).join(first)


def learn_spread(x: pd.DataFrame, new: pd.DataFrame) -> dict:
    """The trees that calculate the ln of the half spread. New listings are rare and different: they trade a lot, and still their spread is wide. So the
    model also sees each of them as it looked after its first 1, 3, 5, and 10 days, together with the weight of one more month."""
    s, early, names = stock_months(x), stock_months(new, by=("month", "symbol", "first_days")), list(SPREAD_FEATURES)
    s = pd.concat([s.assign(weight=np.log(s.orders)), early.assign(weight=np.log(early.orders) / len(FIRST_DAYS))])
    fitted = _regressor(SPREAD_SETTINGS).fit(s[names].to_numpy(dtype=float), np.log(s.real_quote_bps), sample_weight=s.weight)
    return {"features": names, **as_numbers(fitted)}


def broker_numbers(x: pd.DataFrame) -> dict[str, int]:
    return {firm: n for n, firm in enumerate(paid_share(x, ["firm"]).sort_values().index)}


def paid_share(x: pd.DataFrame, by: Sequence[str], quote: str = "real_quote_bps") -> pd.Series:
    """The average share of the half spread that is paid (E/Q)."""
    s = x[list(by)].assign(paid=x.real * x.orders, quoted=x[quote] * x.orders).groupby(list(by)).sum()
    return (s.paid / s.quoted).rename("share")


def size_factor(x: pd.DataFrame, low: float = IMPACT_FULL, high: float = math.inf) -> float:
    """The factor of the square-root law: what orders of this size cost more than those of 1,000 to 10,000 USD in the same stock, at the same broker,
    in the same month, and of the same type, divided by `root_law`. So nothing but the size differs."""
    same = ["month", "firm", "symbol", "market"]
    small, large = x[x.value.between(*SMALL)], x[(x.value >= low) & (x.value < high)]
    small = small[same].assign(paid=small.real * small.orders, count=small.orders).groupby(same).sum()
    small = small[small["count"] >= FEW]
    large = large.merge((small.paid / small["count"]).rename("small"), left_on=same, right_index=True)
    return float(((large.real - large.small) * large.orders).sum() / (root_law(large) * large.orders).sum()) if len(large) else 0.0


def learn(x: pd.DataFrame, new: pd.DataFrame) -> tuple[Model, dict]:
    """The model, and its parts for the file. The square-root law comes first, and the trees learn the rest, so nothing counts twice."""
    spread, brokers, factor = learn_spread(x, new), broker_numbers(x), round(max(size_factor(x), 0.0), 3)
    x = x.assign(quote_bps=half_spread(SpreadModel({"spread": spread}), x))
    share = (x.real / x.quote_bps).clip(*LIMITS) - impact(x, factor) / x.quote_bps
    # Each broker counts the same in each month, so that the largest one does not decide alone. Squared errors, because costs are added up later:
    # the model has to be right on average, not only in the middle
    weight = x.orders / x.groupby(["firm", "month"]).orders.transform("sum")
    fitted = _regressor(COST_SETTINGS).fit(matrix(x, brokers), share, sample_weight=weight * len(x))
    return Model(SpreadModel({"spread": spread}), fitted.predict, brokers, factor), {
        "spread": spread, "cost": {"unit": "half spread", "features": FEATURES, **as_numbers(fitted)},
        "impact": {"y": factor, "from_usd": IMPACT_FROM, "full_from_usd": IMPACT_FULL}}


def as_numbers(fitted) -> dict:
    """The trees as plain lists. Node 0 is the start; feature -1 marks a leaf. Many orders lie exactly on a limit and belong to its left side. The
    last digits of the same value can differ in the app, so here values are rounded, and limits are a hair higher."""
    trees = []
    for (tree,) in fitted._predictors:
        n, leaf = tree.nodes, tree.nodes["is_leaf"].astype(bool)
        limit = n["num_threshold"] + 10.0**-DIGITS
        trees.append({"feature": np.where(leaf, -1, n["feature_idx"]).tolist(), "threshold": np.where(leaf, 0.0, limit).tolist(),
                      "left": np.where(leaf, 0, n["left"]).tolist(), "right": np.where(leaf, 0, n["right"]).tolist(),
                      "value": [round(float(v), 10) for v in np.where(leaf, n["value"], 0)]})
    return {"base": float(fitted._baseline_prediction.item()), "trees": trees}


# ---- judging. A row of a report counts with its orders
def mean(values, weights) -> float:
    return float(np.average(values, weights=weights))


def level(values: np.ndarray, weights: np.ndarray, share: float) -> float:
    """This share of the orders has at most this value."""
    order = np.argsort(values)
    counted = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(counted, share * counted[-1])])


def estimated(model: Model, seen: pd.DataFrame, x: pd.DataFrame) -> pd.DataFrame:
    """The orders with what the model expects at their own broker and at one that is not known, and with what is expected without a model. All of it
    knows only the orders `seen`. The simple rule is the calculated spread x the usual share for this broker, size class, and type."""
    costs, own = model.costs(x), (np.arange(len(x)), x.firm.map(model.brokers).to_numpy())
    cost = costs[own]
    costs[own] = np.nan                     # A broker that is not known has never published a report
    keys, seen = ["firm", "size", "lot", "market"], seen.assign(quote_bps=half_spread(model.spread, seen))
    x = x.assign(quote_bps=half_spread(model.spread, x), cost=cost, typical=np.nanmedian(costs, axis=1),
                 flat_number=level(seen.real.to_numpy(), seen.orders.to_numpy(), 0.5))
    share = x[keys].merge(paid_share(seen, keys, "quote_bps").reset_index(), on=keys, how="left").share.fillna(
        mean(seen.real, seen.orders) / mean(seen.quote_bps, seen.orders))
    return x.assign(simple_rule=share.to_numpy() * x.quote_bps)


def on_line(line: Mapping[str, float], quote, cost):
    """The error line of the app."""
    return line["bps"] + line["of_spread"] * quote + line["of_cost"] * np.maximum(cost, 0)


def error_line(error, quote, cost, weights, share: float = 0.9) -> dict[str, float]:
    """The line `bps + of_spread * half spread + of_cost * cost` that 90% of the errors stay below (quantile regression). Each class of width counts
    the same, and errors count in units of the spread, so that the line fits for narrow and for wide spreads."""
    error, quote, cost, weights = (np.asarray(v, dtype=float) for v in (error, quote, np.maximum(cost, 0), weights))
    width = np.digitize(quote, WIDTHS[1:-1], right=True)
    weights = weights / np.bincount(width, weights)[width] / quote

    def loss(of_spread: int, of_cost: int) -> tuple[float, float, int, int]:
        """Both in hundredths."""
        rest = error - of_spread / 100 * quote - of_cost / 100 * cost
        bps = max(level(rest, weights, share), 0.0)
        return mean(np.where(rest > bps, share * (rest - bps), (1 - share) * (bps - rest)), weights), bps, of_spread, of_cost
    best = loss(0, 0)
    for step in (25, 5, 1):                 # The loss has one valley only: go down in large steps, then in smaller ones
        while (lower := min(loss(best[2] + i * step, best[3] + j * step) for i, j in product((-1, 0, 1), repeat=2)
                            if best[2] + i * step >= 0 <= best[3] + j * step)) < best:
            best = lower
    return {"bps": math.ceil(best[1] * 1_000) / 1_000, "of_spread": best[2] / 100, "of_cost": best[3] / 100}


def baskets(x: pd.DataFrame) -> pd.DataFrame:
    """Average costs of 50 different stocks of one broker in one month, all about equally wide: the errors of single stocks even out, and the error
    that all share stays. Stocks with many orders are drawn more often, as people trade them more often."""
    x, rng, out = x[x.orders >= FEW], np.random.default_rng(0), []
    averages, one = ["quote_bps", "cost", "real"], ["month", "firm", "symbol"]
    s = x[[*one, "orders"]].join(x[averages].mul(x.orders, axis=0)).groupby(one).sum()
    s = s[averages].div(s.orders, axis=0).join(s.orders).reset_index()
    for (month, firm, _), g in s.groupby(["month", "firm", pd.cut(s.quote_bps, WIDTHS)], observed=True):
        for _ in range(20 if len(g) >= 2 * BASKET else 0):
            picked = g.iloc[rng.choice(len(g), BASKET, replace=False, p=g.orders / g.orders.sum())]
            out.append({"month": month, "firm": firm, **picked[averages].mean()})
    return pd.DataFrame(out, columns=["month", "firm", *averages])


def groups(x: pd.DataFrame) -> dict[str, pd.Series]:
    parts = {"all": x.orders > 0, "busy stocks": x.stock_orders >= BUSY, "other stocks": x.stock_orders.between(QUIET, BUSY - 1),
             "quiet stocks": x.stock_orders < QUIET, "price below 1 USD": x.price < 1, "orders below 10,000 USD": x.value < 10_000,
             "orders from 200,000 USD": x.value >= 200_000, "orders from 1,000,000 USD": x.value >= 1_000_000}
    parts |= {f"month {m}": x.month == m for m in sorted(x.month.unique())}
    parts |= {f"half spread {low} to {high} bps": (x.quote_bps > low) & (x.quote_bps <= high) for low, high in zip(WIDTHS, WIDTHS[1:])}
    parts |= {name: x.firm == firm for firm, (name, _) in BROKERS.items()}
    return {name: m for name, m in parts.items() if m.any()}


def judge(x: pd.DataFrame, line: Mapping[str, float], cost: str = "cost", each_stock_the_same: bool = False) -> dict[str, dict[str, float]]:
    """The results for groups of orders. Errors in bps per order. `covered` is the share of the orders within the error line. Averages of fewer than
    20 orders do not count there, because their chance is not an error of the model."""
    e = pd.DataFrame({name: (x[column] - x.real).abs() for name, column in (
        ("error", cost), ("simple_rule", "simple_rule"), ("flat_number", "flat_number"))}).assign(expected_average=x[cost], real_average=x.real)
    inside, enough = e.error <= on_line(line, x.quote_bps, x[cost]), x.orders >= FEW
    counts, out = one_per_stock(x) if each_stock_the_same else x.orders, {}
    for name, m in groups(x).items():
        out[name] = {"orders": int(x.orders[m].sum()), "stocks": int(x.symbol[m].nunique()), **{k: mean(e[k][m], x.orders[m]) for k in e}}
        if (m & enough).any():
            out[name]["covered"] = mean(inside[m & enough], counts[m & enough])
    return out


def one_per_stock(x: pd.DataFrame) -> pd.Series:
    """Weights with which each stock counts the same, so that one with very many orders does not decide alone."""
    return x.orders / x.groupby("symbol").orders.transform("sum")


def spread_check(x: pd.DataFrame) -> dict[str, float]:
    """How far the calculated spread of a stock is from the one in the reports, as a factor."""
    s = stock_months(x, "quote_bps")
    ratio = np.log(s.quote_bps / s.real_quote_bps)
    half, most, usual = np.exp([ratio.abs().quantile(0.5), ratio.abs().quantile(0.9), ratio.median()]).tolist()
    return {"stocks": len(s), "half_within_factor": half, "90_percent_within_factor": most, "calculated_to_real": usual}


def results(x: pd.DataFrame, new: pd.DataFrame, lines: Mapping[str, Mapping[str, float]]) -> dict:
    """The same tables for the test and for the final test."""
    old, many, months, first = x[x.days >= NEW_BELOW], baskets(x), {m: x[x.month == m] for m in sorted(x.month.unique())}, {}
    for (kind, days), g in new.groupby(["kind", "first_days"]):
        first[f"{kind}, {days} day{'s'[:days > 1]} of prices"] = {
            **judge(g, lines["new"], each_stock_the_same=True)["all"], "calculated_to_real_spread": spread_check(g)["calculated_to_real"]}
    error, inside = (many.cost - many.real).abs(), on_line(lines["average"], many.quote_bps, many.cost)
    return {"broker known": judge(old, lines["known"]), "broker not known": judge(old, lines["unknown"], "typical"), "first listed": first,
            "50 stocks together": {"baskets": len(many), "error": float(error.mean()), "covered": float((error <= inside).mean())},
            "paid share of the half spread": {BROKERS[firm][0]: float(share) for firm, share in paid_share(x, ["firm"]).items()},
            "factor of the size": {f"{low:,} to {high:,} USD": {k: size_factor(d, low, high) for k, d in {**months, "together": x}.items()}
                                   for low, high in zip(SIZES, SIZES[1:])},
            "calculated spread": spread_check(x)}


# ---- the training
def train() -> dict:
    bars, orders = daily_bars(), {month: load(month) for month in MONTHS}
    x, new = all_stocks(orders, bars), new_stocks(orders, bars)

    # The test: every order is expected by a model that saw neither its stock nor its month
    tested, first = [], []
    for month, part in product(MONTHS, range(PARTS)):
        seen, seen_new = (d[(d.month != month) & (d.part != part)].reset_index(drop=True) for d in (x, new))
        model = learn(seen, seen_new)[0]
        for rows, out in ((x, tested), (new, first)):
            if len(rows := rows[(rows.month == month) & (rows.part == part)]):
                out.append(estimated(model, seen, rows.reset_index(drop=True)))
        print(f"Tested with {month}, part {part + 1} of {PARTS} of the stocks.", flush=True)
    tested, first = pd.concat(tested, ignore_index=True), pd.concat(first, ignore_index=True)

    def line(rows: pd.DataFrame, costs: Sequence[str], weights: pd.Series) -> dict[str, float]:
        rows = rows.assign(weights=weights)[rows.orders >= FEW]
        parts = [rows.sample(min(len(rows), 100_000), random_state=0).assign(expected=lambda r, c=cost: r[c]) for cost in costs]
        d = pd.concat(parts)
        return error_line((d.expected - d.real).abs(), d.quote_bps, d.expected, d.weights)
    old, many = tested[tested.days >= NEW_BELOW], baskets(tested)
    error_90 = {"known": line(old, ["cost"], old.orders), "unknown": line(old, ["typical"], old.orders),
                "new": line(first, ["cost", "typical"], one_per_stock(first)),
                "average": error_line((many.cost - many.real).abs(), many.quote_bps, many.cost, np.ones(len(many)))}

    # The model for the app learns from all stocks and months
    final, parts = learn(x, new)
    file = {"version": "order-cost-2", "created": date.today().isoformat(), "period": "August to October 2026", "period_start": "2026-08-01",
            "period_end": "2026-10-31", "source": "Monthly execution quality reports of ten US brokers (SEC Rule 605)",
            **parts, "usual_size_usd": USUAL_SIZE, "usual_share_of_volume": USUAL_SHARE, "error_90": error_90, "new_below_days": NEW_BELOW,
            "lowest_range_bps": LOWEST_RANGE_BPS, "sessions": SESSIONS, "tests": {"august to october": results(tested, first, error_90)},
            "brokers": {firm: {"name": BROKERS[firm][0], "names": BROKERS[firm][1], "number": n} for firm, n in final.brokers.items()}}
    sample = x.sample(min(len(x), 10_000), random_state=1).reset_index(drop=True)
    difference = float(np.abs(from_file(file).costs(sample) - final.costs(sample)).max())
    if difference > 1e-6:
        raise AppError(f"The exported trees differ from scikit-learn by up to {difference:.2g} bps.", "EXPORT_DIFFERS")
    print(f"The exported trees differ from scikit-learn by at most {difference:.1e} bps.", flush=True)
    return file


# ---- the final test
def final_test(file: Mapping) -> dict:
    """The finished file with the reports of a month that nobody has looked at before."""
    bars, model, orders = daily_bars(), from_file(file), {NOVEMBER: load(NOVEMBER)}
    seen = all_stocks({month: load(month) for month in MONTHS}, bars)
    return results(estimated(model, seen, all_stocks(orders, bars)), estimated(model, seen, new_stocks(orders, bars)), file["error_90"])


# ---- the file
def from_file(file: Mapping) -> Model:
    return Model(SpreadModel(file), lambda x: follow_trees(file["cost"], x), {firm: b["number"] for firm, b in file["brokers"].items()},
                 file["impact"]["y"])


def rounded(tests):
    """Four significant digits are enough for results."""
    if isinstance(tests, dict):
        return {k: rounded(v) for k, v in tests.items()}
    return float(f"{tests:.4g}") if isinstance(tests, float) else tests


def fingerprint(file: Mapping) -> str:
    """Of the model without the results of the tests. It shows that nothing was changed after the final test."""
    return hashlib.sha256(json.dumps({k: v for k, v in file.items() if k not in ("tests", "created")}, sort_keys=True).encode()).hexdigest()


def write_file(file: Mapping, path: Path) -> None:
    """A line for each tree and each entry, so that Git can show changes."""
    def text(value) -> str:
        if not (isinstance(value, dict) and "trees" in value):
            return json.dumps(value, ensure_ascii=False)
        trees = ",\n".join(json.dumps(tree, separators=(",", ":")) for tree in value["trees"])
        return "{" + ", ".join(f'"trees": [\n{trees}]' if k == "trees" else f"{json.dumps(k)}: {json.dumps(v)}" for k, v in value.items()) + "}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{" + ",\n".join(f"{json.dumps(k)}: {text(v)}" for k, v in file.items()) + "}\n", encoding="utf-8", newline="\n")


def read_file(path: Path) -> dict:
    if not path.exists():
        raise AppError("There is no finished model. Run this script without --final-test first.", "MODEL_MISSING")
    return json.loads(path.read_text(encoding="utf-8"))


def track(name: str, file: Mapping, path: Path) -> str:
    """Record the run in MLflow: settings, results, and the file."""
    from trade_performer.infrastructure import tracking

    def flat(x: Mapping, start: str = "") -> dict[str, float]:
        parts = [flat(v, f"{start}{k}.") if isinstance(v, dict) else {f"{start}{k}": v} for k, v in x.items() if not isinstance(v, str)]
        return {re.sub(r"[^\w./ -]", "", k): float(v) for part in parts for k, v in part.items()}
    reports = "".join(hashlib.sha256(f.read_bytes()).hexdigest() for m in MONTHS for f in sorted(REPORTS.glob(f"*{m}.zip")))
    mlflow = tracking.open_tracking("order-cost")
    with mlflow.start_run(run_name=name, tags={**tracking.code_version(), "fingerprint": file["tests"]["fingerprint"]}) as run:
        mlflow.log_params({**{f"spread_{k}": v for k, v in SPREAD_SETTINGS.items()}, **{f"cost_{k}": v for k, v in COST_SETTINGS.items()},
                           "features": ", ".join(FEATURES), "learned_from": ", ".join(MONTHS), "impact": json.dumps(file["impact"]),
                           "error_90": json.dumps(file["error_90"]), "reports_sha256": hashlib.sha256(reports.encode()).hexdigest(),
                           "file_sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        mlflow.log_metrics(flat(file["tests"]))
        mlflow.log_artifact(str(path))
    return run.info.run_id


def show(tests: Mapping, depth: int = 0) -> None:
    for name, v in tests.items():
        if isinstance(v, dict) and any(isinstance(w, dict) for w in v.values()):
            print(f"{'  ' * depth}{name}")
            show(v, depth + 1)
        else:
            print(f"{'  ' * depth}{name:28} {'  '.join(f'{k} {w:,}' for k, w in v.items()) if isinstance(v, dict) else v}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--final-test", action="store_true", help="test the finished file with the reports of November")
    parser.add_argument("--track", metavar="NAME", help="record the run in MLflow under this name")
    args = parser.parse_args(argv)
    try:
        if args.final_test:
            file = read_file(OUT)
            if file["tests"]["fingerprint"] != fingerprint(file):
                raise AppError("The file was changed after the training. Run the training again.", "MODEL_CHANGED")
            file["tests"]["november"] = rounded(final_test(file))
        else:
            file = train()
            file["tests"] = {"fingerprint": fingerprint(file), **rounded(file["tests"])}
            old = read_file(OUT)["tests"] if OUT.exists() else {}
            if old.get("fingerprint") == file["tests"]["fingerprint"] and "november" in old:
                file["tests"]["november"] = old["november"]            # Exactly the same model again, so its final test still counts
        show(file["tests"]["november"] if args.final_test else {**file["tests"], "error_90": file["error_90"], "impact": file["impact"]})
        write_file(file, OUT)
        print(f"{OUT.name}: {OUT.stat().st_size / 1e6:.2f} MB, SHA-256 {hashlib.sha256(OUT.read_bytes()).hexdigest()}")
        if args.track:
            print(f"Recorded in MLflow as '{args.track}' (run {track(args.track, file, OUT)}). To see it: python scripts/mlflow_ui.py")
    except AppError as e:
        print(e.message)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
