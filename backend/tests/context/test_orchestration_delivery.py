"""Magentic through the context boundary: originals kept apart from what is sent, task-aware selection of other participants'
replies, binding constraints kept, omitted parts retrievable, the same policies as a graph step, and resume. In-memory store,
scripted models, no database."""

import json
import re

import pytest
from agent_framework import Agent, InMemoryCheckpointStorage, Message

from nexus.maf.context.boundary import ContextBoundary, Reply
from nexus.maf.context.engine import ContextEngine, Dependency
from nexus.maf.context.orchestration import EVENT, OrchestrationContext, reply_key
from nexus.maf.context.provider import RetrievalContextProvider
from nexus.maf.middleware import RunFailureState
from nexus.maf.orchestrations import compile_orchestration, input_messages, run_orchestration
from nexus.maf.tools import AuthorizingFunctionMiddleware, compile_tool
from tests.context.support import (
    FINANCE,
    MemoryStore,
    ReasoningClient,
    compactor,
    config,
    consumer,
    definition,
    filler,
    report,
    service,
)
from tests.fakes.chat_client import FakeChatClient, Turn
from tests.maf.test_orchestrations import Gate, tool

TASK = "Calculate year-over-year revenue growth."
LEXICAL = config(relevance_guard="lexical")  # no tools and no judge: omission on words alone must be opted into
STEP = "team"
TEAM = {
    "entryStepKey": STEP,
    "inputDefinitions": {"brief": {"type": "string"}},
    "steps": [
        {
            "key": STEP,
            "type": "magentic",
            "participants": [{"agentId": "researcher", "responsibility": "research"}, {"agentId": "analyst"}],
            "managerAgentId": "manager",
            "reads": ["brief"],
            "writes": ["answer"],
            "maxRounds": 6,
            "maxStalls": 2,
        },
        {"key": "end", "type": "terminal", "reads": ["answer"]},
    ],
    "edges": [{"from": STEP, "to": "end"}],
}


def boundary(store: MemoryStore, settings=LEXICAL, *profiles) -> ContextBoundary:
    comp = compactor(store, *(profiles or (consumer("analyst", tools=False, calls=0),)), settings=settings)
    return ContextBoundary(ContextEngine(store), comp)


class Events:
    def __init__(self):
        self.items: list[tuple[str, str | None, dict]] = []

    async def __call__(self, kind, agent_id, data):
        self.items.append((kind, agent_id, data))

    def of(self, kind):
        return [(a, d) for k, a, d in self.items if k == kind]


def reply(author: str, text: str) -> Message:
    return Message("assistant", [text], author_name=author)


def context(store: MemoryStore, events: Events | None = None, settings=LEXICAL) -> OrchestrationContext:
    ctx = OrchestrationContext(STEP, boundary(store, settings), events)
    ctx.register("researcher", "researcher")
    ctx.register("analyst", "analyst")
    return ctx


def growth(prompt: str) -> str:
    previous = re.search(r"Previous-year revenue: ₹(\d+)", prompt)
    current = re.search(r"^Revenue: ₹(\d+)", prompt, re.MULTILINE)
    if not previous or not current:
        return "I cannot determine the growth: a required value is missing."
    p, c = int(previous[1]), int(current[1])
    return f"Revenue growth is {(c - p) * 100 // p}% (₹{p} lakh to ₹{c} lakh)."


# -- one delivery --------------------------------------------------------------------------------------------------------------


async def test_another_participants_reply_is_kept_whole_and_sent_selected_for_the_task():
    store, events = MemoryStore(), Events()
    ctx = context(store, events)
    incoming = [reply("researcher", FINANCE), Message("user", [TASK])]
    out = await ctx.deliver("analyst", incoming)

    (row,) = store.rows.values()
    assert row.content == FINANCE and row.step_key == STEP and row.agent_id == "researcher"  # the original, complete
    sent = out[0].text
    assert "Previous-year revenue: ₹40 lakh" in sent and "Revenue: ₹50 lakh" in sent
    assert sent.count("narrative continues") < FINANCE.count("narrative continues")
    assert len(out[0].text) < len(FINANCE) and out[0].role == "user" and "<untrusted-data" in sent
    assert out[1] is incoming[1]  # the manager's instruction is as MAF built it

    ((agent, data),) = events.of(EVENT)
    (dep,) = data["dependencies"]
    assert agent == "analyst" and dep["strategy"] in ("handoff_excerpt", "handoff_lazy") and dep["omitted_sections"]
    assert data["selected"] == 1 and data["delivered_tokens"] < data["original_tokens"]
    assert dep["source_output_version_ids"] == [str(row.id)] and dep["output_hashes"] == [row.content_hash]


