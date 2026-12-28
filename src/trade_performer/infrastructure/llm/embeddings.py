"""Embedding adapters. The local model needs no key and sends nothing outside this computer."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from functools import cached_property
from pathlib import Path
from typing import Protocol

import numpy as np

from trade_performer.application.errors import AppError
from trade_performer.infrastructure.config.settings import ROOT, Settings

# Models that fastembed can run but does not list: the length of their vectors, and the text that they need before a question
MORE_MODELS = {"Snowflake/snowflake-arctic-embed-m-v1.5": (768, "Represent this sentence for searching relevant passages: ")}


class Embedder(Protocol):
    name: str

    def documents(self, texts: Sequence[str]) -> np.ndarray: ...

    def query(self, text: str) -> np.ndarray: ...

    def token_counts(self, words: Sequence[str]) -> list[int]: ...


def _normalised(vectors) -> np.ndarray:
    a = np.asarray(list(vectors), dtype="float32")
    return a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-12)


class LocalEmbedder:
    """`model` is a name that fastembed knows, one of MORE_MODELS, or a folder with a model from notebooks/fine_tune_search_model.ipynb."""

    def __init__(self, model: str, cache_dir: Path = ROOT / ".local" / "models"):
        self._model_name, self._cache, self._folder = model, cache_dir, ROOT / model
        self._tuned = (self._folder / "onnx" / "model.onnx").exists()
        # The name is stored with the index. With the version in it, the app sees that the index belongs to another version of the model.
        self.name = f"local:{self._folder.name}@{self.revision}" if self._tuned else f"local:{model}"

    @cached_property
    def _model(self):
        from fastembed import TextEmbedding
        from fastembed.common.model_description import ModelSource, PoolingType
        if self._tuned:
            name, options = self.name, {"specific_model_path": str(self._folder)}
            size = json.loads((self._folder / "config.json").read_text(encoding="utf-8"))["hidden_size"]
        else:
            name, options = self._model_name, {"cache_dir": str(self._cache)}
            size = MORE_MODELS.get(name, (None, ""))[0]
        if size and name not in {m["model"] for m in TextEmbedding.list_supported_models()}:
            TextEmbedding.add_custom_model(name, pooling=PoolingType.CLS, normalization=True, sources=ModelSource(hf=name), dim=size)
        return TextEmbedding(name, **options)

    @cached_property
    def revision(self) -> str:
        """The Hugging Face commit of the model files, or the fingerprint of a fine-tuned model."""
        if self._tuned:
            return hashlib.sha256((self._folder / "onnx" / "model.onnx").read_bytes()).hexdigest()[:12]
        return Path(self._model.model._model_dir).name

    @cached_property
    def _query_prefix(self) -> str:
        """The text that some models need before a question. Without it they find less. A model folder says which text that is."""
        if not self._tuned:
            return MORE_MODELS.get(self._model_name, (None, ""))[1]
        path = self._folder / "config_sentence_transformers.json"
        return (json.loads(path.read_text(encoding="utf-8")).get("prompts") or {}).get("query") or "" if path.exists() else ""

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
        return _normalised(self._model.query_embed(self._query_prefix + text))[0]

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
