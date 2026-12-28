"""MCP credentials are personal: the real API, worker and PostgreSQL, real SDK servers on loopback, a fake chat model.

quinn (project administrator) and builder (project builder) are two people of one project. Each connects their own account."""

import uuid

import pytest
from sqlalchemy import text

from nexus.application import mcp_store
from nexus.infrastructure.secrets.crypto import AesGcmCredentialCipher
from tests.api.conftest import TEST_CREDENTIAL_KEYS
from tests.api.mcp_support import TOKEN, Admin, integrations, mcp_client, remote, wire  # noqa: F401
from tests.api.test_api_keys_api import PEPPER_NAME, bearer, make
from tests.api.test_ask_human_e2e import answer, asked
from tests.api.test_hitl_e2e import decide, requests_of
from tests.api.test_mcp_worker_e2e import Case, case, mcp_rig  # noqa: F401  (fixtures)
from tests.api.test_members_api import M, uid
from tests.api.test_runs_api import AG, RUNS, cfg  # noqa: F401  (cfg is an autouse fixture)
from tests.api.test_tools_api import H, P, tools
from tests.api.test_worker_e2e import events, rig, run_row  # noqa: F401
from tests.fakes.chat_client import Turn

BUILDER_TOKEN = "mcp-tok-builder-5d0a3f71c2b94e86"
LEGACY_TOKEN = "mcp-tok-legacy-project-91be44d0aa17"


def person(case: Case, who: str) -> Admin:
    return Admin(case.client, case.issuer, case.world, who)


async def stored(engine, sid: str) -> dict[tuple[str, str | None], tuple[bool, str]]:
    """(scope, user id) -> (a value is stored, state)."""
    async with engine.connect() as c:
        rows = await c.execute(
            text("select scope, user_id, ciphertext is not null, state from mcp_credentials where server_id = :s"), {"s": sid}
        )
        return {(scope, str(user) if user else None): (held, state) for scope, user, held, state in rows}


def mine(world, who: str) -> tuple[str, str]:
    return ("user", uid(world, who))


async def add_project_credential(engine, world, sid: str, url: str, token: str = LEGACY_TOKEN) -> None:
    """A credential for the whole project, as one stored before credentials became personal."""
    cipher, credential_id = AesGcmCredentialCipher.from_text(TEST_CREDENTIAL_KEYS), uuid.uuid4()
    key_id, blob = cipher.encrypt(f'{{"token": "{token}"}}', context=mcp_store.credential_context(credential_id, url))
    async with engine.begin() as c:
        await c.execute(
            text(
                "insert into mcp_credentials (id, project_id, server_id, scope, kind, encryption_key_id, ciphertext) "
                "values (:i, :p, :s, 'project', 'bearer', :k, :b)"
            ),
            {"i": credential_id, "p": P(world), "s": sid, "k": key_id, "b": blob},
        )


async def start(case: Case, who: str, expect: tuple, *, worker: str = "w1", **body) -> str:
    payload = {"workflowId": case.workflow, "instruction": "go", "inputs": {"topic": "t"}, **body}
    r = await case.client.post(RUNS(case.world), json=payload, headers=H(case.issuer, case.world, who))
    assert r.status_code == 202, r.text
    rid = r.json()["id"]
    await case.rig.worker(worker).run_once()
    assert (await run_row(case.engine, rid))[:2] == expect, await events(case.engine, rid)
    return rid


async def work(case: Case, rid: str, expect: tuple, worker: str = "w2") -> None:
    await case.rig.worker(worker).run_once()
    assert (await run_row(case.engine, rid))[:2] == expect, await events(case.engine, rid)


async def waiting(case: Case, rid: str, who: str = "quinn") -> list[dict]:
    return [r for r in await requests_of(case.client, case.issuer, case.world, rid, who) if r["status"] == "pending"]


def sent_authorizations(server, since: int = 0) -> set[str]:
    return {headers.get("authorization", "") for headers in server.effects.headers[since:]}


