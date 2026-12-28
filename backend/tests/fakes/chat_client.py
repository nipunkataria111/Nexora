"""Deterministic scripted chat client for tests/spikes. Mirrors the real client composition so MAF's function loop,
chat middleware and function middleware all run for real. Never imported by production code."""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from agent_framework import (
    BaseChatClient,
    ChatMiddlewareLayer,
    ChatResponse,
    ChatResponseUpdate,
    Content,
    FunctionInvocationLayer,
    Message,
    UsageDetails,
)


@dataclass
class Turn:
    text: str | None = None
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    input_tokens: int | None = 10
    output_tokens: int | None = 5  # None => provider omitted usage
    delay: float = 0.0  # seconds before the provider answers (to force out-of-order completion)
    finish_reason: str | None = None  # why the provider stopped, e.g. "length" (out of output tokens)


class FakeChatClient(FunctionInvocationLayer, ChatMiddlewareLayer, BaseChatClient):
    def __init__(self, script: Sequence[Turn], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.script = list(script)
        self.calls = 0  # number of provider requests actually made
        self.seen_messages: list[list[Message]] = []
        self.seen_options: list[Mapping[str, Any]] = []

    def _inner_get_response(self, *, messages: Sequence[Message], stream: bool, options: Mapping[str, Any], **kwargs: Any):
        if stream:  # MAF's orchestrations run their agents streaming: the same scripted turn, as one update per message
            whole = self._inner_get_response(messages=messages, stream=False, options=options, **kwargs)

            async def updates():
                response = await whole
                for m in response.messages:
                    contents = list(m.contents)
                    if response.usage_details is not None:  # streamed usage travels as a usage content, as real clients send it
                        contents.append(Content.from_usage(response.usage_details, merge_mode="replace"))
                    yield ChatResponseUpdate(
                        contents=contents, role="assistant", model=response.model, finish_reason=response.finish_reason
                    )

            return self._build_response_stream(updates(), response_format=options.get("response_format"))

        async def go() -> ChatResponse:
            turn = self.script[min(self.calls, len(self.script) - 1)]
            if turn.delay:
                await asyncio.sleep(turn.delay)
            self.calls += 1
            self.seen_messages.append(list(messages))
            self.seen_options.append(dict(options))
            contents: list[Content] = []
            if turn.text:
                contents.append(Content.from_text(turn.text))
            for i, (name, args) in enumerate(turn.tool_calls):
                contents.append(Content.from_function_call(call_id=f"call-{self.calls}-{i}", name=name, arguments=args))
            usage = None
            if turn.input_tokens is not None and turn.output_tokens is not None:
                usage = UsageDetails(
                    input_token_count=turn.input_tokens,
                    output_token_count=turn.output_tokens,
                    total_token_count=turn.input_tokens + turn.output_tokens,
                )
            return ChatResponse(
                messages=[Message("assistant", contents)],
                usage_details=usage,
                model="fake-model",
                finish_reason=turn.finish_reason,
            )

        return go()
