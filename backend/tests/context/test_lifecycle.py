"""The whole pipeline through the compiled workflow: original -> structured handoff -> task-aware compaction -> missing
information detected -> retrieval -> evidence validated -> correct downstream answer."""

import json
import re

from agent_framework import InMemoryCheckpointStorage

from nexus.maf.workflow import CHECKPOINT_TYPES, RunInput, compile_workflow
from tests.context.support import (
    FINANCE,
    MemoryStore,
    ReasoningClient,
    Runtime,
    compactor,
    config,
    consumer,
    definition,
    filler,
    report,
    service,
)
from tests.fakes.chat_client import FakeChatClient, Turn

OMITTED = "Previous-year revenue: ₹40 lakh"
TASK = "Calculate year-over-year revenue growth."
TWO = definition(
    [
        {"key": "research", "type": "agent", "agentId": "a", "reads": [], "writes": ["findings"]},
        {"key": "analyse", "type": "agent", "agentId": "b", "reads": ["findings"], "writes": ["answer"]},
        {"key": "end", "type": "terminal", "reads": ["answer"], "writes": []},
    ],
    [{"from": "research", "to": "analyse"}, {"from": "analyse", "to": "end"}],
)


def growth(prompt: str) -> str:
    """Computes the figure only from values actually present; never guesses."""
    previous = re.search(r"Previous-year revenue: ₹(\d+)", prompt)
    current = re.search(r"^Revenue: ₹(\d+)", prompt, re.MULTILINE)
    if not previous or not current:
        return "I cannot determine the growth: a required value is missing."
    p, c = int(previous[1]), int(current[1])
    return f"Revenue growth is {(c - p) * 100 // p}% (₹{p} lakh to ₹{c} lakh)."


async def execute(defn, rt, store, comp, storage=None):
    wf = compile_workflow(defn, name="wf:v1", runtime=rt, outputs=store, compactor=comp, checkpoint_storage=storage)
    return await wf.run(RunInput(TASK, {}))


async def test_missing_value_is_detected_fetched_validated_and_used():
    store = MemoryStore(omit=(OMITTED,))  # the handoff deliberately lacks the figure the task needs
    analyst = ReasoningClient(growth)
    rt = Runtime({"a": FakeChatClient([Turn(text=FINANCE)]), "b": analyst}, service(store, TWO))
    lexical = config(relevance_guard="lexical")  # no tools and no judge: omission on words alone must be opted into
    result = await execute(TWO, rt, store, compactor(store, consumer(tools=False, calls=0), settings=lexical))

    (row,) = [r for r in store.rows.values() if r.step_key == "research"]
    assert row.content == FINANCE  # the original is stored complete
    assert OMITTED not in json.dumps(store.contracts[str(row.id)]) and store.contracts[str(row.id)]["facts"]
    assert not any(OMITTED in FINANCE[i["start"] : i["end"]] for i in store.contracts[str(row.id)]["facts"])

    sent = analyst.prompts[0]
    assert OMITTED in sent and "narrative continues" not in sent and len(sent) < len(FINANCE)
    assert result.get_outputs()[0]["answer"] == "Revenue growth is 25% (₹40 lakh to ₹50 lakh)."

    context = json.loads(rt.step_data[("started", "analyse")]["context"])
    (dep,) = context["dependencies"]
    assert dep["strategy"] == "handoff_excerpt"  # no tool calling: the backend fetched it
    evidence = [e for q in dep["requirements"] for e in q["retrieved_evidence"]]
    fetched = [e for e in evidence if OMITTED in FINANCE[e["range"][0] : e["range"][1]]]
    assert fetched and fetched[0]["output_version_id"] == str(row.id) and fetched[0]["section_id"] == "s3"
    assert fetched[0]["content_hash"] == row.content_hash
    assert context["completeness"] == "sufficient"


async def test_without_the_backend_retrieval_the_agent_would_not_have_had_the_value():
    """Guards the test above: with retrieval off, a handoff-only delivery really does lack the figure, so full output is sent."""
    store = MemoryStore(omit=(OMITTED,))
    analyst = ReasoningClient(growth)
    rt = Runtime({"a": FakeChatClient([Turn(text=FINANCE)]), "b": analyst})
    comp = compactor(store, consumer(tools=False, calls=0), settings=config(backend_retrieval_enabled=False))
    await execute(TWO, rt, store, comp)
    assert "narrative continues" in analyst.prompts[0]  # no retrieval path at all: nothing was omitted
    context = json.loads(rt.step_data[("started", "analyse")]["context"])
    assert context["dependencies"][0]["fallback_reason"] == "requirement_not_satisfied"  # nothing could fetch it