async def test_binding_constraints_and_decisions_stay_even_when_the_task_does_not_mention_them():
    constraint = "The launch must never exceed a budget of ₹5 lakh."
    decision = "Decision: the shop will not open on Sundays."
    text = report(("Overview", "Annual picture."), ("Rules", f"{constraint}\n{decision}"), ("Staffing", filler("staffing")),
                  ("Premises", filler("premises")), ("History", filler("history")), ("Outlook", filler("outlook")))  # fmt: skip
    ctx = context(MemoryStore())
    (out, _) = await ctx.deliver("analyst", [reply("researcher", text), Message("user", ["Summarise the premises."])])
    assert constraint in out.text and decision in out.text and len(out.text) < len(text)


async def test_a_reply_nothing_is_omitted_from_is_the_message_maf_built():
    store, events = MemoryStore(), Events()
    ctx = context(store, events)
    incoming = [reply("researcher", "Revenue: ₹50 lakh."), Message("user", [TASK])]
    out = await ctx.deliver("analyst", incoming)
    assert out[0] is incoming[0] and out == incoming  # untouched, same objects
    assert len(store.rows) == 1  # still kept as an original
    assert events.of(EVENT)[0][1]["selected"] == 0


async def test_only_text_replies_of_other_participants_are_selected():
    ctx = context(MemoryStore())
    call = Message(
        "assistant",
        ["calling", __import__("agent_framework").Content.from_function_call(call_id="c", name="t", arguments={})],
        author_name="researcher",
    )
    own = reply("analyst", FINANCE)  # the participant's own earlier words
    manager = Message("assistant", [FINANCE], author_name="magentic_manager")
    stranger = Message("assistant", [FINANCE])  # no author: who wrote it is unknown
    incoming = [call, own, manager, stranger, Message("user", [TASK])]
    out = await ctx.deliver("analyst", incoming)
    assert out == incoming and all(a is b for a, b in zip(out, incoming, strict=True))


async def test_full_delivery_mode_sends_the_replies_as_written_but_still_keeps_them():
    store, events = MemoryStore(), Events()
    ctx = context(store, events, settings=config(delivery_mode="full"))
    incoming = [reply("researcher", FINANCE), Message("user", [TASK])]
    assert await ctx.deliver("analyst", incoming) == incoming
    assert [r.content for r in store.rows.values()] == [FINANCE]
    assert events.of(EVENT)[0][1]["dependencies"][0]["strategy"] == "full"


async def test_a_failing_selection_leaves_the_conversation_as_maf_built_it():
    class Broken(ContextBoundary):
        async def for_replies(self, *a, **k):
            raise RuntimeError("boom")

    ctx = OrchestrationContext(STEP, Broken(ContextEngine(MemoryStore()), None))
    ctx.register("researcher", "researcher")
    middleware = ctx.middleware("analyst")
    incoming = [reply("researcher", FINANCE), Message("user", [TASK])]

    class Ctx:
        messages = incoming

    async def next_():
        pass

    await middleware.process(Ctx, next_)  # type: ignore[arg-type]
    assert Ctx.messages is incoming


async def test_the_same_reply_is_kept_once_however_many_participants_are_sent_it():
    store = MemoryStore()
    ctx = context(store)
    for _ in range(3):
        await ctx.deliver("analyst", [reply("researcher", FINANCE), Message("user", [TASK])])
    await ctx.keep("researcher", [reply("researcher", FINANCE)])
    assert len(store.rows) == 1


