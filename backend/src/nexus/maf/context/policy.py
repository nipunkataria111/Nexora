"""How much room upstream data has, what an excerpt costs, and what each receiving agent can do. Thresholds that can differ per
project or step are in `domain/context_settings`; no model call is ever made to decide."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from nexus.domain.context_settings import ContextSettings
from nexus.maf.prompt_metrics import estimated_tokens

# retrieval tool definition plus its instruction line, as sent with every request that may retrieve
RETRIEVAL_TOOL_TOKENS = 280


@dataclass(frozen=True)
class CompactionPolicy:
    overhead_margin: float  # leaving out must be able to save this many times what choosing costs
    excerpt_chars: int  # how much of each part the compaction model sees
    reserve_ratio: float  # share of the context window kept free for the tool loop, history and provider framing
    shared_block_min_chars: int
    dependency_budget_tokens: int | None = None  # an additional cap on all upstream data

    @classmethod
    def from_settings(cls, s: Any) -> "CompactionPolicy":
        return cls(
            overhead_margin=s.context_compaction_overhead_margin,
            excerpt_chars=s.context_compaction_excerpt_chars,
            reserve_ratio=s.context_compaction_reserve_ratio,
            shared_block_min_chars=s.context_compaction_shared_block_min_chars,
            dependency_budget_tokens=s.context_compaction_dependency_budget_tokens,
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ConsumerProfile:
    """What one receiving agent brings to its own request."""

    agent_id: str
    instructions: str
    context_tokens: int
    max_output_tokens: int
    fixed_chars: int = 0  # tool definitions and skill text
    retrieval_calls: int = 0  # 0 = no model-initiated retrieval for this agent
    tools: bool | None = None  # whether the model is known to call tools; nothing records it today, so None
    name: str = ""  # the agent's name, used only to check that sources of its task agree


def _fixed_chars(spec: Any) -> int:
    tools = sum(len(json.dumps([t["name"], t.get("description"), t.get("parameters_schema")], default=str)) for t in spec.tools)
    return tools + sum(len(s.body if s.preload else f"{s.name}{s.description}") for s in spec.skills)


def _retrieval_calls(spec: Any, max_calls: int, reserved_name: str) -> int:
    """Each retrieval round costs a model turn: leave the agent at least one to start and one to answer. A tool of the
    agent's own with the same name keeps its name, and retrieval is then not offered."""
    if any(t["name"].lower() == reserved_name for t in spec.tools):
        return 0
    return max(0, min(max_calls, spec.resolved.max_turns - 2))


def consumer_profiles(
    specs: Mapping[str, Any],
    *,
    max_retrieval_calls: int = 0,
    retrieval_tool: str = "",
) -> dict[str, ConsumerProfile]:
    """`specs`: the run's AgentSpecs by agent id (instructions and limits come from the run's snapshot)."""
    return {
        agent_id: ConsumerProfile(
            agent_id,
            s.instructions,
            s.resolved.context_tokens,
            s.resolved.max_output_tokens,
            _fixed_chars(s),
            _retrieval_calls(s, max_retrieval_calls, retrieval_tool) if max_retrieval_calls else 0,
            name=s.name,
        )
        for agent_id, s in specs.items()
    }


def dependency_budget(policy: CompactionPolicy, consumers: Sequence[ConsumerProfile], request: str) -> int | None:
    """Tokens (estimated) left for upstream data: the tightest of the step's agents. None = nothing to measure against."""
    rooms = [
        int(c.context_tokens * (1 - policy.reserve_ratio))
        - c.max_output_tokens
        - estimated_tokens(len(c.instructions) + c.fixed_chars + len(request))
        for c in consumers
    ]
    if policy.dependency_budget_tokens is not None:
        rooms.append(policy.dependency_budget_tokens)
    return max(0, min(rooms)) if rooms else None


def expected_overhead(
    cfg: ContextSettings, *, tool: bool, omitted_tokens: int, delivered_tokens: int = 0, offered: bool = False
) -> int:
    """Tokens an excerpt is expected to cost per consumer beyond its own text: the tool's definition and instruction, the share
    of what was omitted that tends to be fetched back, and the same share of one more model call, which sends the context
    again. Backend-retrieved text is already part of the excerpt."""
    if not tool:
        return 0
    definition = 0 if offered else RETRIEVAL_TOOL_TOKENS  # one definition serves every dependency of a step
    again = RETRIEVAL_TOOL_TOKENS + delivered_tokens
    return definition + int((omitted_tokens + again) * cfg.retrieval_expected_ratio)