async def test_a_calculated_figure_is_not_marked_verified_and_a_quoted_one_is():
    store = MemoryStore()
    rt = Runtime({"a": FakeChatClient([Turn(text=FINANCE)]), "b": ReasoningClient(lambda _p: "Revenue was 50 and 88.")})
    await execute(TWO, rt, store, compactor(store))
    check = json.loads(rt.step_data[("completed", "analyse")]["contextCheck"])
    assert check["status"] == "unverified" and check["unsupported_values"] == ["88"]


async def test_tool_capable_model_can_fetch_what_the_excerpt_left_out():
    store = MemoryStore()
    call = ("retrieve_agent_output", {"source_output_id": "findings", "query": "premises narrative", "section_ids": ["s4"]})
    analyst = ReasoningClient(lambda p: "premises seen" if "premises narrative" in p else "not seen", call)
    rt = Runtime({"a": FakeChatClient([Turn(text=FINANCE)]), "b": analyst}, service(store, TWO))
    result = await execute(TWO, rt, store, compactor(store))
    assert "premises narrative" not in analyst.prompts[0]
    assert "chars=" in analyst.prompts[1] and "output_version=1" in analyst.prompts[1]  # provenance travels with it
    assert result.get_outputs()[0]["answer"] == "premises seen"
    assert [kind for kind, _ in rt.journal] == ["started", "completed"]


async def test_resume_from_a_checkpoint_repeats_no_version_or_handoff():
    store = MemoryStore()
    storage = InMemoryCheckpointStorage()
    storage._allowed_checkpoint_types = CHECKPOINT_TYPES  # noqa: SLF001 - the same allow list the worker configures
    rt = Runtime({"a": FakeChatClient([Turn(text=FINANCE)]), "b": ReasoningClient(growth)})
    await execute(TWO, rt, store, compactor(store), storage)
    first = dict(store.rows)
    before = json.loads(rt.step_data[("started", "analyse")]["context"])

    checkpoints = await storage.list_checkpoints(workflow_name="wf:v1")
    # the pass that had stored the research output but not yet prepared the analyst
    ready = next(c for c in checkpoints if "findings" in c.state and "__context__.analyse" not in c.state)
    again = Runtime({"a": FakeChatClient([Turn(text=FINANCE)]), "b": ReasoningClient(growth)})
    wf = compile_workflow(TWO, name="wf:v1", runtime=again, outputs=store, compactor=compactor(store), checkpoint_storage=storage)
    result = await wf.run(checkpoint_id=ready.checkpoint_id, checkpoint_storage=storage)
    assert "25%" in result.get_outputs()[0]["answer"]
    assert store.rows == first | {k: v for k, v in store.rows.items() if v.step_key == "analyse"}
    assert [r.version for r in store.rows.values()] == [1] * len(store.rows)
    assert json.loads(again.step_data[("started", "analyse")]["context"]) == before  # deterministic delivery


