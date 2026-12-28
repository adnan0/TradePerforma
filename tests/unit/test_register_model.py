"""A search model that was not accepted must never become the model in use."""
import importlib.util
from pathlib import Path

import pytest

from trade_performer.infrastructure import tracking

SCRIPT = Path(__file__).parents[2] / "scripts" / "register_model.py"
spec = importlib.util.spec_from_file_location("register_model", SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


def test_only_an_accepted_model_becomes_the_champion(monkeypatch, tmp_path):
    pytest.importorskip("mlflow")
    mlflow = tracking.open_tracking("search-model-comparison", tmp_path)
    monkeypatch.setattr(script, "open_tracking", lambda name: mlflow)
    for name, accepted in (("good", "true"), ("bad", "false")):
        with mlflow.start_run(run_name=name, tags={"accepted": accepted}):
            pass
    assert script.main(["good", "champion", "https://example.org/good"]) == 0
    assert script.main(["bad", "champion", "https://example.org/bad"]) == 1
    assert script.main(["bad", "challenger", "https://example.org/bad"]) == 0
    champion = mlflow.MlflowClient().get_model_version_by_alias("search-model", "champion")
    assert champion.description == "good"
