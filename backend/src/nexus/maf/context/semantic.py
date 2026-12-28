"""Semantic matching of a task against originals, used only when an embedding model is configured. Passages are the retrieval
index's chunks, so every hit is a stable character range. Vectors are held in memory for the run."""

from collections.abc import Mapping, Sequence

from nexus.maf.context.chunks import build_index
from nexus.maf.context.embeddings import Embedder
from nexus.maf.context.judge import Ranges, Semantic
from nexus.maf.context.planner import Doc
from nexus.maf.context.search import cosine

_TOP = 2  # per query and step


def semantic_search(embedder: Embedder, min_similarity: float, chunk_chars: int = 2000) -> Semantic:
    passages: dict[str, list[tuple[int, int, list[float]]]] = {}  # version id -> (start, end, vector)

    async def find(queries: Sequence[str], agent_id: str, step_key: str, docs: Sequence[Doc]) -> Mapping[str, Ranges]:
        for d in docs:
            if d.version_id not in passages:
                chunks = build_index(d.content, chunk_chars).chunks
                texts = [f"{c.title}\n{d.content[c.start : c.end]}" for c in chunks]
                vectors, _ = await embedder.embed(texts, agent_id=agent_id, step_key=step_key)
                passages[d.version_id] = [(c.start, c.end, v) for c, v in zip(chunks, vectors, strict=True)]
        wanted, _ = await embedder.embed(list(queries), agent_id=agent_id, step_key=step_key)
        found: dict[str, Ranges] = {}
        for query, vector in zip(queries, wanted, strict=True):
            scored = [(cosine(vector, v), d.version_id, a, b) for d in docs for a, b, v in passages[d.version_id]]
            found[query] = [(i, a, b) for score, i, a, b in sorted(scored, reverse=True)[:_TOP] if score >= min_similarity]
        return found

    return find
