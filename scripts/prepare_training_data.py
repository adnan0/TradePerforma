"""Write the passages that the search model may learn from, for notebooks/fine_tune_search_model.ipynb.

Creates .local/training/training_data.zip (upload this to Colab), .local/training/test_questions_review.html (check the test questions here; do not share
it, because it contains text from papers for personal study), and data/training/manifest.json (the version of the data, kept in Git).
"""
import hashlib
import html
import json
import sys
import zipfile

import yaml

from trade_performer.application.errors import AppError
from trade_performer.application.passages import CHUNK_TOKENS, OVERLAP_TOKENS
from trade_performer.application.use_cases.search_training import (
    check_split,
    fingerprint,
    has_content,
)
from trade_performer.infrastructure.config.settings import ROOT, get_settings
from trade_performer.infrastructure.persistence.database import Database
from trade_performer.infrastructure.persistence.library import load_catalogue, load_passages

RESEARCH, TRAINING, OUT = ROOT / "data" / "research", ROOT / "data" / "training", ROOT / ".local" / "training"
QUESTIONS = ROOT / "tests" / "evaluation" / "passage_questions.yaml"


def bundle(split: dict, catalogue: dict, passages: list) -> tuple[dict[str, str], dict]:
    """The files for Colab and their manifest. Holds text from the training and validation papers only."""
    part = {f: name for name in ("train", "validation") for f in split[name]}
    chosen = sorted((p for p in passages if p.paper in part and has_content(p)), key=lambda p: (p.paper, p.index))
    lines = "".join(json.dumps({"id": f"{p.paper}#{p.index}", "split": part[p.paper], "section": p.section, "text": p.text}, ensure_ascii=False) + "\n"
                    for p in chosen)
    credit = "# Sources\n\nThe passages are taken from these papers without changes to the wording. All are licensed under CC BY 4.0 " \
             "(https://creativecommons.org/licenses/by/4.0/).\n\n" + "".join(
                 f"- {catalogue[f]['authors']}. {catalogue[f]['title']}. {catalogue[f]['publication']}. {catalogue[f]['source']}\n" for f in sorted(part))
    manifest = {"passages_sha256": hashlib.sha256(lines.encode()).hexdigest(), "chunk_tokens": CHUNK_TOKENS, "overlap_tokens": OVERLAP_TOKENS,
                "passages": {name: sum(part[p.paper] == name for p in chosen) for name in ("train", "validation")},
                "papers": {name: sorted(files) for name, files in split.items()},
                "test_fingerprint": fingerprint([p for p in passages if p.paper in split["test"]])}
    return {"passages.jsonl": lines, "SOURCES.md": credit, "manifest.json": json.dumps(manifest, indent=2) + "\n"}, manifest


def review_page(questions: list[dict], passages: list, catalogue: dict) -> str:
    text = {(p.paper, p.index): p for p in passages}
    items = []
    for n, item in enumerate(questions, 1):
        found = "".join(f"<details open><summary>Passage {i}, page {text[item['paper'], i].page}</summary><p>{html.escape(text[item['paper'], i].text)}</p></details>"
                        for i in item["passages"])
        items.append(f"<section><h2>{n}. {html.escape(item['q'])}</h2><p><i>{html.escape(catalogue[item['paper']]['title'])}</i></p>{found}</section>")
    return ("<!doctype html><html lang=en><meta charset=utf-8><title>Check the test questions</title><style>body{font:16px/1.6 system-ui;max-width:48rem;"
            "margin:2rem auto;padding:0 1rem}section{border-top:1px solid #bbb;padding:1rem 0}h2{font-size:1.1rem}</style><h1>Check the test questions</h1>"
            "<p>For each question: does the passage answer it? If not, change or remove the question in tests/evaluation/passage_questions.yaml.</p>"
            f"{''.join(items)}</html>")


def main() -> int:
    catalogue = load_catalogue(RESEARCH)
    split = yaml.safe_load((TRAINING / "split.yaml").read_text(encoding="utf-8"))
    passages = load_passages(Database(get_settings().database_url.get_secret_value()), RESEARCH)
    try:
        check_split(split, catalogue)
    except AppError as e:
        print(e.message)
        return 1
    absent = [f for files in split.values() for f in files if f not in {p.paper for p in passages}]
    if absent:
        print("These papers are not in the library. Run scripts/ingest_research.py first:", *absent, sep="\n  ")
        return 1
    files, manifest = bundle(split, catalogue, passages)
    OUT.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OUT / "training_data.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), content.encode(), zipfile.ZIP_DEFLATED)     # A fixed date: same data, same file
    (TRAINING / "manifest.json").write_text(files["manifest.json"], encoding="utf-8", newline="\n")
    test = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))
    (OUT / "test_questions_review.html").write_text(review_page(test["questions"], passages, catalogue), encoding="utf-8")
    print(f"Training: {manifest['passages']['train']} passages from {len(split['train'])} papers. "
          f"Validation: {manifest['passages']['validation']} from {len(split['validation'])}. Test: {len(split['test'])} papers, not exported.")
    print(f"Upload to Colab: {OUT / 'training_data.zip'}\nCheck the {len(test['questions'])} test questions: {OUT / 'test_questions_review.html'}")
    if test["fingerprint"] != manifest["test_fingerprint"]:
        print(f"The test papers are split differently than when the questions were written (now {manifest['test_fingerprint']}). Check the passage numbers.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
