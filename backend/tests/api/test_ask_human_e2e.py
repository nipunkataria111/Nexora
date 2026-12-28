"""Agent-initiated questions (`ask_human`, spike S-5): a function every agent has built in, whose call PAUSES the run through
MAF's own approval flow; a person's answer becomes its result. Real API + worker + Postgres checkpoints, scripted model."""

import json
import uuid

import pytest
from sqlalchemy import text

from nexus.domain.hitl import ASK_HUMAN_NAME, ASK_HUMAN_SCHEMA
from tests.api.conftest import TOOL_HOST, phase_of
from tests.api.test_hitl_e2e import approval_workflow, decide, requests_of, start
from tests.api.test_runs_api import AG, RUNS, WF, cfg, run_body  # noqa: F401
from tests.api.test_tools_api import H, P, mk_tool
from tests.api.test_worker_e2e import events, rig, run_row  # noqa: F401
from tests.fakes.chat_client import Turn

ANSWER = "ANSWER-needle-4417"


async def mk_agent(client, issuer, world, cfg_id):
    r = await client.post(
        AG(world),
        json={
            "name": f"ag-{uuid.uuid4().hex[:6]}",
            "instructions": "x",
            "llmConfigurationId": cfg_id,
            "modelId": "m1",
            "temperature": "0.5",
            "maxOutputTokens": 1000,
            "maxTokens": 50000,
            "maxCost": "5",
            "maxTurns": 10,
            "maxToolCalls": 10,
        },
        headers=H(issuer, world, "quinn"),
    )
    return r.json()["id"]


async def ask_workflow(client, issuer, world, cfg_id):
    """A one-agent workflow. Nothing is done to let the agent ask: no tool is created or mapped."""
    h = H(issuer, world, "quinn")
    a = await mk_agent(client, issuer, world, cfg_id)
    body = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "go",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {"key": "go", "type": "agent", "agentId": a, "reads": ["topic"], "writes": ["out"]},
            {"key": "end", "type": "terminal", "reads": ["out"]},
        ],
        "edges": [{"from": "go", "to": "end"}],
    }
    wid = (await client.post(WF(world), json=body, headers=h)).json()["id"]
    await client.post(f"{WF(world)}/{wid}/publish", headers=h)
    await client.post(f"{WF(world)}/{wid}/activate", headers=h)
    return wid, a


async def asked(client, issuer, world, cfg_id, rig, args=None, **start_kw):
    wid, aid = await ask_workflow(client, issuer, world, cfg_id)
    rig.script(
        aid,
        Turn(tool_calls=[(ASK_HUMAN_NAME, args if args is not None else {"question": "Which region?", "options": ["eu", "us"]})]),
        Turn(text="DONE"),
    )
    rid = (await start(client, issuer, world, wid, **start_kw)).json()["id"]
    await rig.worker().run_once()
    return rid, aid


async def answer(client, issuer, world, rid, req, response=None, who="builder", selected=()):
    body = {"selectedOptions": list(selected), "response": response}
    return await client.post(f"{RUNS(world)}/{rid}/inputs/{req}", json=body, headers=H(issuer, world, who))


def unwrap(x: str):
    """The answer as the model receives it, inside the untrusted-data wrapper (N-48)."""
    head, _, rest = x.partition("\n")
    body, _, tail = rest.rpartition("\n")
    assert head == '<untrusted-data key="human_answer">' and tail == "</untrusted-data>", x
    return json.loads(body)


def tool_results(fake):
    """Every tool-result content the model was shown, across all of its requests."""
    out = []
    for msgs in fake.seen_messages:
        for m in msgs:
            for c in m.contents:
                if getattr(c, "type", "") == "function_result":
                    out.append(str(c.result))
    return out


def answers_seen(fake):
    return [unwrap(x) for x in tool_results(fake) if x.startswith('<untrusted-data key="human_answer">')]


