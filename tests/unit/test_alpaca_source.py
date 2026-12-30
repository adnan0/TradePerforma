import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from alpaca_service import NOW, NY, Alpaca, at, daily, day, minutes, sources, weekdays

from trade_performer.application.errors import DataUnavailable
from trade_performer.application.ports.market_data import BarRequest, Interval
from trade_performer.infrastructure.market_data.sources import ProviderDown

TUESDAY, TODAY = date(2026, 8, 4), date(2026, 8, 5)


@pytest.fixture
def slept(monkeypatch):
    waits = []
    monkeypatch.setattr("trade_performer.infrastructure.market_data.sources.time.sleep", waits.append)
    return waits


def test_a_day_of_minutes_is_raw_and_starts_at_20_the_evening_before():
    service = Alpaca({"AAPL": [(at(19, 59, 3), 9, 5), (at(20, 0, 3), 10.25, 7), (at(9, 30), 11, 100), (at(19, 59), 12, 3), (at(20), 13, 5)]})
    result = sources(service)[1].fetch(minutes(TUESDAY))
    assert [(b.start, b.close, b.volume) for b in result.bars] == [(at(20, 0, 3), Decimal("10.25"), 7), (at(9, 30), 11, 100), (at(19, 59), 12, 3)]
    assert (result.provider, result.dataset, result.adjustment_mode, result.display_allowed, result.warnings) == ("Alpaca", "SIP", "none", True, ())
    assert result.requested_end == minutes(TUESDAY).end
    q, request = service.seen[0]
    assert (q["timeframe"], q["adjustment"], q["feed"], q["asof"], q["limit"]) == ("1Min", "raw", "sip", "2026-08-04", "10000")
    assert "secret-key" not in str(request.url) and "public-id" not in str(request.url) and request.headers["APCA-API-SECRET-KEY"] == "secret-key"


@pytest.mark.parametrize(("first", "hour"), [((2026, 7, 1), 4), ((2026, 1, 5), 5)])         # New York is 4 hours behind UTC in summer and 5 in winter
def test_daily_bars_get_the_date_of_new_york(first, hour):
    start = day(*first)
    service = Alpaca({"AAPL": [(start + timedelta(days=i, hours=hour), 10 + i, 100) for i in range(-1, 4)]})
    result = sources(service)[0].fetch(daily(start, start + timedelta(days=2)))
    assert [(b.start, b.close) for b in result.bars] == [(start, 10), (start + timedelta(days=1), 11)]
    q = service.seen[0][0]
    assert result.adjustment_mode == "splits" and (q["timeframe"], q["adjustment"]) == ("1Day", "split")


def test_the_change_to_winter_time_loses_no_day():
    starts = datetime(2025, 10, 31, 4, tzinfo=UTC), datetime(2025, 11, 3, 5, tzinfo=UTC), datetime(2025, 11, 4, 5, tzinfo=UTC)
    result = sources(Alpaca({"AAPL": [(x, 1, 1) for x in starts]}))[0].fetch(daily(day(2025, 10, 31), day(2025, 11, 4)))
    assert [f"{b.start:%m-%d}" for b in result.bars] == ["10-31", "11-03"]


def test_pages_are_put_together():
    bars = {s: [(at(9, 30) + timedelta(minutes=i), price + i, 10) for i in range(5)] for s, price in (("AAPL", 100), ("BRK.B", 500))}
    service = Alpaca(bars, page=3)
    got = {r.symbol: [int(b.close) for b in r.bars] for r in sources(service)[1].fetch_many([minutes(TUESDAY, s) for s in bars])}
    assert got == {"AAPL": [100, 101, 102, 103, 104], "BRK.B": [500, 501, 502, 503, 504]}
    assert [q.get("page_token") for q, _ in service.seen] == [None, "3", "6", "9"] and service.seen[0][0]["symbols"] == "AAPL,BRK.B"


def test_the_last_15_minutes_are_never_asked_for():
    service = Alpaca({"AAPL": [(at(13, m, 5), 10, 1) for m in range(60)]})
    result = sources(service)[1].fetch(minutes(TODAY))
    assert datetime.fromisoformat(service.seen[0][0]["end"]) == at(13, 43, 5)               # The minute from 13:43 to 13:44 was over 16 minutes ago
    assert result.bars[-1].start == at(13, 43, 5) and result.requested_end == at(13, 44, 5) and "was not over" in result.warnings[0]