# -- which credential a run uses -----------------------------------------------------------------------------------------
async def test_a_run_uses_only_the_credential_of_the_person_who_started_it(case, cfg, engine, world):
    async with remote(wire()) as server:
        await case.build(cfg, server, auth="bearer", effect="read", requiresApproval=False)  # quinn connects TOKEN
        await add_project_credential(engine, world, case.sid, server.url)

        before = len(server.effects.requests)
        case.script(case.call(), Turn(text="never"))
        await start(case, "builder", ("failed", "tool.denied.credential_unavailable"))
        assert len(server.effects.requests) == before  # neither quinn's nor the project's stood in

        await person(case, "builder").credential(case.sid, token=BUILDER_TOKEN)
        case.script(case.call(), Turn(text="ok"))
        await start(case, "builder", ("completed", None))
        assert sent_authorizations(server, before) == {f"Bearer {BUILDER_TOKEN}"}

        before = len(server.effects.requests)
        case.script(case.call(), Turn(text="ok"))
        await start(case, "quinn", ("completed", None))
        assert sent_authorizations(server, before) == {f"Bearer {TOKEN}"}

        r = await case.client.delete(f"{case.admin.base}/{case.sid}/my-credential", headers=case.admin.headers)
        assert r.status_code == 204, r.text
        before = len(server.effects.requests)
        case.script(case.call(), Turn(text="never"))
        await start(case, "quinn", ("failed", "tool.denied.credential_unavailable"))
        assert len(server.effects.requests) == before
        assert LEGACY_TOKEN not in str(server.effects.headers)


async def test_a_project_credential_is_not_used_to_test_or_synchronise(case, cfg, engine, world):
    async with remote(wire(), token=LEGACY_TOKEN) as server:
        sid = (await case.admin.create(server.url, "bearer"))["id"]
        await add_project_credential(engine, world, sid, server.url)
        seen = await case.admin.get(sid)
        assert (seen["credential"], seen["problem"], seen["credentialScope"]) == (None, "credential_unavailable", "user")
        result = (await case.admin.post(f"{sid}/test")).json()
        assert (result["ok"], result["errorCode"]) == (False, "mcp.authorization_required")
        r = await case.admin.post(f"{sid}/sync", 409)
        assert r.json()["code"] == "mcp.authorization_required"
        assert server.effects.requests == []


# -- one person's failure ------------------------------------------------------------------------------------------------
async def test_one_persons_refused_token_leaves_the_integration_alone(case, cfg, engine, world):
    builder = person(case, "builder")
    async with remote(wire()) as server:
        await case.build(cfg, server, auth="bearer", effect="read", requiresApproval=False)
        await builder.credential(case.sid, token=BUILDER_TOKEN)
        server.proxy.token = TOKEN  # from now on the server refuses the builder's token
        case.script(case.call(), Turn(text="never"))
        await start(case, "builder", ("failed", "mcp.auth_failed"))

        shared = await case.admin.get(case.sid)
        assert (shared["state"], shared["lastError"], shared["problem"]) == ("connected", None, None)
        assert shared["credential"]["state"] == "active"
        own = await builder.get(case.sid)
        assert (own["credential"]["state"], own["problem"]) == ("reauth_required", "credential_unavailable")

        for action, expect in (("test", 200), ("sync", 502)):  # nor does their own test or synchronisation
            r = await builder.post(f"{case.sid}/{action}", expect)
            assert "mcp.auth_failed" in r.text
            shared = await case.admin.get(case.sid)
            assert (shared["state"], shared["lastError"]) == ("connected", None), action

        case.script(case.call(), Turn(text="ok"))
        await start(case, "quinn", ("completed", None))


