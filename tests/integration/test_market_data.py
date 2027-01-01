import gzip
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace

import httpx
import pandas as pd
import pytest
from alpaca_service import NOW, Alpaca, at, minutes, sources, weekdays
from helpers import FIXTURES
from parts import make_analysis
from test_import_and_run import load, value

from trade_performer.application.errors import DataUnavailable
from trade_performer.application.ports.market_data import BarRequest, Interval
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.market_data.sources import SampleFileSource, TwelveDataSource, databento_sources
from trade_performer.infrastructure.persistence.repository import SqlBarCache


def at_utc(y, m, d):
    return datetime(y, m, d, tzinfo=UTC)


def twelve(handler, **kw):
    return TwelveDataSource("secret", httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.example"), **kw)


def good(request):
    return httpx.Response(200, json={"status": "ok", "values": [
        {"datetime": f"2025-01-{d:02d}", "open": "10", "high": "12", "low": "9", "close": "11", "volume": "100"} for d in (6, 7, 8)]})


DAILY = BarRequest("AAPL", Interval.DAILY, at_utc(2025, 1, 6), at_utc(2025, 1, 8))


def test_routing_dates():
    summary, mini, itch = databento_sources("k")

    def usable(interval, start):
        r = BarRequest("AAPL", interval, start, at_utc(2026, 1, 1))
        return [s.dataset for s in (summary, mini, itch) if s.unsuitable(r) is None]
    assert usable(Interval.DAILY, at_utc(2024, 1, 2)) == ["EQUS.SUMMARY"]
    assert usable(Interval.MINUTE, at_utc(2023, 3, 28)) == ["EQUS.MINI", "XNAS.ITCH"]
    assert usable(Interval.MINUTE, at_utc(2023, 3, 27)) == ["XNAS.ITCH"] and usable(Interval.MINUTE, at_utc(2018, 4, 30)) == []


def test_databento_gives_a_volume_only_where_it_is_that_of_the_whole_market():
    """The one-minute sets have about 4% of the trading or a single exchange. A stock on its first day would look 25 times less traded than it is."""
    table = pd.DataFrame({k: [Decimal(10)] for k in ("open", "high", "low", "close")} | {"volume": [700]}, index=[pd.Timestamp("2025-01-06", tz="UTC")])
    client = SimpleNamespace(timeseries=SimpleNamespace(get_range=lambda **query: SimpleNamespace(to_df=lambda price_type: table)))
    for source, volume in zip(databento_sources("k"), (700, None, None)):
        source._client, source.available = client, (at_utc(2018, 5, 1), at_utc(2026, 1, 1))
        bar, = source.fetch(BarRequest("AAPL", source.interval, at_utc(2025, 1, 6), at_utc(2025, 1, 7))).bars
        assert (bar.close, bar.volume) == (10, volume), source.dataset


def test_twelve_data_is_daily_only_hidden_and_keeps_the_key_out_of_the_address():
    seen = []
    source = twelve(lambda r: (seen.append(r), good(r))[1])
    result = source.fetch(DAILY)
    assert [b.start.day for b in result.bars] == [6, 7] and not result.display_allowed and result.adjustment_mode == "splits"
    assert "secret" not in str(seen[0].url) and seen[0].headers["authorization"] == "apikey secret"
    assert source.unsuitable(BarRequest("AAPL", Interval.MINUTE, at_utc(2025, 1, 6), at_utc(2025, 1, 7)))


def test_twelve_data_waits_for_the_minute_limit():
    now, slept = [0.0], []

    def sleep(s):
        slept.append(s)
        now[0] += s
    source = twelve(good, clock=lambda: now[0], sleep=sleep)
    for _ in range(9):
        source.fetch(DAILY)
    assert slept == [60]


def test_reasons_are_given_when_nothing_fits(clock):
    limited = twelve(lambda r: httpx.Response(200, json={"status": "error", "code": 429, "message": "limit"}))
    with pytest.raises(DataUnavailable) as e:
        MarketDataRouter([databento_sources("k")[2], limited], clock).bars(DAILY)
    assert len(e.value.reasons) == 2 and "secret" not in str(e.value.reasons)


@pytest.mark.db
def test_unfinished_range_is_not_reused_as_complete(db, clock):
    calls = []
    router = MarketDataRouter([twelve(lambda r: (calls.append(1), good(r))[1])], clock, SqlBarCache(db))
    today = datetime.now(UTC).date()
    router.daily_range("AAPL", date(2025, 1, 6), date(2025, 1, 8))
    router.daily_range("AAPL", date(2025, 1, 7), date(2025, 1, 8))
    assert len(calls) == 1
    for _ in range(2):
        router.daily_range("AAPL", date(2025, 1, 6), date(today.year + 1, 1, 1))
    assert len(calls) == 3


def test_provider_gets_its_own_symbol_and_the_result_keeps_ours(clock):
    from trade_performer.infrastructure.config.settings import ROOT, load_symbol_map
    seen = []
    source = twelve(lambda r: (seen.append(r.url.params["symbol"]), good(r))[1])
    router = MarketDataRouter([source], clock, symbols={("Twelve Data", "BRK.B"): "BRK-B"})
    result = router.daily_range("BRK.B", date(2025, 1, 6), date(2025, 1, 8))
    assert seen == ["BRK-B"] and result.symbol == "BRK.B"
    assert load_symbol_map(ROOT / "config" / "symbol_map.csv")["Databento", "BRK.B"] == "BRK.B"


def test_every_attempt_failing_gives_a_reason_and_no_price(clock, monkeypatch):
    calls = []
    monkeypatch.setattr("trade_performer.infrastructure.market_data.sources.time.sleep", calls.append)
    with pytest.raises(DataUnavailable) as e:
        MarketDataRouter([twelve(lambda r: httpx.Response(503))], clock).bars(DAILY)
    assert calls == [1, 3] and "could not be reached" in e.value.reasons[0]


# ---- Alpaca first, and many symbols with few requests
def alpaca_router(service, clock, cache=None, now=NOW, symbols=None, more=()):
    return MarketDataRouter([*sources(service, now), *more], clock, cache, symbols=symbols)


def prices(result):
    return [(b.start, b.open, b.high, b.low, b.close, b.volume) for b in result.bars]


@pytest.fixture
def no_wait(monkeypatch):
    waits = []
    monkeypatch.setattr("trade_performer.infrastructure.market_data.sources.time.sleep", waits.append)
    return waits


@pytest.mark.db
def test_minutes_of_many_symbols_need_one_request_a_day(db, clock):
    monday, tuesday = date(2026, 8, 3), date(2026, 8, 4)
    bars = {s: [(at(10, m, d), price + m, 5) for d in (3, 4) for m in range(3)] for s, price in (("AAPL", 100), ("BRK.B", 500), ("NE.WSA", 1))}
    service, ours = Alpaca(bars), {("Alpaca", "NE.WS.A"): "NE.WSA"}
    router = alpaca_router(service, clock, SqlBarCache(db), symbols=ours)
    router.prepare_minutes({monday: ["AAPL", "BRK.B", "NE.WS.A", "AAPL"], tuesday: {"AAPL", "BRK.B"}})
    assert sorted((q["asof"], q["symbols"]) for q, _ in service.seen) == [("2026-08-03", "AAPL,BRK.B,NE.WSA"), ("2026-08-04", "AAPL,BRK.B")]
    single = alpaca_router(Alpaca(bars), clock, symbols=ours)
    for symbol, day in (("AAPL", monday), ("BRK.B", monday), ("NE.WS.A", monday), ("AAPL", tuesday), ("BRK.B", tuesday)):
        got = router.minute_day(symbol, day)
        assert got.symbol == symbol and len(got.bars) == 3 and prices(got) == prices(single.minute_day(symbol, day))
    assert len(router.minute_day("AAPL", monday, (at(10, 1, 3), at(10, 2, 3))).bars) == 1
    router.prepare_minutes({monday: ["AAPL", "BRK.B", "NE.WS.A"], tuesday: ["AAPL", "BRK.B"]})
    assert len(service.seen) == 2                               # Everything came from the database


@pytest.mark.db
def test_symbols_without_trades_are_not_asked_again(db, clock):
    service, day = Alpaca({"AAPL": [(at(10), 100, 5)]}), date(2026, 8, 4)
    router, wanted = alpaca_router(service, clock, SqlBarCache(db)), {day: ["AAPL", "QUIET", "SILENT"]}
    router.prepare_minutes(wanted)
    assert [q["symbols"] for q, _ in service.seen] == ["AAPL,QUIET,SILENT", "QUIET,SILENT"]         # The second time with the symbols of today
    router.prepare_minutes(wanted)
    for symbol in ("QUIET", "SILENT"):
        with pytest.raises(DataUnavailable) as e:
            router.minute_day(symbol, day)
        assert e.value.reasons == ["Alpaca SIP: No bars were returned for this range"]              # One reason, although Alpaca has two sources here
    assert len(service.seen) == 2


@pytest.mark.db
def test_a_day_that_is_not_over(db, clock):
    now = [NOW]                                                 # 14:00:30, so there are prices up to 13:44
    service = Alpaca({s: [(at(h, m, 5), 10, 1) for h in range(9, 16) for m in range(60)] for s in ("AAPL", "MSFT")})
    router, today = alpaca_router(service, clock, SqlBarCache(db), lambda: now[0]), date(2026, 8, 5)
    router.prepare_minutes({today: ["AAPL", "MSFT"]})
    late, early = (at(13, 0, 5), at(15, 0, 5)), (at(9, 30, 5), at(10, 0, 5))
    assert router.minute_day("AAPL", today, late).bars[-1].start == at(13, 43, 5) and len(router.minute_day("MSFT", today, late).bars) == 44
    assert len(service.seen) == 1                               # The needed part is not complete, but there is nothing newer
    now[0] += timedelta(minutes=30)
    assert len(router.minute_day("AAPL", today, early).bars) == 30 and len(service.seen) == 1
    assert router.minute_day("AAPL", today, late).bars[-1].start == at(14, 13, 5) and len(service.seen) == 2
    now[0] += timedelta(days=1)
    assert router.minute_day("AAPL", today).bars[-1].start == at(15, 59, 5) and len(service.seen) == 3


@pytest.mark.db
def test_daily_prices_of_many_symbols_need_one_request(db, clock):
    bars = {s: weekdays(date(2026, 1, 2), date(2026, 8, 4), price) for s, price in (("SPY", 500), ("AAPL", 10), ("MSFT", 20))}
    service = Alpaca(bars | {"NEW": weekdays(date(2026, 7, 1), date(2026, 8, 4))})
    router = alpaca_router(service, clock, SqlBarCache(db))
    periods = {"AAPL": (date(2026, 6, 1), date(2026, 7, 1)), "MSFT": (date(2026, 7, 6), date(2026, 7, 31)),
               "NEW": (date(2026, 7, 27), date(2026, 7, 30))}
    router.prepare_daily(periods, 60)
    assert len(service.seen) == 1
    single = alpaca_router(Alpaca(service.bars), clock)
    for symbol in ("AAPL", "MSFT", "NEW"):
        assert prices(router.daily_history(symbol, *periods[symbol], 60)) == prices(single.daily_history(symbol, *periods[symbol], 60))
    assert [q["symbols"] for q, _ in service.seen] == ["AAPL,MSFT,NEW,SPY", "NEW"]      # A new stock is asked for on its own


@pytest.mark.db
def test_what_could_not_be_loaded_together_is_loaded_one_by_one(db, clock):
    service = Alpaca({s: [(at(10), 10, 1)] for s in ("AAPL", "MSFT")}, errors=[httpx.Response(400, json={"message": "invalid symbol"})])
    router, day = alpaca_router(service, clock, SqlBarCache(db)), date(2026, 8, 4)
    router.prepare_minutes({day: ["AAPL", "MSFT"]})
    assert router.minute_day("AAPL", day).bars and router.minute_day("MSFT", day).bars
    assert [q["symbols"] for q, _ in service.seen] == ["AAPL,MSFT", "AAPL", "MSFT"]


@pytest.mark.db
def test_the_same_prices_can_arrive_twice_at_the_same_moment(db):
    """The blotter and an analysis, or both websites, need the same prices. The first ones are kept, and nobody gets an error."""
    wanted = [BarRequest(symbol, Interval.DAILY, at_utc(2025, 1, 6), at_utc(2025, 1, 9)) for symbol in ("AAPL", "MSFT", "TSLA", "NVDA", "IBM")]
    source, cache, start = twelve(good), SqlBarCache(db), Barrier(4)
    loaded = [source.fetch(x) for x in wanted]

    def store(turn):
        results = [replace(x) for x in loaded]
        start.wait(10)
        cache.save(results[turn:] + results[:turn])                 # Each one in another order
        return {x.symbol: x.reference_id for x in results}
    with ThreadPoolExecutor(4) as pool:
        first, *others = pool.map(store, range(4))
    assert all(x == first for x in others) and len(set(first.values())) == 5
    for found in cache.find_many(source, [(x, None) for x in wanted]):
        assert found.reference_id == first[found.symbol] and [b.start.day for b in found.bars] == [6, 7, 8]


@pytest.mark.db
def test_two_analyses_at_the_same_moment_load_the_prices_once(db, clock):
    service, days = Alpaca({s: [(at(10), 100, 5)] for s in ("AAPL", "MSFT")}), {date(2026, 8, 4): ["AAPL", "MSFT"]}
    router, start = alpaca_router(service, clock, SqlBarCache(db)), Barrier(2)

    def prepare(_):
        start.wait(10)
        router.prepare_minutes(days)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(prepare, range(2)))
    assert len(service.seen) == 1


