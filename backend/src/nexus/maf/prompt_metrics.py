"""Component-level size of what ONE model call is sent, measured from MAF's provider-neutral structures.

Only numbers and identifiers (workflow read keys, tool names) leave this module: never prompt content, and no content digests.

Two kinds of numbers, never mixed:
* `chars` is measured; `estimated_tokens` is ceil(chars / 4), an ESTIMATE for comparing components. It is not a token count and
  is never scaled to match the provider's.
* `provider_usage` holds the token counts the provider reported for the whole call (None = not reported). Providers do not
  report usage per component.

`components` do not overlap, so they add up to `total`:
  agent_instructions    the agent's own instructions
  other_instructions    instructions or system messages added by anything else
  skill_catalog         the skill list the SkillsProvider appends to the instructions
  preloaded_skill_content  the preloaded-skills section the SkillsProvider appends to the instructions
  skill_content         skill bodies in the prompt (results of `load_skill`)
  tool_definitions      name, description and JSON schema of every offered tool
  request_input         user messages that are not workflow inputs (the run instruction, router label request)
  workflow_inputs       upstream values, one per read key (the `<untrusted-data key=...>` messages of an agent step)
  tool_results          results of every other tool
  conversation_history  earlier assistant turns sent back: text, reasoning text, tool-call names and arguments

None = this component could not be measured for this call (unsupported), which is different from 0 (nothing was sent).
Sizes are of the MAF structures; each provider's wire format and token overhead differ.
"""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from agent_framework import SkillsProvider

from nexus.domain.untrusted import TAG
from nexus.domain.usage import CallUsage
from nexus.maf.skills import PRELOAD_CLOSE, PRELOAD_OPEN

COMPONENTS = (
    "agent_instructions",
    "other_instructions",
    "skill_catalog",
    "preloaded_skill_content",
    "skill_content",
    "tool_definitions",
    "request_input",
    "workflow_inputs",
    "tool_results",
    "conversation_history",
)
CHARS_PER_TOKEN = 4
ESTIMATE_METHOD = "ceil(characters / 4); an estimate, not a provider token count"
_SKILL_MARKER = "<available_skills>"
_WRAPPED = re.compile(rf'\A<{TAG} key="([A-Za-z][A-Za-z0-9_.-]{{0,63}})">\n(.*)\n</{TAG}>\Z', re.DOTALL)

Fingerprint = tuple[str, bytes, int]  # (component, digest, chars): compared in memory only, never exported


