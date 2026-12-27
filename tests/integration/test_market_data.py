from datetime import UTC, date, datetime

import httpx
import pytest

from trade_performer.application.errors import DataUnavailable
from trade_performer.application.ports.market_data import BarRequest, Interval
from trade_performer.infrastructure.market_data.router import MarketDataRouter
from trade_performer.infrastructure.market_data.sources import TwelveDataSource, databento_sources
from trade_performer.infrastructure.persistence.repository import SqlBarCache


def at(y, m, d):
    return datetime(y, m, d, tzinfo=UTC)


def twelve(handler, **kw):
    return TwelveDataSource("secret", httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.example"), **kw)


def good(request):
    return httpx.Response(200, json={"status": "ok", "values": [
        {"datetime": f"2025-01-{d:02d}", "open": "10", "high": "12", "low": "9", "close": "11", "volume": "100"} for d in (6, 7, 8)]})


DAILY = BarRequest("AAPL", Interval.DAILY, at(2025, 1, 6), at(2025, 1, 8))


def test_routing_dates():
    summary, mini, itch = databento_sources("k")

    def usable(interval, start):
        r = BarRequest("AAPL", interval, start, at(2026, 1, 1))
        return [s.dataset for s in (summary, mini, itch) if s.unsuitable(r) is None]
    assert usable(Interval.DAILY, at(2024, 1, 2)) == ["EQUS.SUMMARY"]
    assert usable(Interval.MINUTE, at(2023, 3, 28)) == ["EQUS.MINI", "XNAS.ITCH"]
    assert usable(Interval.MINUTE, at(2023, 3, 27)) == ["XNAS.ITCH"] and usable(Interval.MINUTE, at(2018, 4, 30)) == []


def test_twelve_data_is_daily_only_hidden_and_keeps_the_key_out_of_the_address():
    seen = []
    source = twelve(lambda r: (seen.append(r), good(r))[1])
    result = source.fetch(DAILY)
    assert [b.start.day for b in result.bars] == [6, 7] and not result.display_allowed and result.adjustment_mode == "splits"
    assert "secret" not in str(seen[0].url) and seen[0].headers["authorization"] == "apikey secret"
    assert source.unsuitable(BarRequest("AAPL", Interval.MINUTE, at(2025, 1, 6), at(2025, 1, 7)))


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
