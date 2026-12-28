"""The search scores must be right before they are used to choose a model, and recording them must stay on this computer."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from trade_performer.application.errors import AppError
from trade_performer.infrastructure import tracking

SCRIPT = Path(__file__).parents[2] / "scripts" / "evaluate_retrieval.py"
spec = importlib.util.spec_from_file_location("evaluate_retrieval", SCRIPT)
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

FOUND = {"first": [("Paper A", 0.9), ("Paper B", 0.8)], "third": [("Paper B", 0.8), ("Paper B", 0.75), ("Paper A", 0.7)], "missed": [("Paper B", 0.8)],
         "nothing": [], "off topic": [("Paper B", 0.4)]}
QUESTIONS = [{"q": q, "expect": "none" if q == "off topic" else "paper a"} for q in FOUND]


class Search:
    def search(self, question):
        return [SimpleNamespace(title=t, similarity=s) for t, s in FOUND[question]]


def test_scores():
    metrics, rows = ev.evaluate(Search(), QUESTIONS)
    assert [r["rank"] for r in rows] == [1, 3, None, None, None]
    assert metrics["right_paper_first"] == 1 / 4 and metrics["right_paper_in_6"] == 2 / 4
    assert metrics["mean_reciprocal_rank"] == pytest.approx((1 + 1 / 3) / 4)
    assert metrics["lowest_right_similarity"] == 0.7 and metrics["highest_off_topic_similarity"] == 0.4


def test_missing_mlflow_is_explained(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "mlflow", None)
    with pytest.raises(AppError, match="requirements-mlops.lock"):
        tracking.open_tracking("x", tmp_path / "store")
    assert not (tmp_path / "store").exists()


def test_code_version_without_git(tmp_path):
    assert tracking.code_version(tmp_path / "missing")["git_commit"] == "unknown"


def test_run_is_recorded_on_this_computer_only(monkeypatch, tmp_path):
    pytest.importorskip("mlflow")
    monkeypatch.delenv("MLFLOW_DISABLE_TELEMETRY", raising=False)
    real = tracking.open_tracking
    monkeypatch.setattr(tracking, "open_tracking", lambda name: real(name, tmp_path))
    metrics, rows = ev.evaluate(Search(), QUESTIONS)
    research = SimpleNamespace(index=SimpleNamespace(manifest=lambda: {"embedding_model": "test:words"}),
                               documents=lambda: [SimpleNamespace(status="READY", file_hash="a"), SimpleNamespace(status="FAILED", file_hash="b")])
    run_id = ev.track("trial", research, SimpleNamespace(revision="abc"), 0.7, metrics, rows)

    import mlflow
    from mlflow.telemetry.utils import is_telemetry_disabled
    run = mlflow.get_run(run_id)
    assert run.data.metrics == pytest.approx(metrics)
    assert run.data.params["embedding_model"] == "test:words" and run.data.params["embedding_revision"] == "abc" and run.data.params["papers"] == "1"
    assert run.info.artifact_uri.startswith(tmp_path.as_uri()) and (tmp_path / "mlflow.db").exists()
    [saved] = tmp_path.rglob("questions.json")
    assert [r["rank"] for r in json.loads(saved.read_text(encoding="utf-8"))["questions"]] == [1, 3, None, None, None]
    assert is_telemetry_disabled()
