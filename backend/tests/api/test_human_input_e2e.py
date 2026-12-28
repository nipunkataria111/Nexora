"""`human_input` workflow step (native MAF request_info/response_handler) through the real API + worker + Postgres checkpoints."""

import uuid

from sqlalchemy import text

from nexus.domain.workflows import validate_definition
from tests.api.conftest import phase_of
from tests.api.test_hitl_e2e import requests_of, start
from tests.api.test_runs_api import RUNS, WF, cfg, run_body  # noqa: F401
from tests.api.test_tools_api import H
from tests.api.test_worker_e2e import events, rig, run_row  # noqa: F401

SECRET_ANSWER = "ANSWER-needle-7731"


def q_def(**step):
    s = {"key": "ask", "type": "human_input", "question": "Which region?", "writes": ["region"], **step}
    return {
        "entryStepKey": "ask",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [s, {"key": "end", "type": "terminal", "reads": ["region"]}],
        "edges": [{"from": "ask", "to": "end"}],
    }


async def publish(client, issuer, world, **step):
    h = H(issuer, world, "quinn")
    body = {"name": f"wf-{uuid.uuid4().hex[:6]}", "phaseId": phase_of(world), **q_def(**step)}
    resp = await client.post(WF(world), json=body, headers=h)
    assert resp.status_code in (200, 201), resp.text
    wid = resp.json()["id"]
    assert (await client.post(f"{WF(world)}/{wid}/publish", headers=h)).status_code in (200, 201)
    await client.post(f"{WF(world)}/{wid}/activate", headers=h)
    return wid


async def asked(client, issuer, world, rig, **step):
    wid = await publish(client, issuer, world, **step)
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    return rid, (await requests_of(client, issuer, world, rid))[0]


async def answer(client, issuer, world, rid, req, response=None, who="builder", selected=()):
    body = {"selectedOptions": list(selected), "response": response}
    return await client.post(f"{RUNS(world)}/{rid}/inputs/{req}", json=body, headers=H(issuer, world, who))


# -- definition rules (pure) ---------------------------------------------------------------------------------------------
def codes(d):
    return {i.code for i in validate_definition(d, agents={}, tools={})}


def test_valid_question_step_passes_and_bad_ones_are_rejected():
    assert codes(q_def()) == set()
    assert "workflow.question_invalid" in codes(q_def(question=""))
    assert "workflow.question_invalid" in codes(q_def(question="x" * 2001))
    assert "workflow.question_invalid" in codes(q_def(question=5))
    assert "workflow.options_invalid" in codes(q_def(options=["only-one"]))
    assert "workflow.options_invalid" in codes(q_def(options=["a", "a"]))
    assert "workflow.options_invalid" in codes(q_def(options=["a", ""]))
    assert "workflow.options_invalid" in codes(q_def(options=[str(i) for i in range(21)]))
    assert codes(q_def(options=["eu", "us"])) == set()
    assert "workflow.reads_not_allowed" in codes(q_def(reads=["topic"]))
    assert "workflow.writes_required" in codes(q_def(writes=[]))
    d = q_def()
    d["edges"].append({"from": "ask", "to": "end", "when": "x"})
    assert codes(d)  # a question step has exactly one outgoing edge


# -- pause / answer / resume ---------------------------------------------------------------------------------------------
async def test_question_pauses_without_holding_anything_then_resumes_in_a_fresh_worker(client, issuer, world, cfg, rig, engine):
    rid, req = await asked(client, issuer, world, rig)
    assert (await run_row(engine, rid))[:2] == ("awaiting_approval", None)
    assert (req["kind"], req["status"], req["question"], req["options"], req["stepKey"]) == (
        "input",
        "pending",
        "Which region?",
        None,
        "ask",
    )
    async with engine.connect() as c:
        assert tuple(
            (await c.execute(text("select status, lease_owner from background_jobs where run_id=:i"), {"i": rid})).first()
        ) == ("succeeded", None)
    r = await answer(client, issuer, world, rid, req["id"], SECRET_ANSWER)
    assert r.status_code == 200 and r.json() == {"status": "provided", "runResumed": True}
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    out = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "alice"))).json()["output"]
    assert out == {"region": SECRET_ANSWER}
    done = (await requests_of(client, issuer, world, rid))[0]
    assert done["status"] == "provided" and done["response"] == SECRET_ANSWER
    types = [t for t, _, _ in await events(engine, rid)]
    assert "input.requested" in types and "input.provided" in types and types[-1] == "run.completed"
    # the answer may be sensitive: it is in the request row and (by design) the run output, never in input.* events or audit
    assert SECRET_ANSWER not in str(
        [e for e in await events(engine, rid) if e[0].startswith(("input.", "run.awaiting", "run.resumed"))]
    )
    async with engine.connect() as c:
        assert SECRET_ANSWER not in str(
            (await c.execute(text("select details from audit_logs where target_id=:i"), {"i": rid})).all()
        )
        assert (
            await c.execute(
                text("select count(*) from audit_logs where action='run.input_provided' and target_id=:i"), {"i": rid}
            )
        ).scalar_one() == 1


