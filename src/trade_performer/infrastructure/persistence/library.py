"""The papers of the knowledge base beside their catalogue in `data/research`."""
from __future__ import annotations

import hashlib
from pathlib import Path

import yaml
from sqlalchemy import select

from trade_performer.application.ports.research import LibraryPassage

from . import tables as t
from .database import Database


def load_catalogue(folder: Path) -> dict[str, dict]:
    return {c["file"]: c for c in yaml.safe_load((folder / "catalogue.yaml").read_text(encoding="utf-8"))}


def load_passages(db: Database, folder: Path) -> list[LibraryPassage]:
    """Every searchable passage, with the file name of its paper in the catalogue."""
    files = {hashlib.sha256((folder / f).read_bytes()).hexdigest(): f for f in load_catalogue(folder) if (folder / f).exists()}
    c, d = t.ResearchChunk, t.ResearchDocument
    with db.session() as s:
        rows = s.execute(select(d.file_hash, c.chunk_index, c.section, c.page_start, d.title, c.text, c.vector_id).join(d).where(d.status == "READY").order_by(
            d.title, c.chunk_index)).all()
    return [LibraryPassage(files.get(h, f"not in catalogue: {h[:12]}"), *rest) for h, *rest in rows]