# ------------------------------------------------------------------------------------------------------------ the happy path
async def test_the_model_asks_the_run_pauses_and_the_answer_becomes_the_tool_result(client, issuer, world, cfg, rig, engine):
    rid, aid = await asked(client, issuer, world, cfg, rig)
    assert (await run_row(engine, rid))[:2] == ("awaiting_approval", None)
    async with engine.connect() as c:
        job = (await c.execute(text("select status, lease_owner from background_jobs where run_id=:i"), {"i": rid})).first()
        assert tuple(job) == ("succeeded", None)  # nothing is held while waiting
        assert (
            await c.execute(text("select count(*) from tool_invocations where run_id=:i"), {"i": rid})
        ).scalar_one() == 0  # not run yet
    req = (await requests_of(client, issuer, world, rid))[0]
    assert (req["kind"], req["status"], req["question"], req["options"], req["tool"], req["stepKey"]) == (
        "input",
        "pending",
        "Which region?",
        ["eu", "us"],
        ASK_HUMAN_NAME,
        "go",
    )
    assert (req["allowMultiple"], req["maxSelections"], req["allowText"], req["context"]) == (False, None, True, None)
    assert req["agentId"] == aid and rig.tool_hits == [] and rig.clients[aid].calls == 1
    assert [t for t, _, _ in await events(engine, rid)][-2:] == ["input.requested", "run.awaiting_approval"]
    r = await answer(client, issuer, world, rid, req["id"], selected=["eu"])
    assert r.status_code == 200 and r.json() == {"status": "provided", "runResumed": True}
    await rig.worker("w2").run_once()  # a DIFFERENT process finishes it
    assert (await run_row(engine, rid))[:2] == ("completed", None) and rig.clients[aid].calls == 2
    assert {"selectedOptions": ["eu"], "response": None} in answers_seen(rig.clients[aid])  # the model received it
    async with engine.connect() as c:
        inv = (await c.execute(text("select status, tool_name, tool_id from tool_invocations where run_id=:i"), {"i": rid})).all()
        assert [tuple(i) for i in inv] == [("succeeded", ASK_HUMAN_NAME, None)]  # governed like any tool call, exactly once
        assert (
            await c.execute(
                text("select count(*) from audit_logs where action='tool.invoke' and details->>'run_id'=:i"), {"i": rid}
            )
        ).scalar_one() == 1
    # the screens list only the project's own tools: the built-in question's call is not in the journal
    assert [t for t, _, _ in await events(engine, rid) if t.startswith("tool.")] == []
    done = (await requests_of(client, issuer, world, rid))[0]
    assert (done["status"], done["selectedOptions"], done["response"]) == ("provided", ["eu"], None)


async def test_every_agent_is_offered_the_question_without_any_tool_being_set_up(client, issuer, world, cfg, rig, engine):
    wid, aid = await ask_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="DONE"))
    await start(client, issuer, world, wid)
    await rig.worker().run_once()
    offered = rig.clients[aid].seen_options[0]["tools"]
    assert [(t.name, t.parameters()) for t in offered] == [(ASK_HUMAN_NAME, ASK_HUMAN_SCHEMA)]
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from agent_tools where agent_id=:a"), {"a": aid})).scalar_one() == 0


async def test_several_options_with_the_persons_own_words(client, issuer, world, cfg, rig, engine):
    args = {
        "question": "Which regions?",
        "context": "The plan covers only the chosen ones.",
        "options": ["eu", "us", "apac"],
        "allowMultiple": True,
        "maxSelections": 2,
    }
    rid, aid = await asked(client, issuer, world, cfg, rig, args=args)
    req = (await requests_of(client, issuer, world, rid))[0]
    assert (req["allowMultiple"], req["maxSelections"], req["context"]) == (True, 2, "The plan covers only the chosen ones.")
    too_many = await answer(client, issuer, world, rid, req["id"], selected=["eu", "us", "apac"])
    assert too_many.status_code == 422 and "at most 2" in too_many.text
    assert (await answer(client, issuer, world, rid, req["id"], selected=["eu", "eu"])).status_code == 422
    ok = await answer(client, issuer, world, rid, req["id"], "apac later", selected=["us", "eu"])
    assert ok.status_code == 200
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert {"selectedOptions": ["eu", "us"], "response": "apac later"} in answers_seen(rig.clients[aid])  # offered order