@pytest.mark.db
def test_without_internet_only_the_first_symbol_waits(db, clock, no_wait, monkeypatch):
    service, day = Alpaca({"S1": [(at(10), 10, 1)]}, errors=[httpx.ConnectError("no internet")] * 3), date(2026, 8, 4)
    router, symbols = alpaca_router(service, clock, SqlBarCache(db)), [f"S{i}" for i in range(12)]
    router.prepare_minutes({day: symbols})                      # Does not raise
    for symbol in symbols:
        with pytest.raises(DataUnavailable) as e:
            router.minute_day(symbol, day)
        assert e.value.reasons == ["Alpaca SIP: Alpaca could not be reached"]
    assert len(service.seen) == 3 and no_wait == [1, 3]
    monkeypatch.setattr("trade_performer.infrastructure.market_data.router.PAUSE", 0)
    assert router.minute_day("S1", day).bars                    # After the pause it is tried again


@pytest.fixture
def three_symbols(db, clock, session_id, tmp_path):
    """One trade in AAPL, one in a stock that has a new name since (the broker wrote the new one), and one in a symbol that does not exist."""
    rows = [f"{s}-{side},{s},{side},10,{price},2026-08-04 {time}:05,2026-08-04 {time}:01,O-{s}-{side},1,DEMO"
            for s in ("AAPL", "NEW", "ZZZZQ") for side, price, time in (("BUY", 10, "10:00"), ("SELL", 11, "11:00"))]
    path = tmp_path / "three.csv"
    path.write_text("exec_id,symbol,side,quantity,price,executed_at,order_time,order_id,fees,broker\n" + "\n".join(rows), encoding="utf-8")
    _, summary = load(db, clock, session_id, path)
    assert summary.accepted == 6
    return session_id


