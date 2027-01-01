"""Compare a fine-tuned search model with the current one, and decide whether it may replace it.

Usage: python scripts/compare_search_models.py FOLDER [--track NAME]
FOLDER is the unpacked model from the Colab notebook, for example .local/models/search-v1. The app and its index are not changed.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import yaml

from trade_performer.application.errors import AppError
from trade_performer.application.use_cases.search_training import compare, fingerprint, score_model
from trade_performer.bootstrap import make_research
from trade_performer.infrastructure.config.settings import ROOT, get_settings
from trade_performer.infrastructure.llm.embeddings import LocalEmbedder, make_embedder
from trade_performer.infrastructure.persistence.database import Database
from trade_performer.infrastructure.persistence.library import load_passages

EVALUATION, CACHE = ROOT / "tests" / "evaluation", ROOT / ".local" / "evaluation" / "vectors"


def current_vectors(research, passages) -> np.ndarray:
    """The vectors that the app searches at the moment."""
    if not research.index_is_current():
        raise AppError("The search index does not match the library or the model. Run scripts/ingest_research.py first.", "INDEX_OUTDATED")
    return research.index.vectors([p.vector_id for p in passages])


def passage_vectors(embedder, passages) -> np.ndarray:
    """Calculated once for each model version and library."""
    revision = getattr(embedder, "revision", "")
    path = CACHE / f"{hashlib.sha256(f'{embedder.name}|{revision}|{fingerprint(passages)}'.encode()).hexdigest()[:20]}.npy"
    if not path.exists():
        print(f"Reading {len(passages)} passages with {embedder.name}. This can take a few minutes, but only the first time…", flush=True)
        CACHE.mkdir(parents=True, exist_ok=True)
        np.save(path, embedder.documents([p.text for p in passages]))
    return np.load(path)


def agreement(folder: Path, embedder) -> float:
    """1.0 when this computer gets the same vectors as the notebook did after training."""
    check = json.loads((folder / "check.json").read_text(encoding="utf-8"))
    passages = (embedder.documents(check["texts"]) * np.asarray(check["vectors"], dtype="float32")).sum(axis=1).min()
    return float(min(passages, embedder.query(check["query"]) @ np.asarray(check["query_vector"], dtype="float32")))


def track(name: str, folder: Path, candidate, metrics: dict, result: dict, rows: list[dict]) -> str:
    from trade_performer.infrastructure.tracking import code_version, open_tracking
    report_file = folder / "training_report.json"
    report = json.loads(report_file.read_text(encoding="utf-8")) if report_file.exists() else {}
    mlflow = open_tracking("search-model-comparison")
    with mlflow.start_run(run_name=name, tags={**code_version(), "accepted": str(result["accepted"]).lower()}) as run:
        mlflow.log_params({"model": candidate.name, "model_sha256": candidate.revision, **report.get("settings", {})})
        mlflow.log_metrics({**metrics, "unseen_mrr_change": result["mrr_change"], "resample_support": result["support"]})
        for step, values in enumerate(report.get("validation_by_epoch", [])):
            mlflow.log_metrics(values, step=step)
        mlflow.log_dict(result, "decision.json")
        mlflow.log_dict({"questions": rows}, "questions.json")
        if report:
            mlflow.log_dict(report, "training_report.json")
    return run.info.run_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="May a fine-tuned search model replace the current one?")
    parser.add_argument("folder", type=Path, help="folder with the fine-tuned model")
    parser.add_argument("--track", metavar="NAME", help="record the comparison in MLflow under this name")
    args = parser.parse_args(argv)
    missing = [f for f in ("onnx/model.onnx", "check.json") if not (args.folder / f).exists()]
    if missing:
        print(f"{args.folder} does not contain {' and '.join(missing)}. Unpack the model from the notebook there.")
        return 2
    candidate = LocalEmbedder(str(args.folder.resolve()))
    if (same := agreement(args.folder, candidate)) < 0.999:
        print(f"The model gives other results here than in the notebook (agreement {same:.3f}, needed 0.999). Do not use it.")
        return 2
    s = get_settings()
    db = Database(s.database_url.get_secret_value())
    passages = load_passages(db, ROOT / "data" / "research")
    unseen, split = (yaml.safe_load(p.read_text(encoding="utf-8")) for p in (EVALUATION / "passage_questions.yaml", ROOT / "data" / "training" / "split.yaml"))
    general = yaml.safe_load((EVALUATION / "retrieval_questions.yaml").read_text(encoding="utf-8"))
    if fingerprint([p for p in passages if p.paper in split["test"]]) != unseen["fingerprint"]:
        print("The test papers are not the ones the questions were written for. Run scripts/prepare_training_data.py.")
        return 2
    current = make_embedder(s)
    try:
        stored = current_vectors(make_research(db, current, s.path(s.faiss_index_path)), passages)
    except AppError as e:
        print(e.message)
        return 2
    old = score_model(current, stored, passages, unseen["questions"], general)
    new = score_model(candidate, passage_vectors(candidate, passages), passages, unseen["questions"], general)
    result = compare(old, new)
    print(f"{'':32}{'current':>10}{'new':>10}")
    for key, value in old["metrics"].items():
        print(f"{key:32}{value:10.3f}{new['metrics'][key]:10.3f}")
    low, high = result["interval_95"]
    print(f"Change in unseen_mrr_at_10: {result['mrr_change']:+.3f} (95% interval {low:+.3f} to {high:+.3f}), better in {result['support']:.0%} of resamples.")
    for name, ok in result["conditions"].items():
        print(f"  {'yes' if ok else 'NO ':3} {name}")
    print(f"ACCEPTED. Suggested MIN_SIMILARITY for this model: {result['suggested_min_similarity']}" if result["accepted"] else "NOT ACCEPTED. Keep the current model.")
    if args.track:
        rows = [{**b, "rank_current": a["rank"]} for a, b in zip(old["rows"], new["rows"])]
        print(f"Recorded in MLflow as '{args.track}' (run {track(args.track, args.folder, candidate, new['metrics'], result, rows)}).")
    return 0 if result["accepted"] else 1


if __name__ == "__main__":
    sys.exit(main())
