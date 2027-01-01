"""The documents of the knowledge base in PostgreSQL: the adapter for the port `ResearchStore`."""
from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict
from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import delete, insert, select, update

from trade_performer.application.errors import AppError
from trade_performer.application.ports.research import Chunk, Document, DocumentInfo, StoredPassage

from . import repository as repo
from . import tables as t
from .database import Database


class SqlResearchStore:
    def __init__(self, db: Database):
        self._db = db

    def find(self, file_hash: str) -> tuple[Document, bool] | None:
        with self._db.session() as s:
            found = repo.read(s, Document, t.ResearchDocument, t.ResearchDocument.file_hash == file_hash)
            if not found:
                return None
            return found[0], s.scalar(select(t.ResearchChunk.chunk_id).where(t.ResearchChunk.document_id == found[0].document_id).limit(1)) is not None

    def save(self, file_hash: str, info: DocumentInfo, status: str, warnings: list[str], passages: Sequence[Chunk] | None = None) -> Document:
        with self._db.session() as s:
            row = s.scalar(select(t.ResearchDocument).where(t.ResearchDocument.file_hash == file_hash))
            if row is None:
                row = t.ResearchDocument(document_id=uuid4(), file_hash=file_hash)
                s.add(row)
            for name, value in {**asdict(info), "status": status, "warnings": warnings}.items():
                setattr(row, name, value)
            s.flush()
            if passages is not None:
                s.execute(insert(t.ResearchChunk), [{
                    "document_id": row.document_id, "chunk_index": c.index, "section": c.section, "page_start": c.page_start, "page_end": c.page_end,
                    "text": c.text, "token_count": c.token_count} for c in passages])
                repo.audit(s, "maintainer", "INGEST_DOCUMENT", str(row.document_id), status, chunks=len(passages))
            return repo.copied(Document, row)

    def documents(self) -> list[Document]:
        with self._db.session() as s:
            return repo.read(s, Document, t.ResearchDocument, order_by=(t.ResearchDocument.title,))

    def delete(self, document_id: UUID, then: Callable[[list[int]], None]) -> None:
        c, d = t.ResearchChunk, t.ResearchDocument
        with self._db.session() as s:
            if s.get(d, document_id) is None:
                raise AppError("This document is no longer in the knowledge base.", "NOT_FOUND")
            numbers = list(s.scalars(select(c.vector_id).where(c.document_id == document_id, c.vector_id.is_not(None))))
            s.execute(delete(d).where(d.document_id == document_id))
            repo.audit(s, "maintainer", "DELETE_DOCUMENT", str(document_id), "COMPLETED", chunks=len(numbers))
            then(numbers)

    def texts(self) -> list[tuple[UUID, str]]:
        c, d = t.ResearchChunk, t.ResearchDocument
        with self._db.session() as s:
            return [(i, text) for i, text in s.execute(select(c.chunk_id, c.text).join(d).where(d.status == "READY").order_by(d.title, c.chunk_index))]

    def number(self, chunk_ids: Sequence[UUID], then: Callable[[], None]) -> None:
        with self._db.session() as s:
            s.execute(update(t.ResearchChunk).values(vector_id=None))
            s.execute(update(t.ResearchChunk), [{"chunk_id": x, "vector_id": i} for i, x in enumerate(chunk_ids, 1)])
            then()
            repo.audit(s, "maintainer", "REBUILD_INDEX", "faiss", "COMPLETED", chunks=len(chunk_ids))

    def numbers(self) -> list[int | None]:
        with self._db.session() as s:
            return list(s.scalars(select(t.ResearchChunk.vector_id).join(t.ResearchDocument).where(t.ResearchDocument.status == "READY")))

    def searchable(self, doc_types: Sequence[str], published_from: date | None, published_to: date | None, publication: str | None) -> list[int]:
        c, d = t.ResearchChunk, t.ResearchDocument
        q = select(c.vector_id).join(d).where(c.vector_id.is_not(None), d.status == "READY", d.doc_type.in_(doc_types))
        if published_from:
            q = q.where(d.publication_date >= published_from)
        if published_to:
            q = q.where(d.publication_date <= published_to)
        if publication:
            q = q.where(d.publication.icontains(publication, autoescape=True))
        with self._db.session() as s:
            return list(s.scalars(q))

    def passages(self, numbers: Collection[int]) -> list[StoredPassage]:
        c, d = t.ResearchChunk, t.ResearchDocument
        with self._db.session() as s:
            return [StoredPassage(x.chunk_id, x.vector_id, x.section, x.page_start, x.page_end, x.text, repo.copied(Document, y))
                    for x, y in s.execute(select(c, d).join(d).where(c.vector_id.in_(numbers)))]
