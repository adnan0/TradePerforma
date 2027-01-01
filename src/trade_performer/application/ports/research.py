"""Ports for the knowledge base: the stored documents, the model that turns text into vectors, and the index that finds them.
The adapters are in `infrastructure`: `persistence/research_store.py`, `llm/embeddings.py`, and `vector_store/faiss_index.py`."""
from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol
from uuid import UUID

import numpy as np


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
class Document:
    document_id: UUID
    title: str
    authors: str
    publication: str
    source_uri: str
    doc_type: str
    publication_date: date | None
    permission_status: str
    file_hash: str
    status: str                                 # READY, NOT_CLEARED, or FAILED
    warnings: list[str]


@dataclass(frozen=True, slots=True)
class Chunk:
    """A passage of a document."""
    index: int
    section: str
    page_start: int
    page_end: int
    text: str
    token_count: int


@dataclass(frozen=True, slots=True)
class StoredPassage:
    chunk_id: UUID
    vector_id: int
    section: str
    page_start: int
    page_end: int
    text: str
    document: Document


@dataclass(frozen=True, slots=True)
class LibraryPassage:
    """A passage with the file name of its paper in the catalogue, for training and comparing search models."""
    paper: str
    index: int
    section: str
    page: int
    title: str
    text: str
    vector_id: int | None = None                # Its place in the search index of the app


class ResearchStore(Protocol):
    def find(self, file_hash: str) -> tuple[Document, bool] | None:
        """The document with this file, and whether its text is stored."""

    def save(self, file_hash: str, info: DocumentInfo, status: str, warnings: list[str], passages: Sequence[Chunk] | None = None) -> Document:
        """A file that is already registered gets the new details. Without `passages`, its stored text stays as it is."""

    def documents(self) -> list[Document]:
        """By title."""

    def delete(self, document_id: UUID, then: Callable[[list[int]], None]) -> None:
        """With its passages. `then` gets their numbers in the index before the change is final, so that an error there undoes it. Raises AppError when it is gone."""

    def texts(self) -> list[tuple[UUID, str]]:
        """Every passage that may be searched, by title and place."""

    def number(self, chunk_ids: Sequence[UUID], then: Callable[[], None]) -> None:
        """Gives these passages the numbers from 1 on, and no number to the others. `then` is called before the change is final, so that an error there undoes it."""

    def numbers(self) -> list[int | None]:
        """Of every passage that may be searched. None: it is not in the index yet."""

    def searchable(self, doc_types: Sequence[str], published_from: date | None, published_to: date | None, publication: str | None) -> list[int]:
        """The numbers of the passages that fit."""

    def passages(self, numbers: Collection[int]) -> list[StoredPassage]: ...


class Embedder(Protocol):
    name: str

    def documents(self, texts: Sequence[str]) -> np.ndarray: ...

    def query(self, text: str) -> np.ndarray: ...

    def token_counts(self, words: Sequence[str]) -> list[int]: ...


class VectorIndex(Protocol):
    """Raises IndexProblem when there is no index, or one with other settings."""

    def build(self, ids: Sequence[int], vectors: np.ndarray) -> None: ...

    def remove(self, ids: Sequence[int]) -> None: ...

    def manifest(self) -> dict[str, Any] | None:
        """What the index was built with. None: there is none."""

    def matches(self, count: int) -> bool:
        """True when it was built with the current settings and holds this many vectors."""

    def vectors(self, ids: Sequence[int]) -> np.ndarray: ...

    def search(self, query: np.ndarray, allowed: Sequence[int], k: int) -> list[tuple[int, float]]:
        """The best of the allowed vectors, each with its similarity."""
