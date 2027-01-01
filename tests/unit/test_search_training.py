"""Training data may hold only text with an open licence, and a new search model is accepted only when it is really better."""
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
import yaml

from trade_performer.application.errors import AppError
from trade_performer.application.ports.research import LibraryPassage
from trade_performer.application.use_cases.search_training import (
    check_split,
    compare,
    fingerprint,
    has_content,
    score_model,
)
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.persistence.library import load_catalogue

spec = importlib.util.spec_from_file_location("prepare_training_data", ROOT / "scripts" / "prepare_training_data.py")
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)

OPEN, CLOSED = {"licence": "CC BY 4.0"}, {"licence": "CC BY-NC-ND 4.0"}
CATALOGUE = {"a.pdf": OPEN, "b.pdf": OPEN, "c.pdf": CLOSED}
WORDS = "volume rises near the closing auction because index funds trade then " * 10


def passage(paper="a.pdf", index=0, section="1. Introduction", text=WORDS, title="Paper A"):
    return LibraryPassage(paper, index, section, 1, title, text)


# ---- which text may be used
def test_the_project_split_is_valid():
    split = yaml.safe_load((ROOT / "data" / "training" / "split.yaml").read_text(encoding="utf-8"))
    catalogue = load_catalogue(ROOT / "data" / "research")
    check_split(split, catalogue)
    assert not [f for part in ("train", "validation") for f in split[part] if f.startswith("private/") or catalogue[f]["permission"] != "OPEN_LICENSE"]


@pytest.mark.parametrize("split,code", [
    ({"train": ["a.pdf", "c.pdf"], "validation": ["b.pdf"], "test": []}, "LICENCE_NOT_ALLOWED"),
    ({"train": ["a.pdf"], "validation": ["c.pdf"], "test": ["b.pdf"]}, "LICENCE_NOT_ALLOWED"),
    ({"train": ["a.pdf"], "validation": ["b.pdf"], "test": ["a.pdf", "c.pdf"]}, "INVALID_SPLIT"),
    ({"train": ["a.pdf"], "validation": ["b.pdf"], "test": []}, "INVALID_SPLIT"),
    ({"train": ["a.pdf"], "test": ["b.pdf", "c.pdf"]}, "INVALID_SPLIT")])
def test_wrong_splits_are_refused(split, code):
    with pytest.raises(AppError) as e:
        check_split(split, CATALOGUE)
    assert e.value.code == code


def test_export_leaves_out_the_test_papers():
    details = dict(authors="Doe, J.", title="T", publication="P", source="https://example.org")
    catalogue = {k: {**v, **details} for k, v in CATALOGUE.items()}
    split = {"train": ["a.pdf"], "validation": ["b.pdf"], "test": ["c.pdf"]}
    passages = [passage(), passage("b.pdf"), passage("c.pdf", text="secret words of the test paper " * 30)]
    files, manifest = prepare.bundle(split, catalogue, passages)
    assert manifest["passages"] == {"train": 1, "validation": 1} and not [name for name, content in files.items() if "secret words" in content]
    assert {json.loads(x)["id"] for x in files["passages.jsonl"].splitlines()} == {"a.pdf#0", "b.pdf#0"}
    assert files["SOURCES.md"].count("https://example.org") == 2


def test_tables_and_formal_sections_are_not_used():
    assert has_content(passage())
    assert not has_content(passage(section="Acknowledgements")) and not has_content(passage(text="0.12 3.45 " * 100)) and not has_content(passage(text="Too short."))


def test_every_question_belongs_to_a_test_paper():
    split = yaml.safe_load((ROOT / "data" / "training" / "split.yaml").read_text(encoding="utf-8"))
    questions = yaml.safe_load((ROOT / "tests" / "evaluation" / "passage_questions.yaml").read_text(encoding="utf-8"))["questions"]
    assert {q["paper"] for q in questions} == set(split["test"]) and all(q["passages"] for q in questions)
    assert len({q["q"] for q in questions}) == len(questions) >= 60


def test_fingerprint_follows_the_text_not_the_order():
    a, b = passage(), passage(index=1)
    assert fingerprint([a, b]) == fingerprint([b, a]) != fingerprint([a, passage(index=1, text="other")])


# ---- scores
class Axes:
    """A question is the name of the direction it points to."""

    def query(self, text):
        return np.eye(3, dtype="float32")[int(text[-1])]


def test_scores_use_the_best_right_passage():
    passages = [passage(index=0), passage(index=1), passage("b.pdf", 0, title="Paper B")]
    vectors = np.array([[1, 0, 0], [0.5, 0.8, 0], [0.7, 0, 0.6]], dtype="float32")
    unseen = [{"paper": "a.pdf", "passages": [1], "q": "q0"}, {"paper": "a.pdf", "passages": [0, 1], "q": "again q0"}, {"paper": "b.pdf", "passages": [0], "q": "q2"}]
    general = [{"q": "x0", "expect": "paper a"}, {"q": "x0", "expect": "paper b"}, {"q": "x0", "expect": "paper c"}, {"q": "x2", "expect": "none"}]
    result = score_model(Axes(), vectors, passages, unseen, general)
    assert [r["rank"] for r in result["rows"]] == [3, 1, 1]
    m = result["metrics"]
    assert m["unseen_mrr_at_10"] == pytest.approx((1 / 3 + 2) / 3) and m["unseen_first"] == pytest.approx(2 / 3)
    assert m["general_first"] == pytest.approx(1 / 3) and m["general_in_6"] == pytest.approx(2 / 3)
    assert m["lowest_right_similarity"] == pytest.approx(0.7) and m["highest_off_topic_similarity"] == pytest.approx(0.6)


