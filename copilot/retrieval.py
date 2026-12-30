"""Find the evidence that matters for a question.

Two rankings are merged: BM25 (exact words, names, issue numbers) and
embeddings (same meaning, different words). BM25 alone needs no credentials.
Vectors are kept in a local file for now. Weekend 3 moves them to pgvector.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Protocol

from copilot.evidence import Evidence

STOP_WORDS = set(
    "a an and are as at be been but by can did do does for from had has have how i if in is it its of on or "
    "our should so that the their there they this to was we were what when where which who why will with would "
    "you".split()
)
RRF_K = 60                       # standard constant for reciprocal rank fusion


class Embedder(Protocol):
    name: str

    def embed_documents(self, docs: list[Evidence]) -> list[list[float]]: ...

    def embed_query(self, question: str) -> list[float]: ...


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)]
            break
    return word[:-1] if word.endswith("e") and len(word) > 4 else word


def tokenize(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP_WORDS]


class Bm25:
    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(tokenize(t)) for t in texts]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.average = sum(self.lengths) / len(self.lengths) if self.lengths else 0.0
        self.df = Counter(word for d in self.docs for word in d)

    def rank(self, query: str) -> list[int]:
        """Indexes of the texts that share a word with the query, best first."""
        scores = {}
        for i, doc in enumerate(self.docs):
            score = 0.0
            for word in set(tokenize(query)):
                if tf := doc.get(word):
                    idf = math.log(1 + (len(self.docs) - self.df[word] + 0.5) / (self.df[word] + 0.5))
                    norm = self.k1 * (1 - self.b + self.b * self.lengths[i] / self.average)
                    score += idf * tf * (self.k1 + 1) / (tf + norm)
            if score:
                scores[i] = score
        return sorted(scores, key=lambda i: -scores[i])


def _cosine(a: list[float], b: list[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / norm if norm else 0.0


class Index:
    def __init__(self, evidence: list[Evidence], embedder: Embedder | None = None,
                 cache_path: str | Path = ".copilot_cache/embeddings.json"):
        self.evidence = evidence
        self.embedder = embedder
        self.bm25 = Bm25([e.text for e in evidence])
        self.vectors = self._embed(Path(cache_path)) if embedder else []

    def _embed(self, cache_path: Path) -> list[list[float]]:
        """Embed each piece once. Unchanged text is read from the cache."""
        try:
            cache = json.loads(cache_path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            cache = {}
        keys = [hashlib.sha256(f"{self.embedder.name}\n{e.title}\n{e.text}".encode()).hexdigest()
                for e in self.evidence]
        missing = {k: e for k, e in zip(keys, self.evidence) if k not in cache}
        if missing:
            cache.update(zip(missing, self.embedder.embed_documents(list(missing.values())), strict=True))
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache))
        return [cache[k] for k in keys]

    def search(self, question: str, k: int = 12) -> list[Evidence]:
        rankings = [self.bm25.rank(question)]
        if self.embedder:
            query = self.embedder.embed_query(question)
            similarity = [_cosine(query, v) for v in self.vectors]
            rankings.append(sorted(range(len(similarity)), key=lambda i: -similarity[i]))
        fused: Counter[int] = Counter()
        for ranking in rankings:
            for position, i in enumerate(ranking[: 4 * k]):
                fused[i] += 1 / (RRF_K + position + 1)
        return [self.evidence[i] for i, _ in fused.most_common(k)]