async def test_a_person_may_answer_in_their_own_words_instead_of_picking(client, issuer, world, cfg, rig, engine):
    rid, aid = await asked(client, issuer, world, cfg, rig)  # options offered
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await answer(client, issuer, world, rid, req, "neither: latam")).status_code == 200
    await rig.worker("w2").run_once()
    assert {"selectedOptions": [], "response": "neither: latam"} in answers_seen(rig.clients[aid])


async def test_null_for_an_argument_the_model_leaves_out_is_accepted(client, issuer, world, cfg, rig, engine):
    args = {"question": "Notes?", "options": None, "context": None, "allowMultiple": None, "maxSelections": None}
    rid, _ = await asked(client, issuer, world, cfg, rig, args=args)
    req = (await requests_of(client, issuer, world, rid))[0]
    assert (req["status"], req["options"], req["allowMultiple"]) == ("pending", None, False)


async def test_the_former_single_answer_body_is_refused(client, issuer, world, cfg, rig, engine):
    rid, _ = await asked(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    r = await client.post(f"{RUNS(world)}/{rid}/inputs/{req}", json={"answer": "eu"}, headers=H(issuer, world, "builder"))
    assert r.status_code == 422


@pytest.mark.parametrize("needs_approval", [False, True])
async def test_a_question_asked_in_the_same_turn_as_another_tool_call(client, issuer, world, cfg, rig, engine, needs_approval):
    """The question's pause must neither drop nor repeat the other call the model made in the same turn."""
    h = H(issuer, world, "quinn")
    wid, aid = await ask_workflow(client, issuer, world, cfg)
    tool = (
        await mk_tool(
            client,
            issuer,
            world,
            target=f"https://{TOOL_HOST}/run",
            parametersSchema={"type": "object"},
            requiresApproval=needs_approval,
        )
    ).json()
    assert (await client.put(f"{AG(world)}/{aid}/tools/{tool['id']}", headers=h)).status_code == 204
    rig.script(aid, Turn(tool_calls=[(tool["name"], {}), (ASK_HUMAN_NAME, {"question": "Which?"})]), Turn(text="DONE"))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    items = await requests_of(client, issuer, world, rid)
    assert sorted(r["kind"] for r in items) == (["approval", "input"] if needs_approval else ["input"])
    assert rig.tool_hits == []  # nothing runs while the person has not answered
    for r in items:
        if r["kind"] == "approval":
            assert (await decide(client, issuer, world, rid, r["id"])).status_code == 200
        else:
            assert (await answer(client, issuer, world, rid, r["id"], "this one")).status_code == 200
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert len(rig.tool_hits) == 1 and rig.clients[aid].calls == 2
    assert {"selectedOptions": [], "response": "this one"} in answers_seen(rig.clients[aid])
    journaled = [(t, d["tool"]) for t, _, d in await events(engine, rid) if t.startswith("tool.")]
    assert journaled == [("tool.started", tool["name"]), ("tool.completed", tool["name"])]  # the other call is still listed


async def test_the_answer_never_enters_events_or_audit_details(client, issuer, world, cfg, rig, engine):
    rid, aid = await asked(client, issuer, world, cfg, rig, args={"question": "Secret?"})
    req = (await requests_of(client, issuer, world, rid))[0]
    assert (await answer(client, issuer, world, rid, req["id"], ANSWER)).status_code == 200
    await rig.worker("w2").run_once()
    assert ANSWER not in str(await events(engine, rid))
    async with engine.connect() as c:
        assert ANSWER not in str(
            (
                await c.execute(text("select details from audit_logs where details->>'run_id'=:i or target_id=:i"), {"i": rid})
            ).all()
        )
    assert any(ANSWER in x for x in tool_results(rig.clients[aid]))  # only the model (and the request row) sees it


# ------------------------------------------------------------------------------------------------- it can never be skipped
async def test_approve_all_does_not_answer_a_question_for_anyone(client, issuer, world, cfg, rig, engine):
    rid, aid = await asked(client, issuer, world, cfg, rig, approvalPolicy={"mode": "approve_all"})
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and rig.clients[aid].calls == 1
    req = (await requests_of(client, issuer, world, rid))[0]
    assert req["status"] == "pending" and req["kind"] == "input"
    async with engine.connect() as c:
        assert (
            await c.execute(text("select count(*) from audit_logs where action='run.approval_auto' and target_id=:i"), {"i": rid})
        ).scalar_one() == 0


async def test_a_question_cannot_be_approved_only_answered(client, issuer, world, cfg, rig, engine):
    rid, _ = await asked(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    r = await client.post(
        f"{RUNS(world)}/{rid}/approvals/{req}", json={"decision": "approve"}, headers=H(issuer, world, "builder")
    )
    assert r.status_code == 404
    assert (await run_row(engine, rid))[0] == "awaiting_approval"


async def test_answers_are_validated_against_the_options_the_model_offered(client, issuer, world, cfg, rig, engine):
    rid, _ = await asked(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await answer(client, issuer, world, rid, req, selected=["asia"])).status_code == 422
    assert (await answer(client, issuer, world, rid, req, selected=["eu", "us"])).status_code == 422  # single choice
    assert (await answer(client, issuer, world, rid, req, "   ")).status_code == 422
    assert (await answer(client, issuer, world, rid, req)).status_code == 422  # neither a pick nor text
    assert (await answer(client, issuer, world, rid, req, selected=["us"], who="alice")).status_code == 403  # viewer
    assert (await requests_of(client, issuer, world, rid))[0]["status"] == "pending"
    assert (await answer(client, issuer, world, rid, req, selected=["us"])).status_code == 200
    assert (await answer(client, issuer, world, rid, req, selected=["eu"])).status_code == 409  # single use


async def test_a_stale_resume_job_does_not_continue_an_unanswered_question(client, issuer, world, cfg, rig, engine):
    rid, aid = await asked(client, issuer, world, cfg, rig)
    async with engine.begin() as c:
        await c.execute(text("update runs set status='queued' where id=:i"), {"i": rid})
        await c.execute(
            text(
                "insert into background_jobs (queue, kind, payload, run_id, max_attempts) values ('runs','run.resume','{}',:i,3)"
            ),
            {"i": rid},
        )
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and rig.clients[aid].calls == 1
    assert [r["status"] for r in await requests_of(client, issuer, world, rid)] == ["pending"]


async def test_cancelling_while_a_question_is_pending(client, issuer, world, cfg, rig, engine):
    rid, _ = await asked(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))).status_code in (200, 202)
    assert (await run_row(engine, rid))[0] == "cancelled" and (await requests_of(client, issuer, world, rid))[0][
        "status"
    ] == "cancelled"
    assert (await answer(client, issuer, world, rid, req, "eu")).status_code == 409


