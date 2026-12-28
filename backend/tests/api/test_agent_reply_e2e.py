"""What an agent step produces: everything the agent wrote, also what it wrote before a pause for a person, and never a silent
nothing. Real API + worker + Postgres checkpoints, scripted model."""

import uuid

import pytest
from sqlalchemy import text

from nexus.domain.hitl import ASK_HUMAN_NAME
from tests.api.conftest import phase_of
from tests.api.test_ask_human_e2e import answer, ask_workflow, mk_agent, unwrap
from tests.api.test_hitl_e2e import approval_workflow, decide, requests_of, start
from tests.api.test_runs_api import RUNS, WF, cfg  # noqa: F401
from tests.api.test_tools_api import H
from tests.api.test_worker_e2e import events, rig, run_row  # noqa: F401
from tests.fakes.chat_client import Turn


def ask(question="Which?"):
    return (ASK_HUMAN_NAME, {"question": question})


async def output_of(client, issuer, world, rid):
    return (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "alice"))).json()["output"]


async def run_agent(client, issuer, world, cfg_id, rig, *turns):
    wid, aid = await ask_workflow(client, issuer, world, cfg_id)
    rig.script(aid, *turns)
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    return rid, aid


async def answer_next(client, issuer, world, rid, rig, worker, response="eu"):
    req = next(r for r in await requests_of(client, issuer, world, rid) if r["status"] == "pending")
    assert (await answer(client, issuer, world, rid, req["id"], response)).status_code == 200
    await rig.worker(worker).run_once()


async def publish(client, issuer, world, steps, edges):
    h = H(issuer, world, "quinn")
    body = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": steps[0]["key"],
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": steps,
        "edges": edges,
    }
    created = await client.post(WF(world), json=body, headers=h)
    assert created.status_code in (200, 201), created.text
    wid = created.json()["id"]
    await client.post(f"{WF(world)}/{wid}/publish", headers=h)
    await client.post(f"{WF(world)}/{wid}/activate", headers=h)
    return wid


def times_the_model_saw(fake, needle):
    """How often `needle` is in the LAST request the model got (its history must not repeat what it wrote)."""
    return sum(str(getattr(c, "text", "") or "").count(needle) for m in fake.seen_messages[-1] for c in m.contents)


def last_tool_results(fake):
    """The tool results in the LAST request the model got."""
    return [str(c.result) for m in fake.seen_messages[-1] for c in m.contents if c.type == "function_result"]


# -- text written before a pause --------------------------------------------------------------------------------------------
async def test_text_written_before_a_question_stays_in_the_step_output(client, issuer, world, cfg, rig, engine):
    rid, aid = await run_agent(client, issuer, world, cfg, rig, Turn(text="PART-A.", tool_calls=[ask()]), Turn(text="PART-B."))
    await answer_next(client, issuer, world, rid, rig, "w2")  # another process: the text comes from the checkpoint
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert await output_of(client, issuer, world, rid) == {"out": "PART-A.PART-B."}
    assert times_the_model_saw(rig.clients[aid], "PART-A.") == 1


async def test_text_before_each_of_several_pauses_is_kept_once_and_in_order(client, issuer, world, cfg, rig, engine):
    rid, _ = await run_agent(
        client,
        issuer,
        world,
        cfg,
        rig,
        Turn(text="ONE.", tool_calls=[ask("first?")]),
        Turn(text="TWO.", tool_calls=[ask("second?")]),
        Turn(text="THREE."),
    )
    await answer_next(client, issuer, world, rid, rig, "w2")
    await answer_next(client, issuer, world, rid, rig, "w3")
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert await output_of(client, issuer, world, rid) == {"out": "ONE.TWO.THREE."}


async def test_text_written_before_a_tool_approval_stays_too(client, issuer, world, cfg, rig, engine):
    wid, aid, tool, _ = await approval_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="PLAN.", tool_calls=[(tool, {"to": "x"})]), Turn(text="SENT."))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert (await decide(client, issuer, world, rid, (await requests_of(client, issuer, world, rid))[0]["id"])).status_code == 200
    await rig.worker("w2").run_once()
    assert await output_of(client, issuer, world, rid) == {"out": "PLAN.SENT."}


async def test_a_report_written_before_the_question_is_the_output_when_nothing_follows(client, issuer, world, cfg, rig, engine):
    rid, _ = await run_agent(client, issuer, world, cfg, rig, Turn(text="REPORT.", tool_calls=[ask()]), Turn())
    await answer_next(client, issuer, world, rid, rig, "w2")
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert await output_of(client, issuer, world, rid) == {"out": "REPORT."}