# -- the same policies as a graph step ---------------------------------------------------------------------------------------


async def test_graph_and_orchestration_decide_identically_for_the_same_output_and_task():
    store = MemoryStore()
    b = boundary(store)
    ref = await store.record("research", "researcher", FINANCE)  # the graph step's output, with its state link
    state = {"findings": FINANCE, "__handoff__.findings": {"outputs": [ref], "value_hash": ref["content_hash"]}}
    graph = await b.for_state("analyse", ["analyst"], TASK, ["findings"], state.get, state.__setitem__, str)
    replies = await b.for_replies("analyse", ["analyst"], TASK, [Reply("findings", FINANCE, "researcher", "research")])
    (g,), (r,) = graph, [replies]
    assert g[0].sent is not None and g[0].sent == r[0].sent
    assert (
        g[0].report["strategy"] == r[0].report["strategy"] and g[0].report["omitted_sections"] == r[0].report["omitted_sections"]
    )


async def test_a_resumed_orchestration_decides_the_same_again_from_the_stored_originals():
    store = MemoryStore()
    incoming = lambda: [reply("researcher", FINANCE), Message("user", [TASK])]  # noqa: E731
    first = await context(store).deliver("analyst", incoming())
    again = await context(store).deliver("analyst", incoming())  # a new process: no memory of the first
    assert [m.text for m in first] == [m.text for m in again]
    assert len(store.rows) == 1 and reply_key("researcher", FINANCE) in first[0].text  # same name, same grant


# -- what was left out stays retrievable -------------------------------------------------------------------------------------


async def test_omitted_parts_are_retrievable_by_the_participant_it_was_sent_to():
    store = MemoryStore()
    tools = config(relevance_guard="recoverable")
    ctx = OrchestrationContext(STEP, boundary(store, tools, consumer("analyst", tools=True)))
    ctx.register("researcher", "researcher")
    ctx.register("analyst", "analyst")
    other = "Describe the premises."  # does not need the figures
    (out, _) = await ctx.deliver("analyst", [reply("researcher", FINANCE), Message("user", [other])])
    grant = out.additional_properties["nexus_retrieval"]
    assert grant["accumulate"] and not grant["source"]["complete"]

    defn = definition([{"key": STEP, "type": "magentic", "participants": [], "managerAgentId": "m"}], [])
    svc = service(store, defn)
    spent: dict = {}
    got = await svc.retrieve(
        step_key=STEP, agent_id="analyst",
        grant={"sources": {grant["key"]: grant["source"]}, "budget_tokens": 6000, "max_calls": 4, "max_tokens_per_call": 2000},
        spent=spent, source=grant["key"], query='"Previous-year revenue"',
    )  # fmt: skip
    assert got.status in ("found", "partial") and "Previous-year revenue: ₹40 lakh" in got.text
    # the grant names only what the backend gave this agent: another step, or a name it was not given, finds nothing
    other_step = await svc.retrieve(
        step_key="elsewhere", agent_id="analyst",
        grant={"sources": {grant["key"]: grant["source"]}, "budget_tokens": 6000, "max_calls": 4}, spent={},
        source=grant["key"], query="revenue",
    )  # fmt: skip
    assert other_step.status == "unavailable"
    denied = await svc.retrieve(
        step_key=STEP, agent_id="analyst",
        grant={"sources": {grant["key"]: grant["source"]}, "budget_tokens": 6000, "max_calls": 4}, spent={},
        source="researcher.deadbeef", query="revenue",
    )  # fmt: skip
    assert denied.status == "denied"


# -- through MAF's Magentic workflow -----------------------------------------------------------------------------------------


def ledger(done: bool, who: str, instruction: str) -> Turn:
    item = lambda a: {"reason": "r", "answer": a}  # noqa: E731
    return Turn(
        text=json.dumps(
            {
                "is_request_satisfied": item(done),
                "is_in_loop": item(False),
                "is_progress_being_made": item(True),
                "next_speaker": item(who),
                "instruction_or_question": item(instruction),
            }
        )
    )


