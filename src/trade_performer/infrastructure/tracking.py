"""Record of experiments with MLflow. Optional: the app does not need it (install requirements-mlops.lock).

Everything is kept in .local/mlflow on this computer. MLflow's own usage reports are switched off.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from trade_performer.application.errors import AppError
from trade_performer.infrastructure.config.settings import ROOT

FOLDER = ROOT / ".local" / "mlflow"
CODE = ("src", "scripts", "tests", "config", "requirements.lock", "requirements-mlops.lock")


def store_uri(folder: Path = FOLDER) -> str:
    return f"sqlite:///{(folder / 'mlflow.db').as_posix()}"


def open_tracking(experiment: str, folder: Path = FOLDER):
    """The mlflow module, ready to record runs of this experiment."""
    os.environ["MLFLOW_DISABLE_TELEMETRY"] = "true"         # Read when mlflow is imported
    try:
        import mlflow
    except ModuleNotFoundError as exc:
        if exc.name != "mlflow":
            raise
        raise AppError("MLflow is not installed. Run: python -m pip install -r requirements-mlops.lock", "MLFLOW_MISSING") from exc
    folder.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(store_uri(folder))
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(experiment, artifact_location=(folder / "artifacts" / experiment).as_uri())
    mlflow.set_experiment(experiment)
    return mlflow


def code_version(root: Path = ROOT) -> dict[str, str]:
    """The Git commit, and whether the code had changes that are not in it."""
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()
    try:
        return {"git_commit": git("rev-parse", "HEAD"), "uncommitted_changes": str(bool(git("status", "--porcelain", "--", *CODE))).lower()}
    except (OSError, subprocess.CalledProcessError):
        return {"git_commit": "unknown", "uncommitted_changes": "unknown"}
