"""Text -> vector for incident memory.

A deterministic hashed bag-of-words (unigrams + bigrams, signed feature hashing, L2-normalised).
No model, no network, no rate limit: the same text always gives the same vector, so memory
behaves reproducibly in tests and in the benchmark. The `Embedder` protocol is the seam for a
real embedding model later (through the LLM gateway).

Tokens that identify one specific incident rather than its kind are dropped: commit shas, config
refs and bare numbers. "commit 204dab0 divides by zero" and "commit 61ac245 divides by zero" are
the same kind of incident.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from itertools import pairwise
from typing import Protocol

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "then",
        "there",
        "this",
        "to",
        "was",
        "were",
        "which",
        "while",
        "with",
        "without",
        "after",
        "before",
        "when",
    ]
)
HEX_SHA = re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b")
CONFIG_REF = re.compile(r"\bconfig-[0-9a-f]+\b")
WORD = re.compile(r"[a-z][a-z0-9_]+")


class Embedder(Protocol):
    dim: int

    def embed(self, text: str) -> list[float]: ...


def tokenize(text: str) -> list[str]:
    text = CONFIG_REF.sub(" config ", text.lower())
    text = HEX_SHA.sub(" ", text)
    words = [w for w in WORD.findall(text) if w not in STOPWORDS]
    return [*words, *(f"{a} {b}" for a, b in pairwise(words))]


class HashingEmbedder:
    def __init__(self, dim: int = 256) -> None:
        self.dim = dim

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for token, count in Counter(tokenize(text)).items():
            h = int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8).digest(), "big")
            sign = 1.0 if (h >> 63) & 1 else -1.0
            vec[h % self.dim] += sign * (1.0 + math.log(count))
        norm = math.sqrt(sum(x * x for x in vec))
        return [x / norm for x in vec] if norm else vec


def cosine(a: list[float], b: list[float]) -> float:
    """Dot product; vectors from `embed` are already unit length (or all zero)."""
    return sum(x * y for x, y in zip(a, b, strict=True))
