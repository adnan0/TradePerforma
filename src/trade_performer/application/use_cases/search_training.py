"""Training and comparing the search model: which passages may be used for training, and when a new model replaces the current one."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml
from sqlalchemy import select

from trade_performer.infrastructure.llm.embeddings import Embedder
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database

from ..errors import AppError

TRAINING_LICENCE = "CC BY 4.0"
NOT_CONTENT = re.compile(r"(?i)\b(acknowledge?ments?|references|bibliography|declaration|data availability|credit author|front matter)\b")
CUTOFF = 10                     # A passage below this place counts as not found
REQUIRED_SUPPORT = 0.95         # Share of resamples in which the candidate must be better


@dataclass(frozen=True, slots=True)
class Passage:
    paper: str
    index: int
    section: str
    page: int
    title: str
    text: str
    vector_id: int | None = None      # Its place in the search index of the app


def load_catalogue(folder: Path) -> dict[str, dict]:
    return {c["file"]: c for c in yaml.safe_load((folder / "catalogue.yaml").read_text(encoding="utf-8"))}


def load_passages(db: Database, folder: Path) -> list[Passage]:
    """Every searchable passage, with the file name of its paper in the catalogue."""
    files = {hashlib.sha256((folder / f).read_bytes()).hexdigest(): f for f in load_catalogue(folder) if (folder / f).exists()}
    c, d = t.ResearchChunk, t.ResearchDocument
    with db.session() as s:
        rows = s.execute(select(d.file_hash, c.chunk_index, c.section, c.page_start, d.title, c.text, c.vector_id).join(d).where(d.status == "READY").order_by(
            d.title, c.chunk_index)).all()
    return [Passage(files.get(h, f"not in catalogue: {h[:12]}"), *rest) for h, *rest in rows]


def check_split(split: dict[str, list[str]], catalogue: dict[str, dict]) -> None:
    """Every paper is in exactly one list, and only papers with the open licence can be learned from."""
    if set(split) != {"train", "validation", "test"}:
        raise AppError("The split needs the lists train, validation, and test.", "INVALID_SPLIT")
    count = Counter(f for files in split.values() for f in files)
    twice, unknown, missing = [f for f, n in count.items() if n > 1], sorted(set(count) - set(catalogue)), sorted(set(catalogue) - set(count))
    if twice or unknown or missing:
        raise AppError(f"The split does not fit the catalogue. Listed twice: {twice}. Not in the catalogue: {unknown}. Not in the split: {missing}.",
                       "INVALID_SPLIT")
    closed = [f for part in ("train", "validation") for f in split[part] if catalogue[f]["licence"] != TRAINING_LICENCE]
    if closed:
        raise AppError(f"Only {TRAINING_LICENCE} papers may be used for training. Not allowed: {closed}.", "LICENCE_NOT_ALLOWED")


def fingerprint(passages: Sequence[Passage]) -> str:
    return hashlib.sha256("\n".join(f"{p.paper}#{p.index}\n{p.text}" for p in sorted(passages, key=lambda p: (p.paper, p.index))).encode()).hexdigest()[:16]


def has_content(p: Passage) -> bool:
    """Leaves out tables, formulas, and formal sections, from which no sensible question can be made."""
    return len(p.text.split()) >= 80 and sum(ch.isdigit() for ch in p.text) / len(p.text) < 0.08 and not NOT_CONTENT.search(p.section)


def score_model(embedder: Embedder, vectors: np.ndarray, passages: Sequence[Passage], unseen: Sequence[dict], general: Sequence[dict]) -> dict:
    """`unseen`: questions with the passages that answer them, from papers no model has learned from. `general`: questions with the title of the right paper."""
    place = {(p.paper, p.index): i for i, p in enumerate(passages)}
    rows = []
    for item in unseen:
        scores = vectors @ embedder.query(item["q"])
        best = max(scores[place[item["paper"], n]] for n in item["passages"])
        rank = int((scores > best).sum()) + 1
        rows.append({"question": item["q"], "paper": item["paper"], "rank": rank, "reciprocal_rank": 1 / rank if rank <= CUTOFF else 0.0})
    papers, right, off_topic = [], [], []
    for item in general:
        scores = vectors @ embedder.query(item["q"])
        top = np.argsort(-scores)[:6]
        if item["expect"] == "none":
            off_topic.append(float(scores[top[0]]))
            continue
        hits = [(n, float(scores[i])) for n, i in enumerate(top, 1) if item["expect"].lower() in passages[i].title.lower()]
        papers.append(hits[0][0] if hits else None)
        right += [max(s for _, s in hits)] if hits else []
    ranks = [r["rank"] for r in rows]
    return {"rows": rows, "metrics": {
        "unseen_mrr_at_10": float(np.mean([r["reciprocal_rank"] for r in rows])),
        "unseen_first": float(np.mean([r == 1 for r in ranks])),
        "unseen_in_6": float(np.mean([r <= 6 for r in ranks])),
        "general_first": float(np.mean([p == 1 for p in papers])),
        "general_in_6": float(np.mean([p is not None for p in papers])),
        "lowest_right_similarity": min(right, default=0.0),
        "highest_off_topic_similarity": max(off_topic, default=0.0)}}


def compare(current: dict, candidate: dict, *, resamples: int = 10_000, seed: int = 42) -> dict:
    """The promotion rule. All three conditions must hold.

    1. The candidate is better on questions about unseen papers, and still is in 95% of the resamples of those questions.
    2. It does not lose a paper in the general questions.
    3. Off-topic questions still score lower than right answers, so that MIN_SIMILARITY can separate them.
    """
    if [r["question"] for r in current["rows"]] != [r["question"] for r in candidate["rows"]]:
        raise AppError("The two models were scored with different questions.", "NOT_COMPARABLE")
    old, new = current["metrics"], candidate["metrics"]
    difference = np.array([b["reciprocal_rank"] - a["reciprocal_rank"] for a, b in zip(current["rows"], candidate["rows"])])
    means = difference[np.random.default_rng(seed).integers(0, len(difference), (resamples, len(difference)))].mean(axis=1)
    support = float((means > 0).mean())
    conditions = {
        "better_on_unseen_papers": bool(difference.mean() > 0 and support >= REQUIRED_SUPPORT),
        "keeps_general_questions": new["general_in_6"] >= old["general_in_6"],
        "separates_off_topic": new["lowest_right_similarity"] > new["highest_off_topic_similarity"]}
    return {"accepted": all(conditions.values()), "conditions": conditions, "mrr_change": float(difference.mean()), "support": support,
            "interval_95": [float(x) for x in np.percentile(means, [2.5, 97.5])],
            "suggested_min_similarity": round((new["lowest_right_similarity"] + new["highest_off_topic_similarity"]) / 2, 2)}