@pytest.mark.db
def test_a_run_names_only_the_symbol_that_does_not_exist(db, clock, defaults, three_symbols):
    minute = [(at(h, m), 10, 100) for h in range(9, 16) for m in range(60)]
    day = weekdays(date(2026, 3, 2), date(2026, 8, 4))
    service = Alpaca({"AAPL": minute, "NEW": minute}, {"AAPL": day, "NEW": day}, new_names=["NEW"])
    result = make_analysis(db, alpaca_router(service, clock, SqlBarCache(db)), clock, defaults).execute(three_symbols)
    assert {(r.symbol, r.interval, r.provider) for r in result.provenance} == {(s, i, "Alpaca") for s in ("AAPL", "NEW") for i in Interval}
    missing = [w for w in result.warnings if "UNAVAILABLE" in w]
    assert len(missing) == 2 and all("ZZZZQ" in w and w.endswith("Alpaca SIP: No bars were returned for this range") for w in missing)
    assert len(service.seen) == 4                               # Daily and minutes, each with the names of that day and with those of today


@pytest.mark.db
def test_a_run_without_internet_still_gives_the_results_of_the_fills(db, clock, defaults, three_symbols, no_wait):
    seen = []

    def offline(request):
        seen.append(request)
        raise httpx.ConnectError("no internet")
    router = alpaca_router(offline, clock, SqlBarCache(db), more=[twelve(offline)])
    result = make_analysis(db, router, clock, defaults).execute(three_symbols)
    assert value(result, "total_pnl") == 24 and value(result, "arrival_slippage_bps") is None and not result.provenance
    missing = [w for w in result.warnings if w.startswith("DATA_UNAVAILABLE")]
    assert len(missing) == 6 and all("Alpaca could not be reached" in w for w in missing)
    assert len(seen) == 9 and sum(no_wait) == 12                # Three attempts for each of the three sources, not for each symbol


