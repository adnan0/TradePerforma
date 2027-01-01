"""Exact cosine search over chunk vectors, with a manifest that must match the current settings."""
from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path

import faiss
import numpy as np

from trade_performer.application.errors import IndexProblem


class FaissIndex:
    def __init__(self, folder: Path, settings: dict):
        self._folder, self._settings = folder, settings
        self._index = self._loaded = None

    @property
    def _files(self) -> tuple[Path, Path]:
        return self._folder / "chunks.faiss", self._folder / "manifest.json"

    def build(self, ids: Sequence[int], vectors: np.ndarray) -> None:
        vectors = np.asarray(vectors)
        index = faiss.IndexIDMap2(faiss.IndexFlatIP(vectors.shape[1]))
        index.add_with_ids(vectors, np.asarray(ids, dtype="int64"))
        self._write(index)

    def remove(self, ids: Sequence[int]) -> None:
        """Take vectors out without calculating the others again."""
        index = self._open()
        index.remove_ids(np.asarray(ids, dtype="int64"))
        self._write(index)

    def _write(self, index) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        index_file, manifest_file = self._files
        temporary = index_file.with_suffix(".tmp")
        temporary.write_bytes(faiss.serialize_index(index).tobytes())
        manifest_file.unlink(missing_ok=True)                       # Without a manifest the index counts as missing
        os.replace(temporary, index_file)
        manifest_file.write_text(json.dumps({**self._settings, "vector_size": index.d, "chunk_count": index.ntotal}, indent=2))
        self._loaded = None

    def manifest(self) -> dict | None:
        path = self._files[1]
        return json.loads(path.read_text()) if path.exists() else None

    def matches(self, count: int) -> bool:
        """True when the index was built with the current settings and holds this many vectors."""
        manifest = self.manifest()
        return manifest is not None and self._files[0].exists() and manifest["chunk_count"] == count and all(
            manifest.get(k) == v for k, v in self._settings.items())

    def _open(self):
        manifest = self.manifest()
        if manifest is None:
            raise IndexProblem("The knowledge base has not been indexed yet.")
        if any(manifest.get(k) != v for k, v in self._settings.items()):
            raise IndexProblem("The knowledge base was indexed with different settings. Rebuild the index.", "INDEX_OUTDATED")
        stamp = self._files[0].stat().st_mtime_ns
        if self._loaded != stamp:
            self._index = faiss.deserialize_index(np.frombuffer(self._files[0].read_bytes(), dtype="uint8"))
            self._loaded = stamp
        return self._index

    def vectors(self, ids: Sequence[int]) -> np.ndarray:
        """The stored vectors of these passages, in this order."""
        return self._open().reconstruct_batch(np.asarray(ids, dtype="int64"))

    def search(self, query: np.ndarray, allowed: Sequence[int], k: int) -> list[tuple[int, float]]:
        index = self._open()
        if not len(allowed):
            return []
        selector = faiss.IDSelectorBatch(np.asarray(allowed, dtype="int64"))
        scores, ids = index.search(query.reshape(1, -1), min(k, len(allowed)), params=faiss.SearchParameters(sel=selector))
        return [(int(i), float(s)) for i, s in zip(ids[0], scores[0]) if i != -1]