# ---- the promotion rule
def scored(values, in_6=1.0, right=0.8, off_topic=0.6):
    return {"rows": [{"question": str(n), "reciprocal_rank": v} for n, v in enumerate(values)],
            "metrics": {"general_in_6": in_6, "lowest_right_similarity": right, "highest_off_topic_similarity": off_topic}}


def test_a_clearly_better_model_is_accepted():
    result = compare(scored([0.5] * 40), scored([1.0] * 20 + [0.5] * 20))
    assert result["accepted"] and result["mrr_change"] == pytest.approx(0.25) and result["suggested_min_similarity"] == 0.7
    assert result == compare(scored([0.5] * 40), scored([1.0] * 20 + [0.5] * 20))           # The same input always gives the same decision


@pytest.mark.parametrize("candidate,failed", [
    (scored([0.5] * 40), "better_on_unseen_papers"),                                        # No change
    (scored([1.0] + [0.5] * 39), "better_on_unseen_papers"),                                # One lucky question
    (scored([1.0] * 11 + [0.0] * 10 + [0.5] * 19), "better_on_unseen_papers"),              # As many losses as gains
    (scored([1.0] * 40, in_6=0.9), "keeps_general_questions"),
    (scored([1.0] * 40, right=0.6, off_topic=0.65), "separates_off_topic")])
def test_reasons_to_keep_the_current_model(candidate, failed):
    result = compare(scored([0.5] * 40), candidate)
    assert not result["accepted"] and [k for k, ok in result["conditions"].items() if not ok] == [failed]


def test_different_questions_cannot_be_compared():
    with pytest.raises(AppError):
        compare(scored([0.5] * 3), scored([0.5] * 4))


# ---- a model from a folder
def test_the_name_of_a_tuned_model_holds_its_version(tmp_path):
    from trade_performer.infrastructure.llm.embeddings import LocalEmbedder
    folder = tmp_path / "search-v1"
    (folder / "onnx").mkdir(parents=True)
    names = []
    for content in (b"one", b"two"):
        (Path(folder) / "onnx" / "model.onnx").write_bytes(content)
        names.append(LocalEmbedder(str(folder)).name)
    assert names[0] != names[1] and all(n.startswith("local:search-v1@") for n in names)
    assert LocalEmbedder("BAAI/bge-small-en-v1.5").name == "local:BAAI/bge-small-en-v1.5"


def test_the_default_model_gets_its_text_before_a_question():
    from trade_performer.infrastructure.config.settings import Settings
    from trade_performer.infrastructure.llm.embeddings import MORE_MODELS, LocalEmbedder
    default = Settings.model_fields["embedding_model"].default
    assert LocalEmbedder(default)._query_prefix == MORE_MODELS[default][1] != "" == LocalEmbedder("BAAI/bge-small-en-v1.5")._query_prefix


def test_the_text_before_a_question_comes_from_the_model_folder(tmp_path):
    from trade_performer.infrastructure.llm.embeddings import LocalEmbedder
    (tmp_path / "onnx").mkdir()
    (tmp_path / "onnx" / "model.onnx").write_bytes(b"model")
    settings, seen = tmp_path / "config_sentence_transformers.json", []

    class Model:
        def query_embed(self, text):
            seen.append(text)
            return [[1.0, 0.0]]

    for content in ({"prompts": {"query": "Find: ", "document": ""}}, {"prompts": {}}, {}):
        settings.write_text(json.dumps(content), encoding="utf-8")
        embedder = LocalEmbedder(str(tmp_path))
        embedder._model = Model()
        embedder.query("volume at the close")
    assert seen == ["Find: volume at the close", "volume at the close", "volume at the close"]


def test_a_model_that_behaves_differently_here_is_noticed(tmp_path):
    comparison = importlib.util.spec_from_file_location("compare_search_models", ROOT / "scripts" / "compare_search_models.py")
    script = importlib.util.module_from_spec(comparison)
    comparison.loader.exec_module(script)

    class Model:
        def __init__(self, *vectors):
            self.vectors = np.array(vectors, dtype="float32")

        def documents(self, texts):
            return self.vectors

        def query(self, text):
            return np.array(question, dtype="float32")

    question = [1, 0]
    (tmp_path / "check.json").write_text(json.dumps({"texts": ["a", "b"], "vectors": [[1, 0], [0, 1]], "query": "q", "query_vector": [1, 0]}), encoding="utf-8")
    assert script.agreement(tmp_path, Model([1, 0], [0, 1])) == 1.0
    assert script.agreement(tmp_path, Model([1, 0], [0.8, 0.6])) == pytest.approx(0.6)          # The worst text counts
    question = [0.6, 0.8]                                                                       # Only the question is handled differently
    assert script.agreement(tmp_path, Model([1, 0], [0, 1])) == pytest.approx(0.6)
    assert script.main([str(tmp_path)]) == 2                                                    # There is no model in the folder