def test_nothing_left_is_said_without_a_request():
    service = Alpaca()
    day_source, minute = sources(service)
    with pytest.raises(DataUnavailable, match="15 minutes ago"):
        minute.fetch(BarRequest("AAPL", Interval.MINUTE, NOW - timedelta(minutes=10), NOW))
    with pytest.raises(DataUnavailable, match="after the end of the day"):
        day_source.fetch(daily(day(2026, 8, 5), day(2026, 8, 6)))
    assert not service.seen


@pytest.mark.parametrize(("now", "last"), [(at(20, 15, 5), 4), (at(20, 16, 5), 5)])         # The day ends at 20:00, and the plan is 16 minutes behind
def test_a_daily_bar_counts_only_when_its_day_is_over(now, last):
    service = Alpaca({"AAPL": [(day(2026, 8, d, NY), d, 1) for d in (3, 4, 5)]})
    result = sources(service, now.astimezone(UTC))[0].fetch(daily(day(2026, 8, 3), day(2026, 8, 7)))
    assert [b.start.day for b in result.bars] == list(range(3, last + 1)) and result.requested_end == day(2026, 8, last + 1)
    assert datetime.fromisoformat(service.seen[0][0]["end"]) == day(2026, 8, last, NY)      # Not as a date alone: that is refused for today


def test_days_without_a_trade_are_left_out():
    """Alpaca repeats the last price on such days, with the volume 0."""
    service = Alpaca({"QUIET": [(day(2026, 8, 3, NY), 5, 12), (day(2026, 8, 4, NY), 5, 0)]})
    assert [b.start.day for b in sources(service)[0].fetch(daily(day(2026, 8, 3), day(2026, 8, 5), "QUIET")).bars] == [3]


def test_a_renamed_stock_is_found_under_both_names():
    """The question names the day of the trade, so the old symbol works. A broker that wrote the symbol of today gets a second question."""
    service = Alpaca({s: [(at(9, 30), 10, 1)] for s in ("OLD", "NEW")}, new_names=["NEW"])
    source = sources(service)[1]
    assert source.fetch(minutes(TUESDAY, "OLD")).bars and len(service.seen) == 1
    assert source.fetch(minutes(TUESDAY, "NEW")).bars and [q.get("asof") for q, _ in service.seen[1:]] == ["2026-08-04", None]


def test_what_the_source_does_not_serve():
    day_source, minute = sources(Alpaca())
    ok = minutes(TUESDAY, "BRK.B")
    assert minute.unsuitable(ok) is None and day_source.unsuitable(ok) and minute.unsuitable(daily(day(2026, 8, 3), day(2026, 8, 4)))
    assert "2016" in minute.unsuitable(minutes(date(2015, 12, 31))) and minute.unsuitable(minutes(date(2016, 1, 4))) is None
    for symbol in ("BRK/B", "BRK B", "BRK-B", "BAC$L", "TGE+", "", "A,B", ".B"):            # One of these would spoil the request for all the others
        assert minute.unsuitable(minutes(TUESDAY, symbol)), symbol


def timer():
    """A clock that only moves when somebody waits."""
    now, waits = [1000.0], []

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds
    return {"clock": lambda: now[0], "sleep": sleep}, waits


@pytest.mark.parametrize(("status", "code", "down"), [
    (400, "UNKNOWN_SYMBOL", False), (403, "NOT_ENTITLED", False), (401, "NOT_ENTITLED", True), (429, "RATE_LIMITED", True),
    (503, "DATA_UNAVAILABLE", True)])
def test_errors_have_a_code_and_no_key(status, code, down, slept):
    tries, service = 3 if status in (429, 503) else 1, Alpaca(errors=[httpx.Response(status, text="<html>secret-key</html>")] * 3)
    with pytest.raises(DataUnavailable) as e:
        sources(service, **timer()[0])[1].fetch(minutes(TUESDAY))
    assert e.value.code == code and isinstance(e.value, ProviderDown) is down and len(service.seen) == tries and len(slept) == tries - 1
    assert "Alpaca" in e.value.message and "secret" not in e.value.message


@pytest.mark.parametrize("answer", [httpx.ConnectError("no internet"), httpx.Response(200, text="<html>Hotel login</html>")])
def test_no_connection(answer, slept):
    with pytest.raises(ProviderDown, match="could not be reached"):
        sources(Alpaca(errors=[answer] * 3))[1].fetch(minutes(TUESDAY))


def test_a_short_problem_is_tried_again(slept):
    service = Alpaca({"AAPL": [(at(9, 30), 10, 1)]}, errors=[httpx.ConnectError("lost"), httpx.Response(502)])
    assert sources(service)[1].fetch(minutes(TUESDAY)).bars and slept == [1, 3]


