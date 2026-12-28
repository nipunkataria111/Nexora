"""Hybrid ranking over chunks (pure): exact terms first, then keywords, with similarity scores when an embedding model is
configured.

A query that names identifiers, numbers, dates or quoted phrases is answered ONLY by text that contains them: a similar-looking
passage is never offered as if it held the value.
"""

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

_QUOTED = re.compile(r"\"([^\"\n]{2,200})\"|`([^`\n]{2,200})`")
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")
_AMOUNT = re.compile(r"[$€£₹]\s?\d[\d.]*|\b\d[\d.]*\s?%")
_IDENTIFIER = re.compile(r"\b(?:[A-Za-z]+_\w+|[a-z]+[A-Z]\w*|[A-Za-z]\w*\.[A-Za-z_]\w+|[A-Z]{2,}-\d+|[A-Za-z]+\d[\w-]*)\b")
# a lone digit ("top 3 risks") is a count, not a value to look up
_NUMBER = re.compile(r"(?<![\w.])(?:\d{2,}(?:\.\d+)*|\d(?:\.\d+)+)(?![\w])")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")
_WORD = re.compile(r"[^\W_]+")  # letters and digits of any script
_STOP = frozenset(
    "a an and are as at be by for from how in is it its of on or that the this to was what when where which who why with".split()
)
MIN_COVERAGE = 0.34  # share of a query's words a chunk must hold to count as a keyword match


@dataclass(frozen=True)
class Hit:
    index: int  # position of the chunk in the searched list
    match_type: str  # "exact" | "keyword" | "semantic" | "hybrid"
    score: float


@dataclass(frozen=True)
class Ranking:
    hits: tuple[Hit, ...]
    missing_terms: tuple[str, ...] = ()  # exact terms that no chunk contains
    related: tuple[int, ...] = ()  # only when an exact search failed: places that discuss the other words
    method: str = "keyword"


def _normalise(text: str) -> str:
    return _THOUSANDS.sub("", text).casefold()


def required_terms(task: str) -> tuple[str, ...]:
    """Identifiers, dates and amounts a task names: specific enough that an excerpt must not leave them out."""
    task = _THOUSANDS.sub("", task)
    found = [m.group(0) for pattern in (_DATE, _AMOUNT, _IDENTIFIER) for m in pattern.finditer(task)]
    return tuple(dict.fromkeys(found))


def exact_terms(query: str) -> tuple[str, ...]:
    query = _THOUSANDS.sub("", query)
    found = [m.group(1) or m.group(2) for m in _QUOTED.finditer(query)]
    rest = _QUOTED.sub(" ", query)
    for pattern in (_DATE, _AMOUNT, _IDENTIFIER, _NUMBER):
        found += [m.group(0) for m in pattern.finditer(rest)]
        rest = pattern.sub(" ", rest)
    return tuple(dict.fromkeys(found))


def contains(text: str, term: str) -> bool:
    """Whole-term match: `10` is not found in `100` or `3.10`, `id` is not found in `paid`."""
    needle = _normalise(term)
    before = r"(?<![\w.])" if needle[:1].isalnum() else ""
    after = r"(?!\w|\.\d)" if needle[-1:].isalnum() else ""
    return re.search(before + re.escape(needle) + after, _normalise(text)) is not None


@lru_cache(maxsize=100_000)
def _stem(word: str) -> str:
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            word = word[: -len(suffix)] + ("y" if suffix == "ies" else "")
            break
    return word[:-1] if len(word) > 3 and word.endswith("e") else word  # price, prices and pricing are one word


def words(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(_normalise(text)) if w not in _STOP]


def _bm25(query: Sequence[str], documents: Sequence[Counter]) -> list[float]:
    lengths = [sum(d.values()) for d in documents]
    average = (sum(lengths) / len(documents)) or 1
    scores = [0.0] * len(documents)
    wanted = set(query)
    for word in wanted:
        holding = sum(1 for d in documents if word in d)
        if not holding:
            continue
        weight = math.log(1 + (len(documents) - holding + 0.5) / (holding + 0.5))
        for i, d in enumerate(documents):
            if count := d[word]:
                scores[i] += weight * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * lengths[i] / average))
    return [s if len(wanted & set(documents[i])) >= len(wanted) * MIN_COVERAGE else 0.0 for i, s in enumerate(scores)]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=False)) / norm if norm else 0.0


def rank(
    query: str,
    texts: Sequence[str],
    titles: Sequence[str],
    similarity: Sequence[float] | None = None,
    min_similarity: float = 0.0,
) -> Ranking:
    if not texts:
        return Ranking(())
    documents = [Counter(words(f"{title} {title} {text}")) for title, text in zip(titles, texts, strict=True)]
    keyword = _bm25(words(query), documents)
    terms = exact_terms(query)
    if terms:
        held = [[t for t in terms if contains(f"{titles[i]}\n{text}", t)] for i, text in enumerate(texts)]
        missing = tuple(t for t in terms if not any(t in h for h in held))
        hits = sorted(
            (Hit(i, "exact", len(h) / len(terms)) for i, h in enumerate(held) if h),
            key=lambda x: (-x.score, -keyword[x.index], x.index),
        )
        related = () if hits else tuple(sorted((i for i, s in enumerate(keyword) if s), key=lambda i: -keyword[i])[:5])
        return Ranking(tuple(hits), missing, related, "exact")
    by_keyword = sorted((i for i, s in enumerate(keyword) if s), key=lambda i: -keyword[i])
    by_meaning: list[int] = []
    if similarity is not None:
        by_meaning = sorted((i for i, s in enumerate(similarity) if s >= min_similarity), key=lambda i: -similarity[i])
    fused: Counter = Counter()
    for order in (by_keyword, by_meaning):  # reciprocal rank fusion: the two scores are not comparable
        for position, i in enumerate(order):
            fused[i] += 1 / (60 + position)
    hits = []
    for i, score in sorted(fused.items(), key=lambda x: (-x[1], x[0])):
        kind = "hybrid" if i in by_keyword and i in by_meaning else ("keyword" if i in by_keyword else "semantic")
        hits.append(Hit(i, kind, round(score * 30, 3)))
    return Ranking(tuple(hits), method="hybrid" if similarity is not None else "keyword")
