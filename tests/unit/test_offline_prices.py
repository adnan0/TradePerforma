"""The offline prices in one file: how the app reads it, and how scripts/prepare_sample_market_data.py makes it. And the invented prices of the tests."""
import gzip
import importlib.util
import json
import os
import sys
import time
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pandas as pd
import pytest

from trade_performer.application.ports.market_data import BarRequest, Interval
from trade_performer.bootstrap import make_router
from trade_performer.infrastructure.config.settings import ROOT, Settings
from trade_performer.infrastructure.market_data.sources import PACK, SampleFileSource

DAY = datetime(2026, 8, 4, tzinfo=UTC)
WEEK = BarRequest("BRK.B", Interval.DAILY, DAY - timedelta(days=3), DAY + timedelta(days=3))
MORNING = BarRequest("BRK.B", Interval.MINUTE, DAY, DAY + timedelta(days=1))


def write_pack(folder, close="10.5", **about):
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / PACK, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("BRK.B_1d.csv", f"day,open,high,low,close,volume\n2026-08-04,10,12,9,{close},5000\n2026-08-03,10,12,9,11,\n")
        z.writestr("BRK.B_1m.csv", "start_utc,open,high,low,close,volume\n2026-08-04T13:30:00Z,10,11,10,10.5,70\n")
        z.writestr("about.json", json.dumps({"dataset": "demo", "coverage": "Prices for the demo", "daily_adjustment": "splits"} | about))


def test_the_app_reads_the_prices_from_one_file(tmp_path):
    write_pack(tmp_path)
    source = SampleFileSource(tmp_path)
    days, morning = source.fetch(WEEK), source.fetch(MORNING)
    assert [(b.start.day, b.close, b.volume) for b in days.bars] == [(3, 11, None), (4, Decimal("10.5"), 5000)] and days.warnings == ("NO_VOLUME",)
    assert [(b.start, b.high, b.volume) for b in morning.bars] == [(datetime(2026, 8, 4, 13, 30, tzinfo=UTC), 11, 70)]
    assert (days.dataset, days.coverage_label, days.adjustment_mode, morning.adjustment_mode) == ("demo", "Prices for the demo", "splits", "none")
    assert source.has_prices and source.unsuitable(WEEK) is None and source.unsuitable(BarRequest("XYZ", Interval.DAILY, DAY, DAY)) == "The stored prices do not include XYZ"


def test_a_new_file_can_take_the_place_of_the_old_one_while_the_app_is_running(tmp_path):
    """Windows does not replace a file that a program holds open. The running app keeps its prices until it is started again."""
    write_pack(tmp_path / "app")
    write_pack(tmp_path / "new", close="20", dataset="newer")
    running = SampleFileSource(tmp_path / "app")
    assert running.fetch(WEEK).bars[-1].close == Decimal("10.5")
    (tmp_path / "new" / PACK).replace(tmp_path / "app" / PACK)
    assert running.fetch(MORNING).bars and running.fetch(WEEK).bars[-1].close == Decimal("10.5")
    started_again = SampleFileSource(tmp_path / "app").fetch(WEEK)
    assert (started_again.bars[-1].close, started_again.dataset) == (20, "newer")


@pytest.mark.parametrize("content", [None, b"", b"PK\x03\x04 only the first part of the file"])
def test_the_app_starts_without_the_file_and_with_a_damaged_one(tmp_path, content, caplog):
    """Git ignores the file, so a new copy of the project does not have it."""
    (tmp_path / ".gitkeep").touch()
    if content is not None:
        (tmp_path / PACK).write_bytes(content)
    for folder in (tmp_path, tmp_path / "no-such-folder"):
        router = make_router(Settings(_env_file=None, database_url="postgresql://u:p@h/d", market_sample_dir=folder), None, None)
        assert router.sources == [] and "prepare_sample_market_data.py" in caplog.text
    assert ("cannot be read" in caplog.text) is (content is not None)