async def test_five_agents_with_a_parallel_step_and_several_dependencies():
    pricing = report(("Summary", "Market notes."), ("Pricing", "Acme price: $10\nBeta price: $12"), ("Story", filler("story")),
                     ("Culture", filler("culture")), ("Weather", filler("weather")))  # fmt: skip
    reviews = report(("Summary", "Buyer notes."), ("Reviews", "Acme customer reviews average 4.5"), ("Story", filler("tale")),
                     ("Culture", filler("custom")), ("Weather", filler("climate")))  # fmt: skip
    plan = report(("Summary", "Plan notes."), ("Positioning", "Position Acme as the affordable option."),
                  ("Story", filler("saga")), ("Culture", filler("habit")), ("Weather", filler("season")))  # fmt: skip
    steps = [
        {"key": "gather", "type": "agent", "agentId": "p", "parallelAgentIds": ["p", "r"], "reads": [], "writes": ["raw"]},
        {"key": "plan", "type": "agent", "agentId": "s", "reads": ["raw"], "writes": ["plan"]},
        {"key": "compare", "type": "agent", "agentId": "c", "reads": ["raw", "plan"], "writes": ["table"]},
        {"key": "write", "type": "agent", "agentId": "w", "reads": ["table"], "writes": ["final"]},
        {"key": "end", "type": "terminal", "reads": ["final"], "writes": []},
    ]
    defn = definition(steps, [{"from": a["key"], "to": b["key"]} for a, b in zip(steps, steps[1:], strict=False)])
    store = MemoryStore()
    seen = {}

    def keep(name, reply):
        def answer(prompt):
            seen[name] = prompt
            return reply

        return ReasoningClient(answer)

    clients = {
        "p": FakeChatClient([Turn(text=pricing)]),
        "r": FakeChatClient([Turn(text=reviews)]),
        "s": keep("s", plan),
        "c": keep("c", "Acme $10 4.5"),
        "w": keep("w", "done"),
    }
    comp = compactor(store, *(consumer(a, f"you are {a}") for a in "scw"))
    wf = compile_workflow(defn, name="wf:v1", runtime=Runtime(clients), outputs=store, compactor=comp)
    result = await wf.run(RunInput("Compare competitors on pricing, customer reviews and positioning.", {}))
    assert result.get_outputs()[0]["final"] == "done"
    for needed in ("Acme price: $10", "Beta price: $12", "reviews average 4.5", "## P", "## R"):
        assert needed in seen["s"] and needed in seen["c"], needed
    assert "Position Acme as the affordable option." in seen["c"]
    assert "narrative continues" not in seen["c"]
    assert len({str(r.output_id) for r in store.rows.values()}) == 5  # p, r, s, c, w: one logical output each


async def test_conditional_branch_reads_only_what_its_step_declares():
    steps = [
        {"key": "research", "type": "agent", "agentId": "a", "reads": [], "writes": ["findings"]},
        {"key": "pick", "type": "agentic_router", "agentId": "router", "reads": ["findings"], "writes": ["route"]},
        {"key": "yes", "type": "agent", "agentId": "b", "reads": ["findings"], "writes": ["answer"]},
        {"key": "no", "type": "terminal", "reads": [], "writes": []},
        {"key": "end", "type": "terminal", "reads": ["answer"], "writes": []},
    ]
    edges = [
        {"from": "research", "to": "pick"},
        {"from": "pick", "to": "yes", "when": "go"},
        {"from": "pick", "to": "no", "default": True},
        {"from": "yes", "to": "end"},
    ]
    defn = definition(steps, edges)
    store = MemoryStore()
    router = ReasoningClient(lambda _p: "go")
    rt = Runtime({"a": FakeChatClient([Turn(text=FINANCE)]), "router": router, "b": ReasoningClient(growth)})
    comp = compactor(store, consumer(), consumer("router", "you are router"))
    result = await execute(defn, rt, store, comp)
    assert "25%" in result.get_outputs()[0]["answer"]
    assert "narrative continues" in router.prompts[0]  # a router's choice may hinge on any detail: nothing is left out


async def test_parallel_agents_each_get_what_their_own_task_needs():
    steps = [
        {"key": "research", "type": "agent", "agentId": "a", "reads": [], "writes": ["findings"]},
        {
            "key": "both",
            "type": "agent",
            "agentId": "s",
            "parallelAgentIds": ["s", "p"],
            "reads": ["findings"],
            "writes": ["out"],
        },
        {"key": "end", "type": "terminal", "reads": ["out"], "writes": []},
    ]
    defn = definition(steps, [{"from": "research", "to": "both"}, {"from": "both", "to": "end"}])
    store = MemoryStore()
    staffing, premises = ReasoningClient(lambda _p: "s"), ReasoningClient(lambda _p: "p")
    rt = Runtime({"a": FakeChatClient([Turn(text=FINANCE)]), "s": staffing, "p": premises})
    comp = compactor(store, consumer("s", "Report on staffing."), consumer("p", "Describe the premises."))
    await execute(defn, rt, store, comp)
    assert "staffing narrative" in staffing.prompts[0] and "premises narrative" not in staffing.prompts[0]
    assert "premises narrative" in premises.prompts[0] and "staffing narrative" not in premises.prompts[0]
    context = json.loads(rt.step_data[("started", "both")]["context"])
    assert [d["consumer_agent_ids"] for d in context["dependencies"]] == [["s"], ["p"]]