# --------------------------------------------------------------------------------------------- the model is untrusted
@pytest.mark.parametrize(
    "args",
    [
        {"question": ""},
        {"question": "x" * 2001},
        {"question": "ok", "options": ["only-one"]},
        {"question": "ok", "options": ["a", "a"]},
        {"question": "ok", "options": ["a", "  "]},
        {"question": "ok", "options": [str(i) for i in range(21)]},
        {"question": "   "},
        {"question": "bad \x00 byte"},
        {"question": "ok", "allowMultiple": "yes"},
        {"question": "ok", "options": ["a", "b"], "allowMultiple": True, "maxSelections": 0},
        {"question": "ok", "context": "x" * 2001},
        {"question": "ok", "extra": 1},
        {"question": 5},
        {},
    ],
)
async def test_a_malformed_question_is_rejected_without_bothering_anyone(client, issuer, world, cfg, rig, engine, args):
    rid, aid = await asked(client, issuer, world, cfg, rig, args=args)
    assert (await run_row(engine, rid))[:2] == ("completed", None)  # nobody was asked; the run carried on
    assert await requests_of(client, issuer, world, rid) == [] and rig.clients[aid].calls == 2
    assert "input.invalid_question" in [t for t, _, _ in await events(engine, rid)]
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from tool_invocations where run_id=:i"), {"i": rid})).scalar_one() == 0