def test_preparing_does_nothing_without_a_cache_or_a_source_for_many_symbols(clock):
    class Broken:
        def missing(self, source, requests):
            raise RuntimeError("database lost")
    days, service = {date(2026, 8, 4): ["AAPL", "MSFT"]}, Alpaca()
    for router in (alpaca_router(service, clock), alpaca_router(service, clock, Broken()), MarketDataRouter([twelve(good)], clock, Broken()),
                   MarketDataRouter([databento_sources("k")[1], *sources(service)], clock, Broken()), MarketDataRouter([], clock, Broken())):
        router.prepare_minutes(days)
        router.prepare_daily({"AAPL": (date(2026, 8, 3), date(2026, 8, 4)), "MSFT": (date(2026, 8, 3), date(2026, 8, 4))}, 5)
    assert not service.seen


def test_databento_without_internet_gives_a_reason():
    """Its library lets the error of the connection through, which would end the whole run."""
    class Offline:
        @property
        def metadata(self):
            raise ConnectionError("no internet")
    source = databento_sources("k")[1]
    source.__dict__["_client"] = Offline()
    with pytest.raises(DataUnavailable, match="EQUS.MINI could not be reached"):
        source.fetch(BarRequest("AAPL", Interval.MINUTE, at(9), at(10)))


