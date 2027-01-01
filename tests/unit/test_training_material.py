"""The list of training material: every file can be traced to its source, and no test paper can be learned from."""
import re
from collections import Counter

import yaml

from trade_performer.application.use_cases.search_training import TRAINING_LICENCE
from trade_performer.infrastructure.config.settings import ROOT
from trade_performer.infrastructure.persistence.library import load_catalogue

MATERIAL = yaml.safe_load((ROOT / "data" / "training" / "materials.yaml").read_text(encoding="utf-8"))
PAPERS = MATERIAL["papers"]["files"]


def plain(title: str) -> str:
    return re.sub(r"\W+", "", title).lower()


def test_every_file_has_a_source_a_licence_and_a_checksum():
    for kind, part in MATERIAL.items():
        assert part["about"] and part["licence"] and part["use"], kind
        assert max(Counter(f["file"] for f in part["files"]).values()) == 1, kind
        for f in part["files"]:
            assert f["download"].startswith("https://") and re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) and f["bytes"] > 0, f["file"]


def test_only_papers_with_the_open_licence_can_be_learned_from():
    assert {p["group"] for p in PAPERS} == {"train", "validation", "test"}
    assert not [p["file"] for p in PAPERS if p["group"] != "test" and p["licence"] != TRAINING_LICENCE]
    assert not [p["file"] for p in PAPERS if not p["authors"]]          # The licence asks for credit to the authors


def test_no_paper_is_listed_twice_or_already_in_the_library():
    """Otherwise a test question could be about text that the model has learned."""
    titles = Counter(plain(p["title"]) for p in PAPERS)
    assert max(titles.values()) == 1
    assert not {plain(c["title"]) for c in load_catalogue(ROOT / "data" / "research").values()} & set(titles)