async def test_the_tool_gate_still_applies_when_the_initiator_loses_tool_execute_while_waiting(
    client, issuer, world, cfg, rig, engine
):
    rid, aid = await asked(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    async with engine.begin() as c:
        await c.execute(
            text(
                "delete from project_member_roles where project_id=:p and membership_id=(select id from project_memberships where project_id=:p and user_id=:u)"
            ),
            {"p": P(world), "u": world.ids["users"]["quinn"]},
        )
        await c.execute(
            text(
                "insert into project_member_roles (membership_id, role_id, project_id) select m.id, r.id, :p from project_memberships m, roles r "
                "where m.project_id=:p and m.user_id=:u and r.name='project_viewer' and r.built_in"
            ),
            {"p": P(world), "u": world.ids["users"]["quinn"]},
        )
    assert (await answer(client, issuer, world, rid, req, selected=["eu"])).status_code == 200
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == (
        "failed",
        "tool.denied.permission",
    )  # answering is not authorisation to run the tool
    assert answers_seen(rig.clients[aid]) == []


# ------------------------------------------------------------------------------------------ the built-in function is fixed
async def test_nobody_can_define_a_tool_that_replaces_the_built_in_question(client, issuer, world):
    h = H(issuer, world, "quinn")
    url = f"/api/v1/projects/{P(world)}/tools"
    base = {"target": f"https://{TOOL_HOST}/run", "parametersSchema": {"type": "object"}, "effect": "read"}
    base |= {"timeoutSeconds": 5, "maxRetries": 0}
    for name in (ASK_HUMAN_NAME, ASK_HUMAN_NAME.upper(), f"  {ASK_HUMAN_NAME} "):
        r = await client.post(url, json={**base, "name": name}, headers=h)
        assert r.status_code == 422 and "reserved" in r.text, (name, r.text[:200])
    native = await client.post(url, json={**base, "name": f"n-{uuid.uuid4().hex[:6]}", "kind": "native"}, headers=h)
    assert native.status_code == 422 and "no executor" in native.text


async def test_rest_tools_are_unaffected(client, issuer, world, cfg, rig, engine):
    wid, aid, tool, _ = await approval_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(tool_calls=[(tool, {"to": "x"})]), Turn(text="DONE"))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    req = (await requests_of(client, issuer, world, rid))[0]
    assert req["kind"] == "approval" and req["tool"] == tool  # still an approval, not a question
    assert req["allowText"] is None and req["response"] is None


# ============================== gaps found by mutation checks: the answer lookup is exercised directly ===========================
def gate_for(engine, world, run_id, agent_id=None):
    from decimal import Decimal

    from nexus.domain.budgets import Limits
    from nexus.maf.middleware import RunFailureState
    from nexus.maf.tools import RunToolContext, ToolGate

    lim = Limits(max_tokens=10**9, max_cost=Decimal(1000), max_turns=1000, max_tool_calls=100)
    ctx = RunToolContext(uuid.UUID(str(run_id)), uuid.UUID(P(world)), agent_id, uuid.UUID(world.ids["users"]["quinn"]), lim, None)
    return ToolGate(engine, ctx, secrets=None, egress=None, executor=None, state=RunFailureState())  # type: ignore[arg-type]


