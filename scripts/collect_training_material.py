"""Check that the training material is complete and unchanged, and download what is missing.

Usage: python scripts/collect_training_material.py [--check]        (--check downloads nothing)

data/training/materials.yaml lists every file with its source, licence, and checksum. The files themselves are in data/external/training_material, which
Git ignores: they are large, and the execution reports come without a licence to pass them on. A site that refuses the download is reported, not retried.
A new file, for example the report of a new month, is listed without size and checksum first. This script downloads it and prints both for the list.
"""
import argparse
import hashlib
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from trade_performer.infrastructure.config.settings import ROOT

CATALOGUE, FOLDER = ROOT / "data" / "training" / "materials.yaml", ROOT / "data" / "external" / "training_material"
PAUSE = {"export.arxiv.org": 3.2}      # Seconds between two requests to one site; arXiv asks for at least three


def download(url: str, path: Path, last: dict[str, float]) -> None:
    site = urlsplit(url).netloc
    time.sleep(max(0.0, PAUSE.get(site, 1.0) - (time.monotonic() - last.get(site, float("-inf")))))
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "training-material/1.0"}), timeout=120) as answer:
            content = answer.read()
    finally:
        last[site] = time.monotonic()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="download nothing")
    only_check = parser.parse_args().check
    problems, last = 0, {}
    for kind, part in yaml.safe_load(CATALOGUE.read_text(encoding="utf-8")).items():
        size = good = 0
        for item in part["files"]:
            path = FOLDER / kind / item["file"]
            if not path.exists() and not only_check:
                try:
                    download(item["download"], path, last)
                except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                    print(f"  Not received: {item['file']} ({e}). Address: {item['download']}")
            if not path.exists():
                print(f"  Missing: {kind}/{item['file']}")
            elif (checksum := hashlib.sha256(path.read_bytes()).hexdigest()) != item.get("sha256", checksum):
                print(f"  Not the listed version: {kind}/{item['file']}")
            elif "sha256" not in item:
                print(f"  New, add to the list: {item['file']}, bytes: {path.stat().st_size}, sha256: {checksum}")
            else:
                good, size = good + 1, size + path.stat().st_size
        problems += len(part["files"]) - good
        print(f"{kind}: {good} of {len(part['files'])} files complete, {size / 1e6:.0f} MB")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
