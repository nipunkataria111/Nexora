"""Workflow shared by both processes: ask a human (request_info) then finish. Includes an app dataclass."""
from dataclasses import dataclass

from agent_framework import (
    Executor,
    WorkflowBuilder,
    WorkflowContext,
    handler,
    register_checkpoint_type,
    response_handler,
)


@dataclass
class Question:
    text: str
    options: list[str]


@dataclass
class Answer:
    value: str


for _t in (Question, Answer):
    register_checkpoint_type(_t)
ALLOWED = [f"{_t.__module__}:{_t.__qualname__}" for _t in (Question, Answer)]
NAME = "s02:v1"


class Asker(Executor):
    def __init__(self) -> None:
        super().__init__(id="asker")

    @handler
    async def start(self, msg: str, ctx: WorkflowContext) -> None:
        ctx.set_state("topic", msg)  # state must survive the restart
        await ctx.request_info(Question(text=f"Pick for {msg}", options=["a", "b"]), Answer)

    @response_handler
    async def got(self, original: Question, response: Answer, ctx: WorkflowContext[None, str]) -> None:
        topic = ctx.get_state("topic")
        await ctx.yield_output(f"{topic}|{original.text}|{response.value}")


def build(storage):
    return WorkflowBuilder(name=NAME, start_executor=Asker(), checkpoint_storage=storage).build()
