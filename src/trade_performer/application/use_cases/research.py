"""Register, index, and search research documents (SRS Section 9, TIP Section 6.6)."""
from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid4

import numpy as np
from sqlalchemy import delete, insert, select, update

from trade_performer.infrastructure.ingestion.pdf_text import CHUNK_TOKENS, OVERLAP_TOKENS, chunk_pages, extract
from trade_performer.infrastructure.llm.embeddings import Embedder
from trade_performer.infrastructure.persistence import repository as repo
from trade_performer.infrastructure.persistence import tables as t
from trade_performer.infrastructure.persistence.database import Database
from trade_performer.infrastructure.vector_store.faiss_index import FaissIndex

from ..errors import AppError, MaintainerOnly

# Only these may be indexed. Anything else is registered so that the gap is visible, but its text is not used.
CLEARED = {"OPEN_LICENSE", "OWN_WORK", "PERMISSION_GRANTED", "PERSONAL_STUDY"}      # May be searched. PERSONAL_STUDY: the file itself must not be passed on
STRATEGY_TYPES = ("TRADING_RULE", "RISK_GUIDELINE", "STRATEGY_SPEC")
RESEARCH_TYPES = ("JOURNAL", "RESEARCH_PAPER")
TOP_K = 6


@dataclass(frozen=True, slots=True)
class DocumentInfo:
    title: str
    authors: str
    publication: str
    source_uri: str
    doc_type: str = "RESEARCH_PAPER"
    publication_date: date | None = None
    permission_status: str = "NOT_CLEARED"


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