@pytest.mark.parametrize(
    "listed, code",
    [((wire("other"),), "mcp.tool_unavailable"), ((wire(description="narrower"),), "mcp.definition_changed")],
)
async def test_what_only_one_persons_account_sees_leaves_the_integration_alone(case, cfg, listed, code):
    async with remote(wire()) as server:
        await case.build(cfg, server, auth="bearer", effect="read", requiresApproval=False)
        await person(case, "builder").credential(case.sid, token=BUILDER_TOKEN)
        approved = tuple(server.catalogue.tools)
        server.catalogue.tools = listed  # what the builder's account is shown
        case.script(case.call(), Turn(text="never"))
        await start(case, "builder", ("failed", code))
        assert server.proxy.calls == 0
        server.catalogue.tools = approved
        shared = await case.admin.get(case.sid)
        assert (shared["state"], shared["lastError"], shared["credential"]["state"]) == ("connected", None, "active")
        case.script(case.call(), Turn(text="ok"))
        await start(case, "quinn", ("completed", None))


# -- approvals -------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("starter, other", [("quinn", "builder"), ("builder", "quinn")])
async def test_only_the_starter_may_approve_a_call_made_with_their_account(case, cfg, engine, starter, other):
    async with remote(wire()) as server:
        await case.build(cfg, server, auth="bearer")
        await person(case, "builder").credential(case.sid, token=BUILDER_TOKEN)
        case.script(case.call(), Turn(text="finished"))
        rid = await start(case, starter, ("awaiting_approval", None))
        [request] = await waiting(case, rid, other)
        assert request["starterOnly"] is True and (await waiting(case, rid, starter))[0]["starterOnly"] is False

        for body in ({}, {"approveAllForRun": True}):
            r = await decide(case.client, case.issuer, case.world, rid, request["id"], who=other, **body)
            assert r.status_code == 403 and r.json()["code"] == "run.starter_only", r.text
        assert len(await waiting(case, rid)) == 1 and server.proxy.calls == 0
        async with engine.connect() as c:
            policy = (await c.execute(text("select approval_policy from runs where id = :i"), {"i": rid})).scalar_one()
        assert policy == {"mode": "ask"}

        assert (await decide(case.client, case.issuer, case.world, rid, request["id"], who=starter)).status_code == 200
        await work(case, rid, ("completed", None))
        assert server.proxy.calls == 1


async def test_someone_else_may_reject_a_call_made_with_the_starters_account(case, cfg):
    async with remote(wire()) as server:
        await case.build(cfg, server, auth="bearer")
        case.script(case.call(), Turn(text="fine"))
        rid = await start(case, "quinn", ("awaiting_approval", None))
        [request] = await waiting(case, rid)
        r = await decide(case.client, case.issuer, case.world, rid, request["id"], "reject", who="builder")
        assert r.status_code == 200, r.text
        await work(case, rid, ("completed", None))
        assert server.proxy.calls == 0


async def test_approve_all_by_someone_else_never_covers_the_starters_account(case, cfg):
    async with remote(wire("open")) as public, remote(wire("own")) as private:
        await case.build(cfg, public, name="open")  # needs no account: anyone with run:approve may approve it
        open_tool = case.tool
        sid = (await case.admin.create(private.url, "bearer"))["id"]
        await case.admin.credential(sid, token=TOKEN)
        own = await case.admin.ready_tool(sid, "own")
        link = f"{AG(case.world)}/{case.agent}/tools/{own['toolId']}"
        assert (await case.client.put(link, headers=case.admin.headers)).status_code == 204
        note = {"note": "hello"}
        both = Turn(tool_calls=[(open_tool, note), (own["toolName"], note)])
        case.script(both, both, both, Turn(text="DONE"))

        rid = await start(case, "quinn", ("awaiting_approval", None))
        requests = {r["tool"]: r["id"] for r in await waiting(case, rid)}
        r = await decide(case.client, case.issuer, case.world, rid, requests[open_tool], who="builder", approveAllForRun=True)
        assert r.status_code == 200, r.text
        assert r.json() == {"status": "approved", "runResumed": False, "approvedRequestIds": [requests[open_tool]]}

        assert (
            await decide(case.client, case.issuer, case.world, rid, requests[own["toolName"]], who="quinn")
        ).status_code == 200
        await work(case, rid, ("awaiting_approval", None))  # the next turn: the other person's grant covers `open` only
        [later] = await waiting(case, rid)
        assert later["tool"] == own["toolName"] and (public.proxy.calls, private.proxy.calls) == (1, 1)
        items = await requests_of(case.client, case.issuer, case.world, rid)
        assert [(i["tool"], i["status"], i["decidedVia"]) for i in items[2:] if i["tool"] == open_tool] == [
            (open_tool, "approved", "approve_all")
        ]

        r = await decide(case.client, case.issuer, case.world, rid, later["id"], who="quinn", approveAllForRun=True)
        assert r.status_code == 200, r.text
        await work(case, rid, ("completed", None), "w3")  # the starter's own grant covers the third turn too
        assert (public.proxy.calls, private.proxy.calls) == (3, 3)


