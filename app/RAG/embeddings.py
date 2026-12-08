"""Text -> vector for the semantic half of retrieval.

* `ollama`  - a real embedding model (default nomic-embed-text) on the local Ollama server. Nothing leaves the
              machine, so it is allowed under LLM_MODE=local_only.
* `hashing` - built-in fallback with no download and no server: word and character n-grams hashed into a fixed
              vector. It matches inflections and partial words ("connect" ~ "connection", "spill" ~ "spills")
              but not true synonyms; query expansion (query.py) covers the Hadoop-specific ones.

A corpus records which embedder wrote its vectors; queries against it must use the same one.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from typing import Protocol

import httpx
import numpy as np
from sklearn.feature_extraction.text import HashingVectorizer

from app.rag.config import RagSettings

log = logging.getLogger("logpulse.rag")
HASH_DIM = 2048


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray: ...


def normalise(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return (matrix / np.where(norms == 0, 1, norms)).astype(np.float32)


class HashingEmbedder:
    name = f"hashing-{HASH_DIM}"

    def __init__(self) -> None:
        common = dict(n_features=HASH_DIM, alternate_sign=False, norm=None, lowercase=True)
        self.words = HashingVectorizer(analyzer="word", ngram_range=(1, 2), token_pattern=r"[A-Za-z][A-Za-z0-9_]+",
                                       **common)
        self.chars = HashingVectorizer(analyzer="char_wb", ngram_range=(3, 5), **common)

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, HASH_DIM), dtype=np.float32)
        counts = self.words.transform(texts) * 2.0 + self.chars.transform(texts)
        counts.data = np.log1p(counts.data)  # damp repeated tokens
        return normalise(counts.toarray())


class OllamaEmbedder:
    def __init__(self, base_url: str, model: str, timeout: float) -> None:
        self.url = base_url.rstrip("/") + "/embeddings"   # OpenAI-compatible endpoint
        self.model, self.timeout = model, timeout
        self.name = f"ollama-{model}"

    def embed(self, texts: list[str]) -> np.ndarray:
        vectors: list[list[float]] = []
        with httpx.Client(timeout=self.timeout) as client:
            for start in range(0, len(texts), 64):
                response = client.post(self.url, json={"model": self.model, "input": texts[start:start + 64]})
                response.raise_for_status()
                vectors += [item["embedding"] for item in sorted(response.json()["data"], key=lambda d: d["index"])]
        return normalise(np.asarray(vectors, dtype=np.float32))


@lru_cache(maxsize=1)
def hashing() -> HashingEmbedder:
    return HashingEmbedder()


def for_indexing(cfg: RagSettings) -> Embedder:
    """The best embedder available now. A failing Ollama falls back to hashing rather than failing the index."""
    if cfg.embedder in ("auto", "ollama") and cfg.ollama_url:
        candidate = OllamaEmbedder(cfg.ollama_url, cfg.embed_model, cfg.embed_timeout)
        try:
            candidate.embed(["probe"])
            return candidate
        except Exception as error:  # not installed, model not pulled, server down
            level = logging.WARNING if cfg.embedder == "ollama" else logging.DEBUG
            log.log(level, "Ollama embeddings unavailable (%s); using hashing embeddings", type(error).__name__)
    return hashing()


def by_name(name: str, cfg: RagSettings) -> Embedder | None:
    """The embedder a corpus was indexed with, or None if it cannot be used now."""
    if name == hashing().name:
        return hashing()
    if name.startswith("ollama-") and cfg.ollama_url:
        return OllamaEmbedder(cfg.ollama_url, name.removeprefix("ollama-"), cfg.embed_timeout)
    return None
