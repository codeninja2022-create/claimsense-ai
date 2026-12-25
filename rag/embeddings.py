from __future__ import annotations

import hashlib
import math
import re
from os import getenv
from pathlib import Path

from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parents[1] / ".env")


DEFAULT_REAL_DIMENSIONS = 1536
DIMENSIONS = DEFAULT_REAL_DIMENSIONS


class EmbeddingProvider:
    def __init__(self, provider: str | None = None, model: str | None = None, dimensions: int | None = None):
        self.provider = (provider or getenv("EMBEDDING_PROVIDER", "fake")).lower()
        self.model = model or getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
        self.dimensions = dimensions or int(getenv("EMBEDDING_DIMENSIONS", str(DEFAULT_REAL_DIMENSIONS)))
        if self.provider not in {"fake", "openai"}:
            raise ValueError("EMBEDDING_PROVIDER must be fake or openai")

    def embed(self, text: str) -> list[float]:
        if self.provider == "fake":
            return deterministic_embedding(text, self.dimensions)
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("openai package is required for EMBEDDING_PROVIDER=openai") from exc
        client = OpenAI()
        response = client.embeddings.create(model=self.model, input=text)
        vector = response.data[0].embedding
        if len(vector) != self.dimensions:
            raise ValueError(f"Embedding dimension mismatch: got {len(vector)}, expected {self.dimensions}")
        return vector


def deterministic_embedding(text: str, dimensions: int = DEFAULT_REAL_DIMENSIONS) -> list[float]:
    vector = [0.0] * dimensions
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:2], "big") % dimensions
        sign = 1.0 if digest[2] % 2 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector))
    if norm:
        vector = [value / norm for value in vector]
    return vector


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"
