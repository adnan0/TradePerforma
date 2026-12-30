"""Settings, secrets, and version rules (T-FND-01, T-FND-03, T-FIX-07, T-MD-04)."""
import re

import pytest
from dotenv import dotenv_values
from helpers import FIXTURES
from pydantic import ValidationError

from trade_performer.application.errors import DataUnavailable
from trade_performer.domain.enums import FixStatus
from trade_performer.infrastructure.config.settings import ROOT, Settings, load_analysis_defaults
from trade_performer.infrastructure.ingestion.fix_parser import SOH, parse_message
from trade_performer.infrastructure.market_data.sources import with_retries

TEXT = {".py", ".md", ".yaml", ".toml", ".ini", ".csv", ".json", ".fix", ".lock", ".example", ".mako"}
SKIP = {".venv", ".local", "__pycache__", ".ruff_cache", ".pytest_cache"}


def test_missing_setting_is_named(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="database_url"):
        Settings(_env_file=None)


def test_offline_switch_ignores_the_provider_keys():
    from trade_performer.bootstrap import make_router
    keys = dict(databento_api_key="x", twelve_data_api_key="x", alpaca_api_key="x", alpaca_secret_key="x", market_sample_dir=FIXTURES / "samples" / "market")
    router = make_router(Settings(_env_file=None, database_url="postgresql://u:p@h/d", market_data_offline=True, **keys), None, None)
    assert [s.provider for s in router.sources] == ["Offline sample"]
    with pytest.raises(DataUnavailable):
        router.latest("AAPL")


def test_prices_come_from_alpaca_first_when_both_of_its_keys_are_there():
    from trade_performer.bootstrap import make_router

    def providers(**keys):
        settings = Settings(_env_file=None, database_url="postgresql://u:p@h/d", market_sample_dir=FIXTURES / "samples" / "market", databento_api_key="x",
                            twelve_data_api_key="x", **keys)
        return list(dict.fromkeys(s.provider for s in make_router(settings, None, None).sources))
    assert providers(alpaca_api_key="x", alpaca_secret_key="x") == ["Alpaca", "Databento", "Twelve Data", "Offline sample"]
    assert providers(alpaca_api_key="x") == providers() == ["Databento", "Twelve Data", "Offline sample"]


def test_the_folder_of_the_order_cost_model_can_be_changed(monkeypatch):
    def folder():
        return Settings(_env_file=None, database_url="postgresql://u:p@h/d").order_cost_path.as_posix()
    monkeypatch.delenv("ORDER_COST_PATH", raising=False)
    assert folder() == dotenv_values(ROOT / ".env.example")["ORDER_COST_PATH"] == "data/models/order_cost"
    monkeypatch.setenv("ORDER_COST_PATH", "elsewhere/model")
    assert folder() == "elsewhere/model"


def test_secrets_are_hidden_when_settings_are_printed(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "very-secret-value")
    assert "very-secret-value" not in repr(Settings(_env_file=None, database_url="postgresql://u:pw-in-url@h/d")) + str(FIXTURES)
    assert "pw-in-url" not in repr(Settings(_env_file=None, database_url="postgresql://u:pw-in-url@h/d"))


def test_defaults_file_matches_the_code():
    from trade_performer.domain.config import AnalysisConfig
    assert load_analysis_defaults(ROOT / "config" / "analysis_defaults.yaml") == AnalysisConfig()


def test_no_secret_is_stored_in_the_project():
    env = dotenv_values(ROOT / ".env") if (ROOT / ".env").exists() else {}
    known = [v for k, v in env.items() if v and ("KEY" in k or "SECRET" in k)] + [
        m[1] for k, v in env.items() if v and k.endswith("DATABASE_URL") and (m := re.search(r"://[^:]+:([^@]+)@", v))]
    shape = re.compile(r"\b(sk-[A-Za-z0-9_-]{20,}|db-[A-Za-z0-9]{28,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36})\b")
    checked = 0
    for p in ROOT.rglob("*"):
        if p.suffix not in TEXT or SKIP & set(p.relative_to(ROOT).parts) or not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        checked += 1
        assert not shape.search(text) and not any(v in text for v in known), f"{p.relative_to(ROOT)} contains a secret"
    assert checked > 50 and ".env" in (ROOT / ".gitignore").read_text(encoding="utf-8").split()


def fixt(*fields: str) -> str:
    body = "".join(f + SOH for f in fields)
    head = f"8=FIXT.1.1{SOH}9={len(body)}{SOH}{body}"
    return f"{head}10={sum(head.encode()) % 256:03d}{SOH}"


@pytest.mark.parametrize("fields,default,status", [
    (("35=D", "1128=9"), None, FixStatus.VALID), (("35=D",), "9", FixStatus.VALID), (("35=D", "1128=9"), "2", FixStatus.VALID),
    (("35=D",), None, FixStatus.UNSUPPORTED_VERSION), (("35=D", "1128=4"), "9", FixStatus.UNSUPPORTED_VERSION)])
def test_fixt_version_comes_from_the_message_then_the_session(fields, default, status):
    assert parse_message(fixt(*fields, "49=A", "56=B", "34=1", "52=20250106-15:00:00"), 1, default).status is status


def test_temporary_errors_are_tried_three_times():
    calls = []

    def fail(kind):
        calls.append(1)
        raise kind("x")
    for kind, expected in ((TimeoutError, 3), (ValueError, 1)):
        calls.clear()
        with pytest.raises(kind):
            with_retries(lambda k=kind: fail(k), lambda e: isinstance(e, TimeoutError), waits=(0, 0))
        assert len(calls) == expected