async def test_the_gate_refuses_a_call_someone_else_approved(case, cfg, engine, world):
    """Whatever let such a decision through, the call itself is not made."""
    async with remote(wire()) as server:
        await case.build(cfg, server, auth="bearer")
        case.script(case.call(), Turn(text="never"))
        rid = await start(case, "quinn", ("awaiting_approval", None))
        [request] = await waiting(case, rid)
        assert (await decide(case.client, case.issuer, case.world, rid, request["id"], who="quinn")).status_code == 200
        async with engine.begin() as c:
            await c.execute(
                text("update human_requests set decided_by = :u where id = :i"), {"u": uid(world, "builder"), "i": request["id"]}
            )
        await work(case, rid, ("failed", "tool.denied.approval_not_by_starter"))
        assert server.proxy.calls == 0


# -- resume and questions --------------------------------------------------------------------------------------------------
async def test_only_the_starter_resumes_a_run_that_acts_with_their_account(case, cfg):
    async with remote(wire()) as server:
        await case.build(cfg, server, auth="bearer", effect="read", requiresApproval=False)
        case.script(case.call(), Turn(text="never"))
        rid = await start(case, "builder", ("failed", "tool.denied.credential_unavailable"))
        url = f"{RUNS(case.world)}/{rid}/resume"
        r = await case.client.post(url, json={}, headers=H(case.issuer, case.world, "quinn"))  # holds run:cancel_any
        assert r.status_code == 403 and r.json()["code"] == "run.starter_only", r.text
        r = await case.client.post(url, json={}, headers=H(case.issuer, case.world, "builder"))
        assert r.status_code == 202, r.text


async def test_only_the_starter_answers_a_run_that_acts_with_their_account(case, cfg):
    async with remote(wire()) as server:
        await case.build(cfg, server, auth="bearer", effect="read", requiresApproval=False)
        case.script(Turn(tool_calls=[("ask_human", {"question": "Which one?"})]), Turn(text="DONE"))
        rid = await start(case, "quinn", ("awaiting_approval", None))
        [question] = await waiting(case, rid, "builder")
        assert question["starterOnly"] is True
        r = await answer(case.client, case.issuer, case.world, rid, question["id"], "that one", who="builder")
        assert r.status_code == 403 and r.json()["code"] == "run.starter_only", r.text
        r = await answer(case.client, case.issuer, case.world, rid, question["id"], "this one", who="quinn")
        assert r.status_code == 200, r.text
        await work(case, rid, ("completed", None))


async def test_runs_without_a_personal_account_are_answered_and_resumed_as_before(client, issuer, world, cfg, rig, engine):
    rid, _ = await asked(client, issuer, world, cfg, rig)
    [question] = [r for r in await requests_of(client, issuer, world, rid, "builder") if r["status"] == "pending"]
    assert question["starterOnly"] is False
    r = await answer(client, issuer, world, rid, question["id"], selected=("eu",), who="builder")
    assert r.status_code == 200, r.text


