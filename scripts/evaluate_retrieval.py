"""Check retrieval against tests/evaluation/retrieval_questions.yaml and suggest MIN_SIMILARITY.

With --track NAME the scores are also recorded in MLflow, so that search models can be compared (needs requirements-mlops.lock).
"""
import argparse
import hashlib
import sys
import time
from statistics import median

import yaml

from trade_performer.application.use_cases.research import TOP_K
from trade_performer.bootstrap import make_research
from trade_performer.infrastructure.config.settings import ROOT, get_settings
from trade_performer.infrastructure.llm.embeddings import make_embedder
from trade_performer.infrastructure.persistence.database import Database

QUESTIONS = ROOT / "tests" / "evaluation" / "retrieval_questions.yaml"
EXPERIMENT = "paper-search"


def evaluate(research, questions: list[dict]) -> tuple[dict[str, float], list[dict]]:
    """Scores for the whole set, and one row per question. `rank` is the place of the first passage from the right paper, or None."""
    rows = []
    for item in questions:
        started = time.perf_counter()
        found = research.search(item["q"])
        elapsed = (time.perf_counter() - started) * 1000
        off_topic = item["expect"] == "none"
        right = [(i, e.similarity) for i, e in enumerate(found, 1) if not off_topic and item["expect"].lower() in e.title.lower()]
        rows.append({"question": item["q"], "expect": item["expect"], "rank": right[0][0] if right else None,
                     "similarity": max((s for _, s in right), default=None), "top_title": found[0].title if found else None,
                     "top_similarity": found[0].similarity if found else 0.0, "ms": round(elapsed, 1)})
    answered = [r for r in rows if r["expect"] != "none"]
    ranks = [r["rank"] for r in answered if r["rank"]]
    return {
        "right_paper_first": ranks.count(1) / len(answered),
        f"right_paper_in_{TOP_K}": len(ranks) / len(answered),
        "mean_reciprocal_rank": sum(1 / r for r in ranks) / len(answered),
        "lowest_right_similarity": min((r["similarity"] for r in answered if r["rank"]), default=0.0),
        "highest_off_topic_similarity": max((r["top_similarity"] for r in rows if r["expect"] == "none"), default=0.0),
        "median_search_ms": median(r["ms"] for r in rows),
    }, rows


def track(name: str, research, embedder, app_min_similarity: float, metrics: dict[str, float], rows: list[dict]) -> str:
    from trade_performer.infrastructure.tracking import code_version, open_tracking
    ready = sorted(d.file_hash for d in research.documents() if d.status == "READY")
    params = {**research.index.manifest(), "embedding_revision": getattr(embedder, "revision", "hosted"), "top_k": TOP_K, "papers": len(ready),
              "papers_sha256": hashlib.sha256("".join(ready).encode()).hexdigest()[:16], "app_min_similarity": app_min_similarity,
              "questions": len(rows), "questions_sha256": hashlib.sha256(QUESTIONS.read_text(encoding="utf-8").encode()).hexdigest()[:16]}
    mlflow = open_tracking(EXPERIMENT)
    with mlflow.start_run(run_name=name, tags=code_version()) as run:
        mlflow.log_params(params)
        mlflow.log_metrics(metrics)
        mlflow.log_dict({"questions": rows}, "questions.json")
    return run.info.run_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Does search find the right paper?")
    parser.add_argument("--track", metavar="NAME", help="record the scores in MLflow under this name")
    name = parser.parse_args(argv).track
    s = get_settings()
    embedder = make_embedder(s)
    research = make_research(Database(s.database_url.get_secret_value()), embedder, s.path(s.faiss_index_path))
    if not research.index_is_current():
        print("The search index does not match the library or the model. Run scripts/ingest_research.py first.")
        return 1
    embedder.query("warm up")                               # Loads the model, so that the first question is not timed as slow
    metrics, rows = evaluate(research, yaml.safe_load(QUESTIONS.read_text(encoding="utf-8")))
    for r in rows:
        place, score = ("none", r["top_similarity"]) if r["expect"] == "none" else (f"rank {r['rank'] or '-'}", r["similarity"] or 0.0)
        print(f"  {place:<11} {score:.3f}  {r['question']}")
    answered = sum(r["expect"] != "none" for r in rows)
    print(f"Right paper first: {metrics['right_paper_first'] * answered:.0f}/{answered}. "
          f"Right paper in the first six: {metrics[f'right_paper_in_{TOP_K}'] * answered:.0f}/{answered}. "
          f"Mean reciprocal rank: {metrics['mean_reciprocal_rank']:.3f}.")
    print(f"Lowest score of a right answer that was found: {metrics['lowest_right_similarity']:.3f}. "
          f"Highest score of an off-topic question: {metrics['highest_off_topic_similarity']:.3f}.")
    if name:
        print(f"Recorded in MLflow as '{name}' (run {track(name, research, embedder, s.min_similarity, metrics, rows)}). "
              "To see it: python scripts/mlflow_ui.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