async def test_a_router_is_judged_by_its_last_message_not_by_what_it_wrote_before_asking(client, issuer, world, cfg, rig, engine):
    aid = await mk_agent(client, issuer, world, cfg)
    wid = await publish(
        client,
        issuer,
        world,
        [
            {"key": "pick", "type": "agentic_router", "agentId": aid, "reads": ["topic"], "writes": ["choice"]},
            {"key": "yes_end", "type": "terminal", "reads": ["choice"]},
            {"key": "no_end", "type": "terminal", "reads": ["choice"]},
        ],
        [{"from": "pick", "to": "yes_end", "when": "yes"}, {"from": "pick", "to": "no_end", "when": "no"}],
    )
    rig.script(aid, Turn(text="I need to check something.", tool_calls=[ask()]), Turn(text="yes"))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    await answer_next(client, issuer, world, rid, rig, "w2")
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert await output_of(client, issuer, world, rid) == {"choice": "yes"}


# -- an agent that produces nothing ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "turn,code",
    [
        (Turn(), "step.empty_output"),
        (Turn(text="  \n "), "step.empty_output"),
        (Turn(finish_reason="length"), "step.output_limit"),  # the model used all its output tokens and wrote nothing
    ],
)
async def test_a_step_whose_agent_writes_nothing_fails_and_the_next_step_never_runs(
    client, issuer, world, cfg, rig, engine, turn, code
):
    first, second = await mk_agent(client, issuer, world, cfg), await mk_agent(client, issuer, world, cfg)
    wid = await publish(
        client,
        issuer,
        world,
        [
            {"key": "review", "type": "agent", "agentId": first, "reads": ["topic"], "writes": ["report"]},
            {"key": "write", "type": "agent", "agentId": second, "reads": ["report"], "writes": ["out"]},
            {"key": "end", "type": "terminal", "reads": ["out"]},
        ],
        [{"from": "review", "to": "write"}, {"from": "write", "to": "end"}],
    )
    rig.script(first, turn)
    rig.script(second, Turn(text="never"))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", code)
    assert rig.clients[second].calls == 0
    failed = [(step, data) for kind, step, data in await events(engine, rid) if kind == "step.failed"]
    assert [(step, data["code"]) for step, data in failed] == [("review", code)]


async def test_being_cut_off_after_a_pause_fails_even_when_something_was_written_before_it(
    client, issuer, world, cfg, rig, engine
):
    rid, _ = await run_agent(
        client, issuer, world, cfg, rig, Turn(text="Let me check.", tool_calls=[ask()]), Turn(finish_reason="length")
    )
    await answer_next(client, issuer, world, rid, rig, "w2")
    assert (await run_row(engine, rid))[:2] == ("failed", "step.output_limit")


async def test_one_empty_reply_among_parallel_agents_fails_the_step(client, issuer, world, cfg, rig, engine):
    first, second = await mk_agent(client, issuer, world, cfg), await mk_agent(client, issuer, world, cfg)
    wid = await publish(
        client,
        issuer,
        world,
        [
            {
                "key": "both",
                "type": "agent",
                "agentId": first,
                "parallelAgentIds": [first, second],
                "reads": ["topic"],
                "writes": ["out"],
            },
            {"key": "end", "type": "terminal", "reads": ["out"]},
        ],
        [{"from": "both", "to": "end"}],
    )
    rig.script(first, Turn(text="fine"))
    rig.script(second, Turn(delay=0.2))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "step.empty_output")


async def test_resuming_after_an_empty_reply_asks_the_model_again_with_the_answer_not_the_person(
    client, issuer, world, cfg, rig, engine
):
    rid, aid = await run_agent(
        client, issuer, world, cfg, rig, Turn(tool_calls=[ask()]), Turn(finish_reason="length"), Turn(text="REPORT.")
    )
    await answer_next(client, issuer, world, rid, rig, "w2", response="KEEP-THIS-ANSWER")
    assert (await run_row(engine, rid))[:2] == ("failed", "step.output_limit")
    resumed = await client.post(f"{RUNS(world)}/{rid}/resume", headers=H(issuer, world, "quinn"))
    assert resumed.status_code == 202, resumed.text
    await rig.worker("w3").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert await output_of(client, issuer, world, rid) == {"out": "REPORT."}
    assert rig.clients[aid].calls == 3  # the model was really asked again
    # what the RETRIED call was given (earlier calls also held the answer, so only the last request counts)
    given = last_tool_results(rig.clients[aid])
    assert [unwrap(x) for x in given] == [{"selectedOptions": [], "response": "KEEP-THIS-ANSWER"}]
    assert [r["status"] for r in await requests_of(client, issuer, world, rid)] == ["provided"]  # not asked twice
    async with engine.connect() as c:
        calls = (await c.execute(text("select count(*) from tool_invocations where run_id=:i"), {"i": rid})).scalar_one()
    assert calls == 1  # one question, one ledger entry


async def test_resuming_a_step_that_wrote_nothing_runs_the_agent_again(client, issuer, world, cfg, rig, engine):
    rid, aid = await run_agent(client, issuer, world, cfg, rig, Turn(), Turn(text="REPORT."))  # no pause at all
    assert (await run_row(engine, rid))[:2] == ("failed", "step.empty_output")
    resumed = await client.post(f"{RUNS(world)}/{rid}/resume", headers=H(issuer, world, "quinn"))
    assert resumed.status_code == 202, resumed.text
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert rig.clients[aid].calls == 2
    assert await output_of(client, issuer, world, rid) == {"out": "REPORT."}