# ---- the script
@pytest.fixture
def script(tmp_path, monkeypatch):
    """The script with two invented demo stocks. NEWCO is listed on the day of its trade. `Kaggle` answers with invented prices."""
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("prepare_sample_market_data", ROOT / "scripts" / "prepare_sample_market_data.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.asked, module.price = [], 100

    def download(url):
        module.asked.append(url)
        *_, step, name = url.replace("%2F", "/").split("/")
        old, day = name == "OLDCO.csv", "2026-11-19"
        if step == "1d":
            at = pd.bdate_range("2026-01-02" if old else day, "2026-12-31", tz="UTC")
        else:
            at = pd.date_range(f"{day} 14:30", f"{day} 20:59", freq=f"{step[:-1]}min", tz="UTC")
        rows = pd.DataFrame({"Datetime": at, "Open": module.price, "High": module.price + 1, "Low": module.price - 1, "Close": module.price, "Volume": 1000})
        return rows.to_csv(index=False).encode()
    monkeypatch.setattr(module, "_download", download)
    monkeypatch.setattr(module, "demo_days", lambda: {"OLDCO": {date(2026, 11, 19)}, "NEWCO": {date(2026, 11, 19)}})
    monkeypatch.setattr(module, "OUT", tmp_path)
    monkeypatch.setattr(module, "FILES", tmp_path / "downloads")
    monkeypatch.setattr(sys, "argv", ["prepare_sample_market_data.py"])
    return module


def test_the_script_makes_one_file_for_the_days_of_the_demo_trades(script, tmp_path):
    script.main()
    source = SampleFileSource(tmp_path / "market")
    assert [f.name for f in (tmp_path / "market").iterdir()] == [PACK] and source.dataset == f"kaggle-benjaminpo-{datetime.now(UTC):%Y-%m-%d}"
    old, new = (source.stored(x, Interval.DAILY) for x in ("OLDCO", "NEWCO"))
    assert old[-1].start.date() == new[0].start.date() == date(2026, 11, 19) and len(new) == 1       # Up to the last demo trade
    assert sum(b.start.date() < date(2026, 11, 19) for b in old) > 120                               # And enough days before the first one
    assert len(source.stored("OLDCO", Interval.MINUTE)) == 390 and len(script.asked) == 8


@pytest.mark.parametrize("days, loaded", [(0, 1), (2, 8)])
def test_the_next_run_brings_new_prices_and_a_failed_one_changes_nothing(script, tmp_path, monkeypatch, days, loaded):
    script.main()
    assert not (tmp_path / "downloads").exists()                                                      # Otherwise the next run would use the old prices again
    works, script.price = script._download, 200

    def fails(url):
        if "OLDCO" in url and "5m" in url:                                                            # The last one
            raise SystemExit("Kaggle does not answer")
        return works(url)
    monkeypatch.setattr(script, "_download", fails)
    with pytest.raises(SystemExit):
        script.main()
    assert SampleFileSource(tmp_path / "market").stored("OLDCO", Interval.DAILY)[-1].close == 100     # The old file is still complete
    monkeypatch.setattr(script, "_download", works)
    script.asked.clear()
    os.utime(tmp_path / "downloads", 2 * (time.time() - days * 86400,))
    script.main()
    assert SampleFileSource(tmp_path / "market").stored("OLDCO", Interval.DAILY)[-1].close == 200
    assert len(script.asked) == loaded                                                                # On the same day the other seven are used, later they are out of date


def test_a_file_with_fewer_days_does_not_replace_a_good_one(script, tmp_path, monkeypatch, capsys):
    """Git does not have the file, so it can be the only copy. Kaggle may drop old days."""
    script.main()
    works = script._download
    monkeypatch.setattr(script, "_download", lambda url: works(url) if "1d" in url or "NEWCO" in url else works(url).replace(b"2026-11-19", b"2026-11-20"))
    with pytest.raises(SystemExit, match="The old file stays"):
        script.main()
    assert "no prices during the day for 1 of 2 days of a stock, for example OLDCO on 2026-11-19" in capsys.readouterr().out
    assert [f.name for f in (tmp_path / "market").iterdir()] == [PACK] and len(SampleFileSource(tmp_path / "market").stored("OLDCO", Interval.MINUTE)) == 390
    (tmp_path / "market" / PACK).unlink()                                                             # Then the new one is taken with its gap
    script.main()
    source = SampleFileSource(tmp_path / "market")
    assert source.stored("OLDCO", Interval.MINUTE) == [] and source.stored("OLDCO", Interval.DAILY) and source.stored("NEWCO", Interval.MINUTE)


def test_downloads_in_an_own_folder_stay(script, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prepare_sample_market_data.py", "--files", str(tmp_path / "mine")])
    script.main()
    assert len(list((tmp_path / "mine").rglob("*.csv"))) == 8
    script.main()
    assert len(script.asked) == 8


def test_the_prices_of_the_tests_are_the_invented_ones(tmp_path):
    """They are in Git, so real prices must never take their place."""
    spec = importlib.util.spec_from_file_location("make_test_prices", ROOT / "scripts" / "make_test_prices.py")
    script = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = script                                                                     # Its data classes look themselves up there
    try:
        spec.loader.exec_module(script)
        script.make(tmp_path)
    finally:
        del sys.modules[spec.name]
    stored = script.SAMPLES / "market"

    def text(file):
        return (gzip.decompress(file.read_bytes()).decode() if file.suffix == ".gz" else file.read_text(encoding="utf-8")).splitlines()
    assert {f.name for f in stored.iterdir()} == {f.name for f in tmp_path.iterdir()} and len(list(tmp_path.iterdir())) == 7
    assert all(text(stored / f.name) == text(f) for f in tmp_path.iterdir())