async def test_options_are_enforced_by_the_api(client, issuer, world, cfg, rig, engine):
    rid, req = await asked(client, issuer, world, rig, options=["eu", "us"])
    assert (req["options"], req["allowText"], req["allowMultiple"]) == (["eu", "us"], False, False)
    typed = await answer(client, issuer, world, rid, req["id"], "us")  # a router may branch on it: only a pick counts
    assert typed.status_code == 422
    extra = await answer(client, issuer, world, rid, req["id"], "because", selected=["us"])
    assert extra.status_code == 422 and "offered options only" in extra.text
    bad = await answer(client, issuer, world, rid, req["id"], selected=["asia"])
    assert bad.status_code == 422 and (await run_row(engine, rid))[0] == "awaiting_approval"  # nothing changed, still waiting
    assert (await requests_of(client, issuer, world, rid))[0]["status"] == "pending"
    assert (await answer(client, issuer, world, rid, req["id"], selected=["us"])).status_code == 200
    await rig.worker("w2").run_once()
    assert (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "alice"))).json()["output"] == {"region": "us"}


async def test_answer_rules_permissions_and_single_use(client, issuer, world, cfg, rig, engine):
    rid, req = await asked(client, issuer, world, rig)
    assert (await answer(client, issuer, world, rid, req["id"], "x", who="alice")).status_code == 403  # viewer
    assert (await answer(client, issuer, world, rid, req["id"], "x", who="bob")).status_code == 404  # other project
    assert (await answer(client, issuer, world, rid, str(uuid.uuid4()), "x")).status_code == 404
    assert (await answer(client, issuer, world, rid, req["id"], "   ")).status_code == 422
    assert (await answer(client, issuer, world, rid, req["id"], "y" * 8001)).status_code == 422
    # a question cannot be "approved": the approvals endpoint does not see input requests
    assert (
        await client.post(
            f"{RUNS(world)}/{rid}/approvals/{req['id']}", json={"decision": "approve"}, headers=H(issuer, world, "builder")
        )
    ).status_code == 404
    assert (await requests_of(client, issuer, world, rid))[0]["status"] == "pending"
    assert (await answer(client, issuer, world, rid, req["id"], "eu")).status_code == 200
    again = await answer(client, issuer, world, rid, req["id"], "us")
    assert again.status_code == 409 and "request.not_pending" in again.text
    await rig.worker("w2").run_once()
    assert (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "alice"))).json()["output"] == {"region": "eu"}


async def test_an_approval_request_cannot_be_answered_as_input(client, issuer, world, cfg, rig, engine):
    from tests.api.test_hitl_e2e import paused_run

    rid, *_ = await paused_run(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await answer(client, issuer, world, rid, req, "yes")).status_code == 404


async def test_cancel_while_waiting_for_an_answer(client, issuer, world, cfg, rig, engine):
    rid, req = await asked(client, issuer, world, rig)
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))).status_code in (200, 202)
    assert (await run_row(engine, rid))[0] == "cancelled"
    assert (await requests_of(client, issuer, world, rid))[0]["status"] == "cancelled"
    assert (await answer(client, issuer, world, rid, req["id"], "eu")).status_code == 409


# -- gaps found by mutation checks ---------------------------------------------------------------------------------------
def test_check_step_answer_boundaries():
    import pytest

    from nexus.domain.hitl import MAX_ANSWER_CHARS, check_step_answer

    assert check_step_answer(None, "x" * MAX_ANSWER_CHARS) == "x" * MAX_ANSWER_CHARS
    for bad in ("", "  ", "x" * (MAX_ANSWER_CHARS + 1), None, 5):
        with pytest.raises(ValueError):
            check_step_answer(None, bad)
    assert check_step_answer(["a", "b"], "a") == "a"
    with pytest.raises(ValueError):
        check_step_answer(["a", "b"], "A")  # exact match: no case folding on human choices


async def test_a_stale_resume_job_does_not_continue_a_run_whose_question_is_unanswered(client, issuer, world, cfg, rig, engine):
    rid, req = await asked(client, issuer, world, rig)
    async with engine.begin() as c:
        await c.execute(text("update runs set status='queued' where id=:i"), {"i": rid})
        await c.execute(
            text(
                "insert into background_jobs (queue, kind, payload, run_id, max_attempts) "
                "values ('runs', 'run.resume', '{}', :i, 3)"
            ),
            {"i": rid},
        )
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[0] == "awaiting_approval"
    assert [r["status"] for r in await requests_of(client, issuer, world, rid)] == ["pending"]