# -- whose credential it is ------------------------------------------------------------------------------------------------
async def test_nobody_reads_replaces_or_removes_another_persons_credential(case, cfg, engine, world):
    builder = person(case, "builder")
    async with remote(wire(), token=TOKEN) as server:
        await case.build(cfg, server, auth="bearer")
        sid = case.sid
        original = await stored(engine, sid)
        async with engine.connect() as c:
            sealed = (
                await c.execute(text("select ciphertext from mcp_credentials where server_id = :s"), {"s": sid})
            ).scalar_one()

        seen = await builder.get(sid)
        assert seen["credential"] is None and seen["problem"] == "credential_unavailable"
        r = await case.client.delete(f"{builder.base}/{sid}/my-credential", headers=builder.headers)
        assert r.status_code == 204 and await stored(engine, sid) == original

        await builder.credential(sid, token=BUILDER_TOKEN)
        assert await stored(engine, sid) == original | {mine(world, "builder"): (True, "active")}
        responses = [
            (await case.client.get(path, headers=builder.headers)).text
            for path in (builder.base, f"{builder.base}/{sid}", f"{builder.base}/{sid}/tools", tools(world))
        ]
        assert all(TOKEN not in body and BUILDER_TOKEN not in body for body in responses)
        r = await case.client.delete(f"{builder.base}/{sid}/my-credential", headers=builder.headers)
        assert r.status_code == 204
        assert await stored(engine, sid) == original | {mine(world, "builder"): (False, "revoked")}
        async with engine.connect() as c:
            kept = await c.execute(
                text("select ciphertext from mcp_credentials where server_id = :s and user_id = :u"),
                {"s": sid, "u": uid(world, "quinn")},
            )
            assert bytes(kept.scalar_one()) == bytes(sealed)

        # a viewer holds no tool:execute; someone outside the project, and another project's path, find nothing
        path = f"{case.admin.base}/{sid}/my-credential"
        body = {"token": BUILDER_TOKEN}
        assert (await case.client.put(path, json=body, headers=H(case.issuer, world, "alice"))).status_code == 403
        assert (await case.client.put(path, json=body, headers=H(case.issuer, world, "bob"))).status_code == 404
        elsewhere = f"{integrations(world, 'B')}/{sid}/my-credential"  # bob can look at project B, not at A's integration
        assert (await case.client.delete(elsewhere, headers=H(case.issuer, world, "bob"))).status_code == 404

    async with engine.connect() as c:
        logged = (
            await c.execute(
                text("select coalesce(string_agg(to_jsonb(a)::text, ' '), '') from audit_logs a where project_id = :p"),
                {"p": P(world)},
            )
        ).scalar_one()
    assert TOKEN not in logged and BUILDER_TOKEN not in logged and "integration.credential_remove" in logged


async def test_an_api_key_cannot_connect_an_account(case, secret_store, engine, world):
    secret_store.values[PEPPER_NAME] = "test-pepper-" + "x" * 24
    sid = (await case.admin.create("http://127.0.0.1:9/mcp", "bearer"))["id"]
    key = await make(case.client, case.issuer, world, scopes=("tool:read", "tool:execute"))
    assert key.status_code == 201, key.text
    r = await case.client.put(
        f"{case.admin.base}/{sid}/my-credential", json={"token": TOKEN}, headers=bearer(key.json()["token"])
    )
    assert r.status_code == 403 and "only a person" in r.text, r.text
    assert await stored(engine, sid) == {}


async def test_assigning_and_activating_need_no_account_and_availability_is_the_viewers(case, cfg, world):
    builder = person(case, "builder")
    async with remote(wire()) as server:
        await case.build(cfg, server, auth="bearer")  # quinn connected; the builder has not
        await builder.post(f"{case.sid}/tools/{case.entry['id']}/deactivate")
        await builder.activate(case.sid, case.entry)
        spare = await case.client.post(
            AG(world), json={"name": f"ag-{uuid.uuid4().hex[:8]}", "instructions": "x"}, headers=builder.headers
        )
        link = f"{AG(world)}/{spare.json()['id']}/tools/{case.tool_id}"
        assert (await case.client.put(link, headers=builder.headers)).status_code == 204

        for who, expected in ((builder, (False, "credential_unavailable", True)), (case.admin, (True, None, True))):
            [tool] = (await case.client.get(tools(world), headers=who.headers)).json()
            found = tool["integration"]
            assert (found["available"], found["unavailableReason"], found["assignable"]) == expected
            assert (await who.catalog(case.sid))["act"]["unavailableReason"] == expected[1]