async def call_id_of(engine, rid):
    async with engine.connect() as c:
        return (await c.execute(text("select arguments->>'callId' from human_requests where run_id=:i"), {"i": rid})).scalar_one()


async def test_the_stored_answer_is_found_only_for_that_run_that_call_and_only_once_provided(
    client, issuer, world, cfg, rig, engine
):
    rid_a, _ = await asked(client, issuer, world, cfg, rig)  # run A
    rid_b, _ = await asked(client, issuer, world, cfg, rig)  # run B (a separate run, also waiting)
    call_a = await call_id_of(engine, rid_a)
    async with engine.begin() as c:  # force the SAME call id in both runs
        await c.execute(
            text("update human_requests set arguments = jsonb_set(arguments, '{callId}', cast(:a as jsonb)) where run_id = :i"),
            {"a": json.dumps(call_a), "i": rid_b},
        )
    ga, gb = gate_for(engine, world, rid_a), gate_for(engine, world, rid_b)
    assert (await ga._answer(call_a)).error_code == "human.no_answer"  # pending is not an answer
    req_a = (await requests_of(client, issuer, world, rid_a))[0]["id"]
    assert (await answer(client, issuer, world, rid_a, req_a, selected=["eu"])).status_code == 200
    ok = await ga._answer(call_a)
    assert ok.ok and unwrap(ok.content) == {"selectedOptions": ["eu"], "response": None}  # provided, right run, right call
    assert (await ga._answer("some-other-call")).error_code == "human.no_answer"  # right run, WRONG call
    other = await gb._answer(call_a)  # right call id, WRONG run (B is still unanswered)
    assert other.error_code == "human.no_answer" and "eu" not in other.content


async def test_only_an_agent_may_call_the_built_in_question(client, issuer, world, cfg, rig, engine):
    from nexus.maf.tools import ASK_HUMAN_TOOL_ID, ToolRefusedError

    rid, _ = await asked(client, issuer, world, cfg, rig)
    with pytest.raises(ToolRefusedError) as refused:  # a workflow tool step has no agent
        await gate_for(engine, world, rid).run(ASK_HUMAN_TOOL_ID, ASK_HUMAN_NAME, "call-1", {"question": "?"})
    assert refused.value.code == "tool.denied.unknown_tool"


# ----------------------------------------------------------------------------------------- several questions in ONE call
def batch(count):
    return {"questions": [{"question": f"Question {n}?"} for n in range(count)]}


async def tool_calls_used(engine, rid):
    async with engine.connect() as c:
        return (
            await c.execute(text("select tool_calls from budget_usage where run_id=:i and scope_key='run'"), {"i": rid})
        ).scalar_one()


@pytest.mark.parametrize("count", [1, 5, 25])  # no fixed number; 25 is far above the agent's limit of 10 tool calls
async def test_a_list_of_questions_is_one_tool_call(client, issuer, world, cfg, rig, engine, count):
    rid, aid = await asked(client, issuer, world, cfg, rig, args=batch(count))
    items = await requests_of(client, issuer, world, rid)
    assert [r["question"] for r in items] == [f"Question {n}?" for n in range(count)]  # all together, in the order asked
    assert {(r["kind"], r["status"], r["tool"]) for r in items} == {("input", "pending", ASK_HUMAN_NAME)}
    log = await events(engine, rid)
    assert [t for t, _, _ in log].count("input.requested") == count
    async with engine.connect() as c:
        named = (
            await c.execute(
                text("select data->>'requestId' from run_events where run_id=:i and type='input.requested' order by seq"),
                {"i": rid},
            )
        ).scalars()
        assert list(named) == [r["id"] for r in items]  # each event names its own question
    for n, r in enumerate(items):
        response = await answer(client, issuer, world, rid, r["id"], f"reply {n}")
        assert response.json()["runResumed"] is (n == count - 1)  # only once every question is answered
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None) and rig.clients[aid].calls == 2
    expected = [{"question": f"Question {n}?", "selectedOptions": [], "response": f"reply {n}"} for n in range(count)]
    assert {"answers": expected} in answers_seen(rig.clients[aid])  # one result holding every answer
    assert len(tool_results(rig.clients[aid])) == 1
    assert await tool_calls_used(engine, rid) == 1
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from tool_invocations where run_id=:i"), {"i": rid})).scalar_one() == 1