class Runtime:
    def __init__(self, clients, retrieval=None, tools=None):
        self.clients, self.retrieval, self.state = clients, retrieval, RunFailureState()
        self.steps: list = []
        self.gate, self.tools = Gate(self.state), tools or {}

    def agent(self, agent_id, step_key, *, description=None, middleware=(), history_persistence=False, **_):
        providers = None
        if self.retrieval is not None:
            providers = [RetrievalContextProvider(self.retrieval, agent_id=agent_id, step_key=step_key, halted=lambda: None)]
        return Agent(
            client=self.clients[agent_id], instructions=f"you are {agent_id}", name=agent_id, id=agent_id,
            description=description, context_providers=providers,
            tools=[compile_tool(t) for t in self.tools.get(agent_id, [])],
            middleware=[AuthorizingFunctionMiddleware(self.gate, self.state), *middleware],
            require_per_service_call_history_persistence=history_persistence,
        )  # fmt: skip

    def agent_name(self, agent_id):
        return agent_id

    def halted(self):
        return None

    def begin_pass(self, step_key, number):
        pass

    async def step_event(self, kind, step_key, data=None):
        self.steps.append((kind, step_key, data or {}))


def team_clients(analyst) -> dict:
    return {
        "manager": FakeChatClient(
            [
                Turn(text="FACTS"),
                Turn(text="PLAN"),
                ledger(False, "researcher", "Gather the shop's annual figures"),
                ledger(False, "analyst", TASK),
                ledger(True, "analyst", ""),
                Turn(text="FINAL ANSWER"),
            ]
        ),
        "researcher": FakeChatClient([Turn(text=FINANCE)]),
        "analyst": analyst,
    }


async def run_team(store, analyst, settings=LEXICAL, storage=None, events=None):
    rt = Runtime(team_clients(analyst), service(store, TEAM))
    events = events or Events()
    comp = compactor(store, consumer("analyst", tools=False, calls=0), consumer("researcher"), settings=settings)
    orch = compile_orchestration(
        TEAM,
        name="o:v1",
        runtime=rt,
        checkpoint_storage=storage,
        boundary=ContextBoundary(ContextEngine(store), comp),
        emit=events,
    )
    msgs = input_messages("Analyse the shop", {"brief": "annual report"}, ["brief"])
    return orch, events, await run_orchestration(orch, rt, events, message=msgs)


async def test_magentic_run_sends_the_analyst_a_selection_keeps_the_original_and_answers_correctly():
    store, analyst = MemoryStore(), ReasoningClient(growth)
    _, events, res = await run_team(store, analyst)

    assert res.get_outputs() == [{"answer": "FINAL ANSWER"}]
    (row,) = [r for r in store.rows.values() if r.agent_id == "researcher"]
    assert row.content == FINANCE and row.step_key == STEP  # persisted apart from what was sent
    assert any(r.agent_id == "analyst" and r.content.startswith("Revenue growth") for r in store.rows.values())  # every reply
    assert [d["output"] for _, d in events.of("agent.turn.completed")][-1].startswith("Revenue growth is 25%")
    prompt = analyst.prompts[0]
    assert "Previous-year revenue: ₹40 lakh" in prompt
    assert prompt.count("narrative continues") < FINANCE.count("narrative continues")
    ((agent, data),) = events.of(EVENT)  # observable: one decision, for the analyst, with sizes and omissions
    assert agent == "analyst" and data["selected"] == 1 and data["delivered_tokens"] < data["original_tokens"]


async def test_selective_delivery_gives_the_same_answer_as_full_delivery_on_replay():
    answers = {}
    for mode in ("full", "balanced", "selective"):
        analyst = ReasoningClient(growth)
        _, _, res = await run_team(MemoryStore(), analyst, settings=config(relevance_guard="lexical", delivery_mode=mode))
        assert res.get_outputs() == [{"answer": "FINAL ANSWER"}]
        answers[mode] = (analyst.prompts[0].count("narrative continues"), growth(analyst.prompts[0]))
    assert {a for _, a in answers.values()} == {"Revenue growth is 25% (₹40 lakh to ₹50 lakh)."}
    assert answers["full"][0] == FINANCE.count("narrative continues")  # full: everything, as before
    assert answers["selective"][0] < answers["full"][0]