# -- when credentials are destroyed -------------------------------------------------------------------------------------
async def two_accounts(case: Case, url: str = "http://127.0.0.1:9/mcp") -> str:
    sid = (await case.admin.create(url, "bearer"))["id"]
    await case.admin.credential(sid, token=TOKEN)
    await person(case, "builder").credential(sid, token=BUILDER_TOKEN)
    return sid


async def held(engine, sid: str, world) -> tuple[bool, bool]:
    rows = await stored(engine, sid)
    return rows[mine(world, "quinn")][0], rows[mine(world, "builder")][0]


async def test_leaving_the_project_destroys_what_the_person_stored(case, engine, world):
    sid = await two_accounts(case)
    r = await case.client.delete(f"{M(world)}/{uid(world, 'builder')}", headers=case.admin.headers)
    assert r.status_code == 204, r.text
    assert await held(engine, sid, world) == (True, False)


async def test_suspending_a_member_destroys_what_the_person_stored(case, engine, world):
    sid = await two_accounts(case)
    roles = (await case.client.get(f"{M(world)}/{uid(world, 'builder')}/roles", headers=case.admin.headers)).json()["items"]
    r = await case.client.put(
        f"{M(world)}/{uid(world, 'builder')}",
        json={"roleIds": [role["id"] for role in roles], "status": "suspended"},
        headers=case.admin.headers,
    )
    assert r.status_code == 200, r.text
    assert await held(engine, sid, world) == (True, False)


async def test_disabling_a_user_destroys_what_the_person_stored(case, engine, world):
    sid = await two_accounts(case)
    r = await case.client.post(f"/api/v1/admin/users/{uid(world, 'builder')}/disable", headers=H(case.issuer, world, "useradm"))
    assert r.status_code == 200, r.text
    assert await held(engine, sid, world) == (True, False)


async def test_disconnecting_the_integration_destroys_every_credential(case, engine, world):
    sid = await two_accounts(case)
    await case.admin.post(f"{sid}/disconnect")
    assert await held(engine, sid, world) == (False, False)
    # connecting an account again does not reconnect the integration for the project
    await person(case, "builder").credential(sid, token=BUILDER_TOKEN)
    assert (await case.admin.get(sid))["state"] == "disconnected"


async def test_moving_to_another_origin_destroys_every_credential(case, engine, world):
    sid = await two_accounts(case)
    version = (await case.admin.get(sid))["version"]
    r = await case.client.patch(
        f"{case.admin.base}/{sid}",
        json={"url": "http://127.0.0.1:10/mcp"},
        headers=case.admin.headers | {"If-Match": f'"{version}"'},
    )
    assert r.status_code == 200, r.text
    assert await held(engine, sid, world) == (False, False)


async def test_key_rotation_reseals_every_stored_credential(case, engine, world):
    sid = await two_accounts(case)
    await add_project_credential(engine, world, sid, "http://127.0.0.1:9/mcp")
    new_key = "test-k2:" + "dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXU="
    rotated = AesGcmCredentialCipher.from_text(f"{new_key},{TEST_CREDENTIAL_KEYS}")
    async with engine.connect() as c:  # rolled back: the database keeps what it had
        await c.execute(  # whatever else a database holds may be sealed with keys this test does not have
            text(
                "update mcp_credentials set ciphertext = null, encryption_key_id = null, state = 'revoked' where server_id <> :s"
            ),
            {"s": sid},
        )
        assert await mcp_store.reencrypt_credentials(c, rotated) == 3
        keys = await c.execute(text("select encryption_key_id from mcp_credentials where server_id = :s"), {"s": sid})
        assert keys.scalars().all() == ["test-k2"] * 3
        await c.rollback()