def estimated_tokens(chars: int) -> int:
    return (chars + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN


def _size(chars: int | None) -> dict[str, int] | None:
    return None if chars is None else {"chars": chars, "estimated_tokens": estimated_tokens(chars)}


@dataclass(frozen=True)
class PromptMeasurement:
    chars: Mapping[str, int | None]
    workflow_inputs: Mapping[str, int]
    tool_results_by_tool: Mapping[str, int]
    messages: int
    tool_definitions: int
    unmeasured_items: int
    server_side_history: bool  # the provider holds earlier turns, so they are not in this request and are not measured
    fingerprints: Counter

    @property
    def total_chars(self) -> int:
        return sum(v for v in self.chars.values() if v is not None)

    def repeated_from(self, previous: "PromptMeasurement | None") -> dict[str, Any] | None:
        """How much of this call's context was already in the previous call of the same agent instance. Whole items are
        compared (a message part, a tool definition, an instruction block). None for the first call: nothing to compare."""
        if previous is None:
            return None
        by_component: Counter = Counter()
        for (component, _, size), n in (self.fingerprints & previous.fingerprints).items():
            by_component[component] += size * n
        chars, total = sum(by_component.values()), self.total_chars
        return {
            **_size(chars),  # type: ignore[dict-item]
            "share_of_prompt": round(chars / total, 4) if total else None,
            "by_component_chars": dict(by_component),
        }

    def as_dict(self, usage: CallUsage, previous: "PromptMeasurement | None") -> dict[str, Any]:
        reasoning = usage.reasoning_tokens
        return {
            "status": "measured",
            "estimate_method": ESTIMATE_METHOD,
            "components": {name: _size(self.chars[name]) for name in COMPONENTS},
            "workflow_inputs": {k: _size(v) for k, v in self.workflow_inputs.items()},
            "tool_results_by_tool": {k: _size(v) for k, v in self.tool_results_by_tool.items()},
            "total": _size(self.total_chars),
            "messages": self.messages,
            "tool_definitions_count": self.tool_definitions,
            "unmeasured_items": self.unmeasured_items,
            "server_side_history": self.server_side_history,
            "repeated_from_previous_call": self.repeated_from(previous),
            "provider_usage": {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cached_input_tokens": usage.cached_input_tokens,
                "reasoning_tokens": reasoning,
                "reasoning_tokens_status": "reported" if reasoning is not None else "not_reported",
            },
        }


class _Builder:
    def __init__(self) -> None:
        self.chars: dict[str, int | None] = dict.fromkeys(COMPONENTS, 0)
        self.workflow_inputs: Counter = Counter()
        self.tool_results: Counter = Counter()
        self.fingerprints: Counter = Counter()
        self.unmeasured = 0

    def add(self, component: str, value: str, *, identity: str = "") -> None:
        if not value:
            return
        self.chars[component] = (self.chars[component] or 0) + len(value)
        digest = hashlib.sha256(f"{identity}\0{value}".encode("utf-8", "surrogatepass")).digest()
        self.fingerprints[(component, digest, len(value))] += 1


def _json(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)


def _instructions(b: _Builder, sent: Any, own: str | None) -> None:
    """`options["instructions"]` is the agent's instructions followed by what context providers appended."""
    if sent is None:
        return
    if not isinstance(sent, str):
        b.unmeasured += 1
        b.chars["agent_instructions"] = b.chars["skill_catalog"] = b.chars["preloaded_skill_content"] = None
        return
    if own is None or not sent.startswith(own):  # the parts cannot be told apart
        b.add("agent_instructions", sent)
        b.chars["skill_catalog"] = b.chars["preloaded_skill_content"] = None
        return
    b.add("agent_instructions", own)
    added = sent[len(own) :]
    # Carved out first: a skill body may itself mention the catalogue marker. rfind: it may mention the closing tag too.
    start, end = added.find(PRELOAD_OPEN), added.rfind(PRELOAD_CLOSE)
    if 0 <= start < end:
        end += len(PRELOAD_CLOSE)
        block, rest = added[start:end], added[:start] + added[end:]
        if not rest.strip():  # only the separator MAF put in front: it belongs to the block
            block, rest = added, ""
        b.add("preloaded_skill_content", block)
        added = rest
    b.add("skill_catalog" if _SKILL_MARKER in added else "other_instructions", added)


def _tool_definition(tool: Any) -> str:
    if isinstance(tool, Mapping):
        return _json(dict(tool))
    return _json(tool.to_json_schema_spec())


def _content(b: _Builder, role: str, content: Any, calls: dict[str, str], *, may_be_input: bool) -> None:
    kind = content.type
    spoken = "conversation_history" if role == "assistant" else "other_instructions"
    if role == "user":
        spoken = "request_input"
    if kind == "text":
        value = content.text or ""
        wrapped = _WRAPPED.match(value) if role == "user" and may_be_input else None
        if wrapped:
            key = wrapped.group(1)
            b.workflow_inputs[key] += len(value)
            b.add("workflow_inputs", value, identity=key)
        else:
            b.add(spoken, value, identity=role)
    elif kind == "text_reasoning":
        if content.text:
            b.add("conversation_history", content.text, identity="reasoning")
        else:
            b.unmeasured += 1  # e.g. only an opaque provider blob: its size says nothing about tokens
    elif kind == "function_call":
        name = content.name or "unknown"
        calls[content.call_id] = name  # in message order, so a reused call id resolves to its latest call
        arguments = "" if content.arguments is None else _json(content.arguments)
        b.add("conversation_history", name + arguments, identity="call")
    elif kind == "function_result":
        name = calls.get(content.call_id, "unknown")
        items = content.items or []
        b.unmeasured += sum(1 for i in items if i.type != "text")
        value = "" if content.result is None else _json(content.result)
        if name == SkillsProvider.LOAD_SKILL_TOOL_NAME:
            b.add("skill_content", value, identity=name)
        else:
            b.tool_results[name] += len(value)
            b.add("tool_results", value, identity=name)
    else:
        b.unmeasured += 1  # images, files, hosted-tool and approval contents


def count_load_skill_calls(response: Any) -> int:
    """`load_skill` calls requested by ONE model response (history sent back later is not counted again)."""
    return sum(
        1
        for message in getattr(response, "messages", None) or ()
        for c in message.contents
        if c.type == "function_call" and c.name == SkillsProvider.LOAD_SKILL_TOOL_NAME
    )


def measure_prompt(messages: Any, options: Mapping[str, Any] | None, *, agent_instructions: str | None) -> PromptMeasurement:
    """Read-only. May raise on unexpected structures: the caller must treat measurement as optional."""
    if not isinstance(messages, list | tuple):  # never consume an iterator the provider client still needs
        raise TypeError("messages must be a list or tuple")
    options = options or {}
    b = _Builder()
    _instructions(b, options.get("instructions"), agent_instructions)

    tools = options.get("tools") or ()
    if not isinstance(tools, list | tuple):
        tools = (tools,)
    for tool in tools:
        try:
            b.add("tool_definitions", _tool_definition(tool))
        except Exception:  # noqa: BLE001 - one tool that cannot describe itself does not lose the other measurements
            b.unmeasured += 1

    calls: dict[str, str] = {}
    seen_user = False
    for message in messages:
        role = str(message.role)
        for content in message.contents:
            # the first user message is the run instruction (caller text), never a workflow input even if it looks like one
            _content(b, role, content, calls, may_be_input=seen_user)
        seen_user = seen_user or role == "user"

    return PromptMeasurement(
        chars=b.chars,
        workflow_inputs=dict(b.workflow_inputs),
        tool_results_by_tool=dict(b.tool_results),
        messages=len(messages),
        tool_definitions=len(tools),
        unmeasured_items=b.unmeasured,
        server_side_history=bool(options.get("conversation_id")),
        fingerprints=b.fingerprints,
    )


@dataclass
class ComponentTotals:
    """Sum over model calls (character sizes are per request, so content sent twice is counted twice, as it is billed)."""

    measured_calls: int = 0
    unmeasured_calls: int = 0
    chars: Counter = field(default_factory=Counter)
    workflow_inputs: Counter = field(default_factory=Counter)
    unsupported: set = field(default_factory=set)  # components unknown in at least one call: their sum is a lower bound
    total_chars: int = 0
    compared_calls: int = 0
    repeated_chars: int = 0
    unmeasured_items: int = 0
    reasoning_tokens: int = 0  # provider-reported
    reasoning_reported_calls: int = 0
    load_skill_calls: int = 0  # `load_skill` calls the model requested; counted even when the prompt could not be measured

    def add(
        self,
        m: PromptMeasurement | None,
        repeated: Mapping[str, Any] | None,
        usage: CallUsage,
        *,
        load_skill_calls: int = 0,
    ) -> None:
        self.load_skill_calls += load_skill_calls
        if usage.reasoning_tokens is not None:
            self.reasoning_tokens += usage.reasoning_tokens
            self.reasoning_reported_calls += 1
        if m is None:
            self.unmeasured_calls += 1
            return
        self.measured_calls += 1
        for name, value in m.chars.items():
            if value is None:
                self.unsupported.add(name)
            else:
                self.chars[name] += value
        self.workflow_inputs.update(m.workflow_inputs)
        self.total_chars += m.total_chars
        self.unmeasured_items += m.unmeasured_items
        if repeated is not None:
            self.compared_calls += 1
            self.repeated_chars += repeated["chars"]

    def as_dict(self) -> dict[str, Any]:
        measured = self.measured_calls > 0
        return {
            "estimate_method": ESTIMATE_METHOD,
            "measured_calls": self.measured_calls,
            "unmeasured_calls": self.unmeasured_calls,
            "components": {n: _size(self.chars[n]) for n in COMPONENTS} if measured else None,
            "workflow_inputs": {k: _size(v) for k, v in self.workflow_inputs.items()},
            "total": _size(self.total_chars) if measured else None,
            "repeated_from_previous_call": _size(self.repeated_chars) if self.compared_calls else None,
            "compared_calls": self.compared_calls,
            "incomplete_components": sorted(self.unsupported),
            "unmeasured_items": self.unmeasured_items,
            "provider_reasoning_tokens": self.reasoning_tokens if self.reasoning_reported_calls else None,
            "calls_reporting_reasoning_tokens": self.reasoning_reported_calls,
            "load_skill_calls": self.load_skill_calls,
        }