async def test_each_listed_question_keeps_its_own_options_and_rules(client, issuer, world, cfg, rig, engine):
    args = {
        "questions": [
            {"question": "Region?", "options": ["eu", "us"]},
            {"question": "Teams?", "options": ["a", "b", "c"], "allowMultiple": True, "maxSelections": 2, "context": "why"},
            {"question": "Notes?", "options": None},
        ]
    }
    rid, aid = await asked(client, issuer, world, cfg, rig, args=args)
    one, two, three = await requests_of(client, issuer, world, rid)
    assert (one["options"], one["allowMultiple"]) == (["eu", "us"], False)
    assert (two["allowMultiple"], two["maxSelections"], two["context"]) == (True, 2, "why")
    assert three["options"] is None
    assert (await answer(client, issuer, world, rid, one["id"], selected=["eu", "us"])).status_code == 422
    assert (await answer(client, issuer, world, rid, one["id"], selected=["eu"])).status_code == 200
    assert (await answer(client, issuer, world, rid, two["id"], selected=["c", "a"])).status_code == 200
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and rig.clients[aid].calls == 1  # one still open
    assert (await answer(client, issuer, world, rid, three["id"], "none")).status_code == 200
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    [seen] = answers_seen(rig.clients[aid])
    assert [a["selectedOptions"] for a in seen["answers"]] == [["eu"], ["a", "c"], []]


@pytest.mark.parametrize("answered", [1, 0])
async def test_listed_questions_that_expire(client, issuer, world, cfg, rig, engine, answered):
    rid, aid = await asked(client, issuer, world, cfg, rig, args=batch(2))
    items = await requests_of(client, issuer, world, rid)
    for r in items[:answered]:
        assert (await answer(client, issuer, world, rid, r["id"], "yes")).status_code == 200
    async with engine.begin() as c:
        await c.execute(
            text("update human_requests set expires_at = now() - interval '1 second' where run_id=:i and status='pending'"),
            {"i": rid},
        )
    await rig.worker("w2").run_once()  # expires what is open, then resumes
    assert (await run_row(engine, rid))[:2] == ("completed", None) and rig.clients[aid].calls == 2
    if answered:
        assert answers_seen(rig.clients[aid]) == [
            {
                "answers": [
                    {"question": "Question 0?", "selectedOptions": [], "response": "yes"},
                    {"question": "Question 1?", "unanswered": "expired"},
                ]
            }
        ]
    else:
        assert answers_seen(rig.clients[aid]) == []  # nobody answered anything: the call is rejected


@pytest.mark.parametrize(
    "args",
    [
        {"questions": []},
        {"questions": "Which?"},
        {"questions": [{"question": "fine"}, {"question": "   "}]},
        {"questions": [{"question": "fine"}, {"question": "ok", "options": ["only-one"]}]},
        {"questions": [{"question": "fine", "extra": 1}]},
        {"questions": [{"question": "fine"}], "question": "both forms"},
        {"questions": [{}]},
    ],
)
async def test_a_malformed_list_is_rejected_as_a_whole(client, issuer, world, cfg, rig, engine, args):
    rid, aid = await asked(client, issuer, world, cfg, rig, args=args)
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert await requests_of(client, issuer, world, rid) == [] and rig.clients[aid].calls == 2
