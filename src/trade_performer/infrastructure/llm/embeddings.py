"""Embedding adapters. The local model needs no key and sends nothing outside this computer."""
from __future__ import annotations

from collections.abc import Sequence
from functools import cached_property
from pathlib import Path
from typing import Protocol

import numpy as np

from trade_performer.application.errors import AppError
from trade_performer.infrastructure.config.settings import ROOT, Settings


class Embedder(Protocol):
    name: str

    def documents(self, texts: Sequence[str]) -> np.ndarray: ...

    def query(self, text: str) -> np.ndarray: ...

    def token_counts(self, words: Sequence[str]) -> list[int]: ...


def _normalised(vectors) -> np.ndarray:
    a = np.asarray(list(vectors), dtype="float32")
    return a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-12)


class LocalEmbedder:
    def __init__(self, model: str, cache_dir: Path = ROOT / ".local" / "models"):
        self.name, self._model_name, self._cache = f"local:{model}", model, cache_dir

    @cached_property
    def _model(self):
        from fastembed import TextEmbedding
        return TextEmbedding(self._model_name, cache_dir=str(self._cache))

    @cached_property
    def _tokenizer(self):
        from tokenizers import Tokenizer
        tokenizer = Tokenizer.from_str(self._model.model.tokenizer.to_str())
        tokenizer.no_truncation()
        tokenizer.no_padding()
        return tokenizer

    def documents(self, texts):
        return _normalised(self._model.embed(list(texts), batch_size=16))

    def query(self, text):
        return _normalised(self._model.query_embed(text))[0]

    def token_counts(self, words):
        return [len(e.ids) for e in self._tokenizer.encode_batch(list(words), add_special_tokens=False)]


class HostedEmbedder:
    """Any provider supported by LangChain, for example EMBEDDING_PROVIDER=openai."""

    def __init__(self, provider: str, model: str, api_key: str | None, base_url: str | None):
        from langchain.embeddings import init_embeddings
        self.name = f"{provider}:{model}"
        self._model = init_embeddings(model, provider=provider, **{k: v for k, v in (("api_key", api_key), ("base_url", base_url)) if v})

    @cached_property
    def _encoding(self):
        import tiktoken
        return tiktoken.get_encoding("cl100k_base")

    def documents(self, texts):
        return _normalised(self._model.embed_documents(list(texts)))

    def query(self, text):
        return _normalised([self._model.embed_query(text)])[0]

    def token_counts(self, words):
        return [len(x) for x in self._encoding.encode_ordinary_batch([f" {w}" for w in words])]


def make_embedder(s: Settings) -> Embedder:
    if s.embedding_provider == "local":
        return LocalEmbedder(s.embedding_model)
    if s.llm_api_key is None:
        raise AppError("A hosted embedding model needs LLM_API_KEY.", "INDEX_UNAVAILABLE")
    return HostedEmbedder(s.embedding_provider, s.embedding_model, s.llm_api_key.get_secret_value(), s.llm_base_url)
