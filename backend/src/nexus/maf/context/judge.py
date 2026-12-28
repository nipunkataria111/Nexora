"""What may justify leaving something out beyond shared words: meaning (an embedding model), a model that names the needed
parts, or the receiving model being able to fetch the rest. Word matching alone is enough only where a project says so
(`context_relevance_guard=lexical`).

Both judges only ADD parts to what is delivered; neither can remove a lexically relevant one.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import structlog

from nexus.domain.context_settings import ContextSettings
from nexus.maf.context import planner, requirements
from nexus.maf.context.model_assist import Full, ModelAssist, Record
from nexus.maf.context.policy import ConsumerProfile
from nexus.maf.context.search import words

log = structlog.get_logger()
_TASK_QUERY_CHARS = 2000
Ranges = list[tuple[str, int, int]]  # (version id, start, end)
# (queries, agent id, step key, docs) -> query -> passages found by meaning
Semantic = Callable[[Sequence[str], str, str, Sequence[planner.Doc]], Awaitable[Mapping[str, Ranges]]]


def omission_justified(cfg: ContextSettings, judged: bool, recoverable: bool) -> bool:
    if judged or cfg.relevance_guard == "lexical":
        return True
    return cfg.relevance_guard == "recoverable" and recoverable


async def by_meaning(
    semantic: Semantic | None,
    wanted: Sequence[requirements.Requirement],
    docs: Sequence[planner.Doc],
    task: str,
    cfg: ContextSettings,
    agent_id: str,
    step_key: str,
) -> tuple[dict[str, Ranges], bool | None]:
    """(passages per query, succeeded). None = not available here. Exact terms are never searched by meaning."""
    if semantic is None or cfg.retrieval_strategy != "hybrid":
        return {}, None
    queries = list(dict.fromkeys([task[:_TASK_QUERY_CHARS], *(r.text for r in wanted if not r.terms)]))
    try:
        return dict(await semantic(queries, agent_id, step_key, docs)), True
    except Exception as e:  # noqa: BLE001 - the other safeguards then decide
        log.warning("semantic_relevance_failed", step_key=step_key, error_type=type(e).__name__)
        return {}, False


async def ask_model(
    assist: ModelAssist,
    docs: Sequence[planner.Doc],
    record: Record,
    consumers: Sequence[ConsumerProfile],
    request: str,
    task: str,
    over: bool,
) -> tuple[dict[str, frozenset[int]], str | None]:
    """(parts per version the compaction model says the task needs, why it could not say)."""
    try:
        return await assist.choose(docs, record, consumers, request, task, over), None
    except Full as why:
        return {}, str(why)


def conflicting_lines(docs: Sequence[planner.Doc], wanted: Sequence[requirements.Requirement]) -> list[dict[str, Any]]:
    """Both sides of a contradiction that bears on this task are delivered, so the agent can see it rather than one half."""
    asked = frozenset(w for r in wanted for w in r.words)
    found = [
        c
        for c in requirements.contradictions([x.content for x in docs])
        if asked & frozenset(words(str(c["label"])))
        or any(str(c["label"]) in x.content[a:b].casefold() for x in docs for a, b in x.kept)
    ]
    labels = [str(c["label"]) for c in found]
    for doc in docs:
        doc.kept += [(s.start, s.end) for s in doc.parts if any(x in doc.content[s.start : s.end].casefold() for x in labels)]
    return found