class Research:
    def __init__(self, db: Database, embedder: Embedder, folder, *, is_maintainer: bool = False, min_similarity: float = 0.0):
        self._db, self._embedder, self._maintainer, self.min_similarity = db, embedder, is_maintainer, min_similarity
        self.index = FaissIndex(folder, {"embedding_model": embedder.name, "chunk_tokens": CHUNK_TOKENS, "overlap_tokens": OVERLAP_TOKENS})

    def _require_maintainer(self) -> None:
        if not self._maintainer:
            raise MaintainerOnly("Only an administrator can change the knowledge base.")

    def ingest(self, info: DocumentInfo, content: bytes) -> t.ResearchDocument:
        """Safe to repeat. A file that is already registered gets the new details, and loses its place in the search if its permission is withdrawn."""
        self._require_maintainer()
        file_hash = hashlib.sha256(content).hexdigest()
        with self._db.session() as s:
            row = s.scalar(select(t.ResearchDocument).where(t.ResearchDocument.file_hash == file_hash))
            cleared = info.permission_status in CLEARED
            details = {"title": info.title, "doc_type": info.doc_type, "authors": info.authors, "publication": info.publication,
                       "source_uri": info.source_uri, "publication_date": info.publication_date, "permission_status": info.permission_status}
            if row is None:
                row = t.ResearchDocument(document_id=uuid4(), file_hash=file_hash, warnings=[], status="REGISTERED", **details)
                s.add(row)
            for name, value in details.items():
                setattr(row, name, value)
            if not cleared:
                row.status, row.warnings = "NOT_CLEARED", ["Permission to use this document is not confirmed, so it is not searched."]
                return row
            if row.status == "READY":
                return row
            if s.scalar(select(t.ResearchChunk.chunk_id).where(t.ResearchChunk.document_id == row.document_id).limit(1)):
                row.status, row.warnings = "READY", []              # Its text was stored before the permission was withdrawn
                return row
            try:
                text = extract(content)
            except (ValueError, RuntimeError) as exc:
                row.status, row.warnings = "FAILED", [str(exc)]
                return row
            s.flush()
            chunks = chunk_pages(text.pages, self._embedder.token_counts)
            s.execute(insert(t.ResearchChunk), [{
                "document_id": row.document_id, "chunk_index": c.index, "section": c.section, "page_start": c.page_start, "page_end": c.page_end,
                "text": c.text, "token_count": c.token_count} for c in chunks])
            row.status, row.warnings = "READY", text.warnings
            repo.audit(s, "maintainer", "INGEST_DOCUMENT", str(row.document_id), "READY", chunks=len(chunks))
            return row

    def index_is_current(self) -> bool:
        """True when every searchable passage is in the index and nothing else is."""
        with self._db.session() as s:
            c = t.ResearchChunk
            ready = [x for (x,) in s.execute(select(c.vector_id).join(t.ResearchDocument).where(t.ResearchDocument.status == "READY"))]
        return bool(ready) and None not in ready and self.index.matches(len(ready))

    def rebuild_index(self) -> int:
        """Rebuild the whole index from the stored chunks."""
        self._require_maintainer()
        with self._db.session() as s:
            chunks = s.execute(select(t.ResearchChunk.chunk_id, t.ResearchChunk.text).join(t.ResearchDocument).where(
                t.ResearchDocument.status == "READY").order_by(t.ResearchDocument.title, t.ResearchChunk.chunk_index)).all()
            if not chunks:
                raise AppError("There are no documents to index.", "NO_EVIDENCE")
            vectors = self._embedder.documents([c.text for c in chunks])
            s.execute(update(t.ResearchChunk).values(vector_id=None))
            s.execute(update(t.ResearchChunk), [{"chunk_id": c.chunk_id, "vector_id": i} for i, c in enumerate(chunks, 1)])
            self.index.build(range(1, len(chunks) + 1), np.asarray(vectors))
            repo.audit(s, "maintainer", "REBUILD_INDEX", "faiss", "COMPLETED", chunks=len(chunks))
        return len(chunks)

    def delete(self, document_id: UUID) -> None:
        """Remove a document, its passages, and their vectors."""
        self._require_maintainer()
        with self._db.session() as s:
            row = s.get(t.ResearchDocument, document_id)
            if row is None:
                raise AppError("This document is no longer in the knowledge base.", "NOT_FOUND")
            c = t.ResearchChunk
            vectors = list(s.scalars(select(c.vector_id).where(c.document_id == document_id, c.vector_id.is_not(None))))
            s.execute(delete(t.ResearchDocument).where(t.ResearchDocument.document_id == document_id))
            repo.audit(s, "maintainer", "DELETE_DOCUMENT", str(document_id), "COMPLETED", chunks=len(vectors))
            if vectors and self.index.manifest():
                self.index.remove(vectors)

    def documents(self) -> list[t.ResearchDocument]:
        with self._db.session() as s:
            return list(s.scalars(select(t.ResearchDocument).order_by(t.ResearchDocument.title)))

    def search(self, query: str, doc_types: Sequence[str] = RESEARCH_TYPES, *, published_from: date | None = None,
               published_to: date | None = None, publication: str | None = None, top_k: int = TOP_K, min_similarity: float | None = None) -> list[Evidence]:
        lowest = self.min_similarity if min_similarity is None else min_similarity
        c, d = t.ResearchChunk, t.ResearchDocument
        q = select(c.vector_id).join(d).where(c.vector_id.is_not(None), d.status == "READY", d.doc_type.in_(doc_types))
        if published_from:
            q = q.where(d.publication_date >= published_from)
        if published_to:
            q = q.where(d.publication_date <= published_to)
        if publication:
            q = q.where(d.publication.icontains(publication, autoescape=True))
        with self._db.session() as s:
            hits = {i: x for i, x in self.index.search(self._embedder.query(query), list(s.scalars(q)), top_k) if x >= lowest}
            rows = s.execute(select(c, d).join(d).where(c.vector_id.in_(hits))).all()
        found = [Evidence(x.chunk_id, y.document_id, x.text, hits[x.vector_id], y.title, y.authors, y.publication,
                          y.publication_date.year if y.publication_date else None, x.section, x.page_start, x.page_end, y.source_uri) for x, y in rows]
        return sorted(found, key=lambda e: -e.similarity)
