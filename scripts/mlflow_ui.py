"""Open the MLflow dashboard with the recorded runs. It can be reached from this computer only. Stop it with Ctrl+C.

Usage: python scripts/mlflow_ui.py [port]
"""
import os
import subprocess
import sys

from trade_performer.infrastructure.tracking import FOLDER, store_uri


def main(port: str) -> int:
    if not (FOLDER / "mlflow.db").exists():
        print("There are no recorded runs yet. Run: python scripts/evaluate_retrieval.py --track baseline")
        return 1
    print(f"Dashboard: http://127.0.0.1:{port}", flush=True)
    try:
        return subprocess.run([sys.executable, "-m", "mlflow", "server", "--backend-store-uri", store_uri(), "--host", "127.0.0.1", "--port", port,
                               "--workers", "1"], env={**os.environ, "MLFLOW_DISABLE_TELEMETRY": "true"}).returncode
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "5000"))