def test_at_most_180_requests_in_a_minute_for_both_sources_together():
    timing, waits = timer()
    day_source, minute = sources(Alpaca({"AAPL": [(at(9, 30), 10, 1), (day(2026, 8, 4, NY), 10, 1)]}), **timing)
    for _ in range(90):
        minute.fetch(minutes(TUESDAY)), day_source.fetch(daily(day(2026, 8, 4), day(2026, 8, 5)))
    assert waits == []
    minute.fetch(minutes(TUESDAY))
    assert waits == [60]


@pytest.mark.parametrize(("headers", "wait"), [
    ({"Retry-After": "7"}, 7), ({"X-RateLimit-Reset": str(int(NOW.timestamp()) + 25)}, 25), ({"X-RateLimit-Reset": "99999999999"}, 60),
    ({"Retry-After": "0"}, 1), ({}, 10)])
def test_too_many_requests_waits_as_long_as_the_answer_says(headers, wait, slept):
    timing, waits = timer()
    service = Alpaca({"AAPL": [(at(9, 30), 10, 1)]}, errors=[httpx.Response(429, headers=headers)])
    assert sources(service, **timing)[1].fetch(minutes(TUESDAY)).bars and waits == [pytest.approx(wait, abs=1)] and len(service.seen) == 2


def test_an_empty_day_is_asked_once_and_again_after_a_while():
    timing, _ = timer()
    service = Alpaca()
    source, request = sources(service, **timing)[1], minutes(TUESDAY, "QUIET")
    assert source.fetch(request).bars == [] and source.fetch(request).bars == [] and source.batches([request]) == []
    assert len(service.seen) == 2                               # With the symbol of that day, and with the symbol of today
    timing["sleep"](source.REMEMBER)
    source.fetch(request)
    assert len(service.seen) == 4
    for _ in range(2):                                          # The first trade of today may still come
        source.fetch(minutes(TODAY, "QUIET"))
    assert len(service.seen) == 8


def test_groups_are_one_day_and_about_one_page():
    day_source, minute = sources(Alpaca())
    names = [f"S{i:02d}" for i in range(20)]
    groups = minute.batches([minutes(date(2026, 8, d), s) for s in names for d in (3, 4)])
    assert [(len(g), len({r.start for r in g})) for g in groups] == [(15, 1), (5, 1), (15, 1), (5, 1)] and minute.batches([]) == []
    year = [daily(day(2025, 7, 1) + timedelta(days=i), day(2026, 7, 1), s) for i, s in enumerate(names * 3)]
    assert [len(g) for g in day_source.batches(year)] == [38, 22]           # 38 symbols with 261 weekdays each are just below 10,000 bars


def test_daily_periods_of_different_length_share_one_request():
    first, last = date(2026, 6, 1), date(2026, 7, 31)
    old = {s: weekdays(first, last, price) for s, price in (("SPY", 500), ("AAPL", 10), ("MSFT", 20))}
    service = Alpaca(old | {"NEW": weekdays(date(2026, 7, 1), last)})
    source = sources(service)[0]
    a, m, new = (daily(day(2026, 6, 1), day(2026, 7, 11)), *(daily(day(2026, 6, 15), day(2026, 7, 25), s) for s in ("MSFT", "NEW")))
    got = {r.symbol: r for r in source.fetch_many([a, m, new])}
    q = service.seen[0][0]
    assert len(service.seen) == 1 and (q["asof"], q["symbols"]) == ("-", "AAPL,MSFT,NEW,SPY")
    assert set(got) == {"AAPL", "MSFT"}                         # Days of NEW are missing. New or renamed? Only a question of its own can tell
    assert (got["MSFT"].requested_start, got["MSFT"].requested_end) == (m.start, m.end)
    for r in (a, m):
        assert [(b.start, b.close) for b in got[r.symbol].bars] == [(b.start, b.close) for b in source.fetch(r).bars]
    assert len(source.fetch(new).bars) == 18                    # All weekdays from 1 to 24 July


def test_prices_keep_every_digit():
    bar = {"t": "2026-08-04T13:30:00Z", "o": 0.1, "h": 1, "l": 0.1, "c": 0.3333, "v": 12, "n": 1}
    text = json.dumps({"bars": {"AAPL": [bar]}, "next_page_token": None})
    got = sources(lambda request: httpx.Response(200, text=text))[1].fetch(minutes(TUESDAY)).bars[0]
    assert (got.open, got.high, got.close, got.volume) == (Decimal("0.1"), 1, Decimal("0.3333"), 12)
    assert all(isinstance(x, Decimal) for x in (got.high, got.volume))
