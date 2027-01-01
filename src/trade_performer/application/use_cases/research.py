"""Register, index, and search research documents (SRS Section 9, TIP Section 6.6)."""
from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from ..errors import AppError, MaintainerOnly
from ..passages import CHUNK_TOKENS, OVERLAP_TOKENS, chunk_pages
from ..ports.files import PdfReader
from ..ports.research import Document, DocumentInfo, Embedder, ResearchStore, VectorIndex

# Only these may be indexed. Anything else is registered so that the gap is visible, but its text is not used.
CLEARED = {"OPEN_LICENSE", "OWN_WORK", "PERMISSION_GRANTED", "PERSONAL_STUDY"}      # May be searched. PERSONAL_STUDY: the file itself must not be passed on
STRATEGY_TYPES = ("TRADING_RULE", "RISK_GUIDELINE", "STRATEGY_SPEC")
RESEARCH_TYPES = ("JOURNAL", "RESEARCH_PAPER")
TOP_K = 6


@dataclass(frozen=True, slots=True)
class Evidence:
    chunk_id: UUID
    document_id: UUID
    text: str
    similarity: float
    title: str
    authors: str
    publication: str
    year: int | None
    section: str
    page_start: int
    page_end: int
    source_uri: str

    @property
    def _pages(self) -> str:
        return f"p. {self.page_start}" if self.page_start == self.page_end else f"pp. {self.page_start}–{self.page_end}"

    @property
    def citation(self) -> str:
        """The full reference, which is stored with the answer."""
        return f"{self.authors} ({self.year or 'n.d.'}). {self.title}. {self.publication}, {self._pages}"

    @property
    def reference(self) -> str:
        """The short form for the screen: title, first author, year, and page."""
        return f"{self.title} · {self.authors.split(',')[0]}{' et al.' if '&' in self.authors else ''}{f', {self.year}' if self.year else ''} · {self._pages}"


def index_settings(embedder: Embedder) -> dict[str, Any]:
    """What decides about the vectors. An index that was built with other settings is outdated."""
    return {"embedding_model": embedder.name, "chunk_tokens": CHUNK_TOKENS, "overlap_tokens": OVERLAP_TOKENS}


class Research:
    def __init__(self, store: ResearchStore, index: VectorIndex, embedder: Embedder, read_pdf: PdfReader, *, is_maintainer: bool = False, min_similarity: float = 0.0):
        self._store, self.index, self._embedder, self._read_pdf = store, index, embedder, read_pdf
        self._maintainer, self.min_similarity = is_maintainer, min_similarity

    def _require_maintainer(self) -> None:
        if not self._maintainer:
            raise MaintainerOnly("Only an administrator can change the knowledge base.")

    def ingest(self, info: DocumentInfo, content: bytes) -> Document:
        """Safe to repeat. A file that is already registered gets the new details, and loses its place in the search if its permission is withdrawn."""
        self._require_maintainer()
        file_hash = hashlib.sha256(content).hexdigest()
        known, has_text = self._store.find(file_hash) or (None, False)
        if info.permission_status not in CLEARED:
            return self._store.save(file_hash, info, "NOT_CLEARED", ["Permission to use this document is not confirmed, so it is not searched."])
        if known and known.status == "READY":
            return self._store.save(file_hash, info, "READY", known.warnings)
        if has_text:                                                # It was stored before the permission was withdrawn
            return self._store.save(file_hash, info, "READY", [])
        try:
            text = self._read_pdf(content)
        except (ValueError, RuntimeError) as exc:
            return self._store.save(file_hash, info, "FAILED", [str(exc)])
        return self._store.save(file_hash, info, "READY", text.warnings, chunk_pages(text.pages, self._embedder.token_counts))

    def index_is_current(self) -> bool:
        """True when every searchable passage is in the index and nothing else is."""
        ready = self._store.numbers()
        return bool(ready) and None not in ready and self.index.matches(len(ready))

    def rebuild_index(self) -> int:
        """Rebuild the whole index from the stored chunks."""
        self._require_maintainer()
        chunks = self._store.texts()
        if not chunks:
            raise AppError("There are no documents to index.", "NO_EVIDENCE")
        vectors = self._embedder.documents([text for _, text in chunks])
        self._store.number([i for i, _ in chunks], lambda: self.index.build(range(1, len(chunks) + 1), vectors))
        return len(chunks)

    def delete(self, document_id: UUID) -> None:
        """Remove a document, its passages, and their vectors."""
        self._require_maintainer()

        def remove(vectors: list[int]) -> None:
            if vectors and self.index.manifest():
                self.index.remove(vectors)
        self._store.delete(document_id, remove)

    def documents(self) -> list[Document]:
        return self._store.documents()

    def search(self, query: str, doc_types: Sequence[str] = RESEARCH_TYPES, *, published_from: date | None = None,
               published_to: date | None = None, publication: str | None = None, top_k: int = TOP_K, min_similarity: float | None = None) -> list[Evidence]:
        lowest = self.min_similarity if min_similarity is None else min_similarity
        allowed = self._store.searchable(doc_types, published_from, published_to, publication)
        hits = {i: x for i, x in self.index.search(self._embedder.query(query), allowed, top_k) if x >= lowest}
        found = [Evidence(x.chunk_id, x.document.document_id, x.text, hits[x.vector_id], x.document.title, x.document.authors, x.document.publication,
                          x.document.publication_date.year if x.document.publication_date else None, x.section, x.page_start, x.page_end, x.document.source_uri)
                 for x in self._store.passages(hits)]
        return sorted(found, key=lambda e: -e.similarity)


__all__ = ["DocumentInfo", "Evidence", "Research", "index_settings"]