# ---- the offline sample
def write_sample(folder, volume):
    day, minute = "2026-08-04,10,12,9,11", "2026-08-04T13:30:00Z,10,11,10,10.5"
    head = "open,high,low,close" + (",volume" if volume else "")
    (folder / "ABCD_1d.csv").write_text(f"day,{head}\n{day}{',5000' if volume else ''}\n", encoding="utf-8")
    with gzip.open(folder / "ABCD_1m.csv.gz", "wt", encoding="utf-8") as f:
        f.write(f"start_utc,{head}\n{minute}{',70' if volume else ''}\n")


def test_sample_folder_with_a_description(tmp_path):
    write_sample(tmp_path, volume=True)
    about = {"dataset": "demo-2026", "coverage": "Prices for the demo", "volume": True, "daily_adjustment": "splits"}
    (tmp_path / "about.json").write_text(json.dumps(about), encoding="utf-8")
    day = BarRequest("ABCD", Interval.DAILY, at_utc(2026, 8, 4), at_utc(2026, 8, 5))
    for request, volume, adjustment in ((day, 5000, "splits"), (minutes(date(2026, 8, 4), "ABCD"), 70, "none")):
        r = SampleFileSource(tmp_path).fetch(request)
        assert (r.provider, r.dataset, r.coverage_label, r.warnings, r.adjustment_mode) == ("Offline sample", "demo-2026", "Prices for the demo", (), adjustment)
        assert r.display_allowed and [b.volume for b in r.bars] == [volume]


def test_sample_folder_without_a_description(tmp_path):
    """The first sample: five columns, no volume, and its own name and text."""
    write_sample(tmp_path, volume=False)
    r = SampleFileSource(tmp_path).fetch(minutes(date(2026, 8, 4), "ABCD"))
    assert r.bars and (r.dataset, r.warnings, r.adjustment_mode) == ("kaggle-yug201", ("NO_VOLUME",), "none") and "Kaggle" in r.coverage_label
    assert all(b.volume is None for b in r.bars)
    assert SampleFileSource(tmp_path).unsuitable(minutes(date(2026, 8, 4), "XYZ")) == "The stored prices do not include XYZ"


def test_the_days_of_one_file_are_stored_together(db, clock, monkeypatch):
    """Storing each day on its own took more than half of the first run with the demo files."""
    cache, saved = SqlBarCache(db), []
    monkeypatch.setattr(cache, "save", lambda results, save=cache.save: (saved.append([r.symbol for r in results]), save(results)))
    router = MarketDataRouter([SampleFileSource(FIXTURES / "samples" / "market")], clock, cache)
    days, closed = [date(2025, 1, 6), date(2025, 1, 7), date(2025, 1, 8)], date(2025, 1, 9)          # The last one was a day of mourning without trading
    router.prepare_minutes({day: ["AAPL", "MSFT", "XYZ"] for day in (*days, closed)})
    assert sorted(saved) == [["AAPL"] * 3, ["MSFT"] * 3]
    alone = SampleFileSource(FIXTURES / "samples" / "market")
    for day in days:
        r = router.minute_day("AAPL", day)
        assert r.bars == alone.fetch(router._day("AAPL", day)).bars and len(r.bars) > 300 and r.reference_id
    assert len(saved) == 2                                                                              # They came from the database
    with pytest.raises(DataUnavailable):
        router.minute_day("AAPL", closed)


def test_a_sample_file_gives_exactly_the_bars_of_the_request(tmp_path):
    starts = [at(19, 59, 3), at(20, 0, 3), at(9, 30), at(19, 59), at(20)]
    rows = "".join(f"{x.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ},1,1,1,1\n" for x in reversed(starts))         # The order of the lines does not matter
    with gzip.open(tmp_path / "ABCD_1m.csv.gz", "wt", encoding="utf-8") as f:
        f.write("start_utc,open,high,low,close\n" + rows)
    assert [b.start for b in SampleFileSource(tmp_path).fetch(minutes(date(2026, 8, 4), "ABCD")).bars] == starts[1:4]