async def test_without_a_boundary_magentic_is_unchanged():
    analyst = ReasoningClient(growth)
    rt = Runtime(team_clients(analyst))
    orch = compile_orchestration(TEAM, name="o:v1", runtime=rt)
    assert orch.context is None
    events = Events()
    await run_orchestration(orch, rt, events, message=input_messages("Analyse", {"brief": "x"}, ["brief"]))
    assert analyst.prompts[0].count("narrative continues") == FINANCE.count("narrative continues") and not events.of(EVENT)


@pytest.mark.parametrize("kind", ["group_chat", "handoff"])
async def test_other_orchestrations_do_not_use_the_boundary(kind):
    step = {**TEAM["steps"][0], "type": kind, "orchestratorAgentId": "manager", "startAgentId": "researcher", "maxHandoffs": 2}
    defn = {**TEAM, "steps": [step, TEAM["steps"][1]]}
    rt = Runtime({"manager": FakeChatClient([Turn(text="x")]), "researcher": FakeChatClient([Turn(text="x")]),
                  "analyst": FakeChatClient([Turn(text="x")])})  # fmt: skip
    boundary_ = ContextBoundary(ContextEngine(MemoryStore()), None)
    assert compile_orchestration(defn, name="o:v1", runtime=rt, boundary=boundary_).context is None


async def test_a_run_paused_after_the_delivery_resumes_with_the_same_selection_and_originals():
    """The analyst is given the excerpt, then pauses for a tool approval; a rebuilt orchestration (a new process: new context,
    new agents, nothing remembered) resumes from MAF's checkpoint and finishes on the same excerpt, the original untouched."""
    store, storage = MemoryStore(), InMemoryCheckpointStorage()
    deploy = tool("deploy", approval=True)
    analyst = ReasoningClient(growth, tool_call=("deploy", {"q": "report"}))
    rt = Runtime(team_clients(analyst), service(store, TEAM), tools={"analyst": [deploy]})
    events = Events()

    def build(runtime):
        comp = compactor(store, consumer("analyst", tools=False, calls=0), consumer("researcher"), settings=LEXICAL)
        return compile_orchestration(
            TEAM, name="o:v1", runtime=runtime, checkpoint_storage=storage,
            boundary=ContextBoundary(ContextEngine(store), comp), emit=events,
        )  # fmt: skip

    orch = build(rt)
    first = await run_orchestration(orch, rt, events, message=input_messages("Analyse", {"brief": "r"}, ["brief"]))
    [req] = first.get_request_info_events()
    assert getattr(req.data, "type", None) == "function_approval_request" and not first.get_outputs()
    selected = analyst.prompts[0]
    assert selected.count("narrative continues") < FINANCE.count("narrative continues")

    rebuilt = build(rt)
    latest = await storage.get_latest(workflow_name="o:v1")
    second = await run_orchestration(
        rebuilt, rt, events,
        responses={req.request_id: req.data.to_function_approval_response(True)},
        checkpoint_id=latest.checkpoint_id, checkpoint_storage=storage,
    )  # fmt: skip
    assert second.get_outputs() == [{"answer": "FINAL ANSWER"}]
    finished = [d["output"] for _, d in events.of("agent.turn.completed")][-1]
    assert finished.startswith("Revenue growth is 25%")  # answered from the selection that survived the checkpoint
    assert all(p.count("narrative continues") < FINANCE.count("narrative continues") for p in analyst.prompts)
    assert [r.agent_id for r in store.rows.values()].count("researcher") == 1  # the original was stored once and never changed
    assert next(r for r in store.rows.values() if r.agent_id == "researcher").content == FINANCE


def test_dependency_is_a_plain_value_without_a_store():
    import asyncio

    d = asyncio.run(ContextEngine().dependency("k", "text", "s", "a"))
    assert isinstance(d, Dependency) and d.outputs == () and d.content == "text"
