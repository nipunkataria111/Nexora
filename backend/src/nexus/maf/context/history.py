"""Conversation-history compaction inside ONE agent run (separate from workflow-output compaction; stores nothing).

Only a tool result that is byte for byte the same as an earlier one in the same request is replaced, by a pointer to it. Every
call keeps its result, order is unchanged, and the session's own messages are not modified: the request gets copies.

Separately, another agent's reasoning is left out of the request (`without_foreign_reasoning`): it is provider-private.

MAF's lossy strategies (truncation, sliding window, tool-result collapsing, summarisation, token-budget composition) are not
used: they drop or rewrite content an agent cannot get back until on-demand retrieval exists.
"""

import json

from agent_framework import ChatMiddleware, Content, Message


class DuplicateToolResultStrategy:
    """A MAF `CompactionStrategy`: replaces list entries with copies; the original Message objects are left alone."""

    def __init__(self, min_chars: int) -> None:
        self._min = min_chars

    async def __call__(self, messages: list[Message]) -> bool:
        first: dict[str, str] = {}  # result text -> call id that returned it first
        changed = False
        for position, message in enumerate(messages):
            contents, replaced = [], False
            for content in message.contents:
                result = content.result if content.type == "function_result" else None
                if (
                    not isinstance(result, str)
                    or len(result) < self._min
                    or content.exception is not None
                    or any(item.type != "text" for item in content.items or ())
                ):
                    contents.append(content)
                elif result not in first:
                    first[result] = content.call_id
                    contents.append(content)
                else:
                    contents.append(
                        Content.from_function_result(
                            content.call_id,
                            id=content.id,
                            status=content.status,
                            additional_properties=content.additional_properties,
                            result=f"[identical to the result of the earlier tool call {first[result]}; not repeated]",
                        )
                    )
                    replaced = True
            if replaced:
                changed = True
                messages[position] = Message(
                    message.role,
                    contents,
                    author_name=message.author_name,
                    message_id=message.message_id,
                    additional_properties=message.additional_properties,
                )
        return changed


def without_foreign_reasoning(messages: list[Message], own_name: str) -> list[Message] | None:
    """The messages as THIS agent may replay them, or None when nothing changes.

    Reasoning (`text_reasoning`: a model's own thinking, with provider-private signatures or payloads) belongs to the agent that
    produced it. In a shared history (Magentic, Group Chat, Handoff) another agent's reasoning reaches an agent that may run on
    a different provider, which can refuse it (a thinking block without a valid signature) or misread it. So a message written
    by a DIFFERENT agent is passed on without its reasoning; its text, tool calls and tool results are untouched. A message with
    no author, or this agent's own, is never changed. No provider or model is named: the rule is the content type and the
    author. Originals are not modified; a changed message is a copy, and one left empty is left out."""
    out: list[Message] = []
    changed = False
    for message in messages:
        if message.author_name is None or message.author_name == own_name:
            out.append(message)
            continue
        kept = [c for c in message.contents if c.type != "text_reasoning"]
        if len(kept) == len(message.contents):
            out.append(message)
            continue
        changed = True
        if kept:
            out.append(
                Message(
                    message.role,
                    kept,
                    author_name=message.author_name,
                    message_id=message.message_id,
                    additional_properties=message.additional_properties,
                )
            )
    return out if changed else None


def _result_text(content: Content) -> str:
    result = content.result
    if isinstance(result, str):
        return result
    if result is not None:
        return json.dumps(result, default=str)
    return "".join(item.text or "" for item in content.items or () if item.type == "text")


def with_whole_tool_exchanges(messages: list[Message], own_name: str) -> list[Message] | None:
    """The messages with every tool call of ANOTHER agent either whole (call and result both in the history) or plain text.

    An agent's turn can pause (an approval, a question) and finish in a later pass, so another agent's tool result can reach a
    shared history without its call, or a call without its result. A provider that checks the pairing refuses such a request;
    one that does not, accepts it. Providers are not named: the rule is only that a result needs its call. A result with no
    earlier call is kept as plain text (nothing the agent said is lost); a call that never got a result is left out. Only
    messages written by a different agent are touched; this agent's own tool loop and unauthored messages never are. Originals
    are not modified; a changed message is a copy. Returns None when nothing changes."""
    called: set[str] = set()
    answered = {c.call_id for m in messages for c in m.contents if c.type == "function_result"}
    out: list[Message] = []
    changed = False
    for message in messages:
        foreign = message.author_name is not None and message.author_name != own_name
        contents: list[Content] = []
        touched = False
        for content in message.contents:
            if content.type == "function_call":
                called.add(content.call_id)
                if foreign and content.call_id not in answered:
                    touched = True
                    continue
            elif content.type == "function_result" and foreign and content.call_id not in called:
                touched = True
                contents.append(Content.from_text(f"[result of a tool call]\n{_result_text(content)}"))
                continue
            contents.append(content)
        if not touched:
            out.append(message)
            continue
        changed = True
        if contents:
            role = "assistant" if message.role == "tool" and all(c.type == "text" for c in contents) else message.role
            out.append(
                Message(
                    role,
                    contents,
                    author_name=message.author_name,
                    message_id=message.message_id,
                    additional_properties=message.additional_properties,
                )
            )
    return out if changed else None


class ForeignReasoningMiddleware(ChatMiddleware):
    """Chat pipeline: sends the model a history it can replay whatever provider wrote it: without other agents' reasoning and
    with their tool calls whole (see `without_foreign_reasoning` and `with_whole_tool_exchanges`)."""

    def __init__(self, own_name: str) -> None:
        self._own = own_name

    async def process(self, context, call_next) -> None:
        messages = list(context.messages)
        changed = False
        for rule in (without_foreign_reasoning, with_whole_tool_exchanges):
            fixed = rule(messages, self._own)
            if fixed is not None:
                messages, changed = fixed, True
        if changed:
            context.messages = messages
        await call_next()


class ToolResultDedupeMiddleware(ChatMiddleware):
    def __init__(self, min_chars: int) -> None:
        self._strategy = DuplicateToolResultStrategy(min_chars)

    async def process(self, context, call_next) -> None:
        messages = list(context.messages)
        if await self._strategy(messages):
            context.messages = messages
        await call_next()
