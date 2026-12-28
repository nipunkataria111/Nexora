"""What an agent step replies with.

A run can pause in the middle of an agent's turn (a tool approval, or a question for a person). MAF then gives two replies:
what the agent produced up to the pause and, after the resume, only what came later. The text of the first is kept in the
agent's session, which MAF saves in the workflow checkpoint, and is put back in front of the final reply.

An agent that produces nothing has not done its step. The step fails HERE, inside the agent's run, so that no checkpoint holds
the empty reply and resuming the run asks the model again. Codes: `step.output_limit` (the model used all its output tokens
and wrote nothing) and `step.empty_output`.
"""

from agent_framework import AgentContext, AgentMiddleware, Message

from nexus.maf.middleware import RunFailureState
from nexus.maf.workflow import RunTerminatedError

TEXT_BEFORE_PAUSE_KEY = "nexus_text_before_pause"
_OUT_OF_OUTPUT_TOKENS = "length"  # MAF's finish reason when the provider stopped at the output token limit


class AgentReplyMiddleware(AgentMiddleware):
    def __init__(self, state: RunFailureState) -> None:
        self._state = state

    async def process(self, context: AgentContext, call_next) -> None:
        await call_next()
        response = context.result
        if context.stream or response is None:  # workflow runs are not streamed
            return
        saved = context.session.state if context.session is not None else {}
        earlier: list[str] = list(saved.get(TEXT_BEFORE_PAUSE_KEY) or [])
        if response.user_input_requests:  # pausing: keep what was written so far
            written = [m.text for m in response.messages if m.role == "assistant" and m.text]
            saved[TEXT_BEFORE_PAUSE_KEY] = [*earlier, *written]
            return
        saved.pop(TEXT_BEFORE_PAUSE_KEY, None)
        if self._state.code:  # a governance stop (refusal, budget, cancel): the step reports that code, not this one
            return
        if not response.text.strip():
            # Text from before a pause may be the whole result, unless the model was cut off before it could go on.
            if response.finish_reason == _OUT_OF_OUTPUT_TOKENS:
                raise RunTerminatedError("step.output_limit")
            if not "".join(earlier).strip():
                raise RunTerminatedError("step.empty_output")
        if earlier:
            response.messages = [*(Message("assistant", [written]) for written in earlier), *response.messages]
