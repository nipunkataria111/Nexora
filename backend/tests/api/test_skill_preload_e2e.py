"""Skill preload end to end: attachment API -> run snapshot -> worker -> HITL pause -> resume from the Postgres checkpoint."""

import uuid

from sqlalchemy import text

from nexus.domain.hitl import ASK_HUMAN_NAME
from nexus.maf.agents import load_agent_spec, spec_from_snapshot
from nexus.maf.skills import PRELOAD_OPEN
from tests.api.test_ask_human_e2e import answer, ask_workflow, tool_results
from tests.api.test_hitl_e2e import requests_of, start
from tests.api.test_runs_api import AG, cfg  # noqa: F401  (cfg is an autouse fixture)
from tests.api.test_skills_api import LIB, active_skill, cleanup, etag, update_body  # noqa: F401  (cleanup is autouse)
from tests.api.test_tools_api import H, P
from tests.api.test_worker_e2e import rig, run_row  # noqa: F401
from tests.fakes.chat_client import Turn

ASK = Turn(tool_calls=[(ASK_HUMAN_NAME, {"question": "Which region?", "options": ["eu", "us"]})])


def url(world, agent_id):
    return f"{AG(world)}/{agent_id}/skills"


async def attach(client, issuer, world, agent_id, skill_id, who="quinn", **body):
    return await client.put(url(world, agent_id), json={"skillId": skill_id, **body}, headers=H(issuer, world, who))


async def flags(client, issuer, world, agent_id) -> dict[str, bool]:
    items = (await client.get(url(world, agent_id), headers=H(issuer, world, "quinn"))).json()["items"]
    return {i["name"]: i["preload"] for i in items}


async def deactivate(client, issuer, world, skill_id):
    h = {**H(issuer, world, "sysadm"), "If-Match": await etag(client, issuer, world, skill_id)}
    assert (await client.patch(f"{LIB}/{skill_id}", json={"status": "inactive"}, headers=h)).status_code == 200


async def snapshot_of(engine, rid, agent_id):
    async with engine.connect() as c:
        snap = (await c.execute(text("select config_snapshot from runs where id = :i"), {"i": rid})).scalar_one()
    return snap["agents"][agent_id]


async def spec_skills(engine, world, agent_id, snap):
    async with engine.connect() as c:
        spec = await spec_from_snapshot(c, uuid.UUID(P(world)), uuid.UUID(agent_id), snap)
    return {r.name: (r.preload, r.body) for r in spec.skills}


async def two_skills(client, issuer, world, cfg_id):
    """A one-agent workflow with one preloaded and one on-demand skill."""
    wid, aid = await ask_workflow(client, issuer, world, cfg_id)
    hot = await active_skill(client, issuer, world, body="HOT-BODY-v1")
    cold = await active_skill(client, issuer, world, body="COLD-BODY-v1")
    assert (await attach(client, issuer, world, aid, hot["id"], preload=True)).status_code == 204
    assert (await attach(client, issuer, world, aid, cold["id"])).status_code == 204
    return wid, aid, hot, cold


# -- configuration ---------------------------------------------------------------------------------------------------------------
async def test_preload_is_unset_by_default_kept_when_omitted_and_permission_checked(client, issuer, world, cfg, engine):
    _, aid, hot, cold = await two_skills(client, issuer, world, cfg)
    assert await flags(client, issuer, world, aid) == {hot["name"]: True, cold["name"]: False}
    assert (await attach(client, issuer, world, aid, hot["id"])).status_code == 204  # re-attach without the field
    assert (await flags(client, issuer, world, aid))[hot["name"]] is True
    assert (await attach(client, issuer, world, aid, hot["id"], preload=False)).status_code == 204
    assert (await flags(client, issuer, world, aid))[hot["name"]] is False
    detail = await client.get(f"{url(world, aid)}/{hot['id']}", headers=H(issuer, world, "quinn"))
    assert detail.json()["preload"] is False

    denied = await attach(client, issuer, world, aid, hot["id"], who="dave", preload=True)
    assert denied.status_code in (401, 403)
    assert (await flags(client, issuer, world, aid))[hot["name"]] is False
    await deactivate(client, issuer, world, hot["id"])
    assert (await attach(client, issuer, world, aid, hot["id"], preload=True)).status_code == 404


async def test_a_copy_can_be_preloaded(client, issuer, world, cfg, engine):
    _, aid = await ask_workflow(client, issuer, world, cfg)
    source = await active_skill(client, issuer, world, body="COPIED")
    r = await client.post(
        f"{url(world, aid)}/copies", json={"skillId": source["id"], "preload": True}, headers=H(issuer, world, "quinn")
    )
    assert r.status_code == 201, r.text
    async with engine.connect() as c:
        spec = await load_agent_spec(c, uuid.UUID(P(world)), uuid.UUID(aid))
    assert [(s.preload, s.body) for s in spec.skills] == [(True, "COPIED")]


async def test_patch_changes_only_the_flag_for_pinned_and_copied_skills(client, issuer, world, cfg, engine):
    _, aid = await ask_workflow(client, issuer, world, cfg)
    pinned = await active_skill(client, issuer, world, body="PINNED-v1")
    assert (await attach(client, issuer, world, aid, pinned["id"], pinnedVersion=1)).status_code == 204
    await update_body(client, issuer, world, pinned["id"], "PINNED-v2")
    source = await active_skill(client, issuer, world, body="COPIED")
    r = await client.post(f"{url(world, aid)}/copies", json={"skillId": source["id"]}, headers=H(issuer, world, "quinn"))
    copy_id = r.json()["skillId"]

    async def patch(skill_id, preload, who="quinn", agent=aid):
        return await client.patch(f"{url(world, agent)}/{skill_id}", json={"preload": preload}, headers=H(issuer, world, who))

    assert (await patch(pinned["id"], True)).status_code == 204
    assert (await patch(copy_id, True)).status_code == 204
    async with engine.connect() as c:
        spec = await load_agent_spec(c, uuid.UUID(P(world)), uuid.UUID(aid))
        audited = (
            await c.execute(
                text("select count(*) from audit_logs where action = 'agent.skill_preload' and target_id = :a"), {"a": aid}
            )
        ).scalar_one()
    assert sorted((s.preload, s.body) for s in spec.skills) == [(True, "COPIED"), (True, "PINNED-v1")] and audited == 2

    assert (await patch(pinned["id"], False, who="dave")).status_code in (401, 403)
    assert (await patch(source["id"], True)).status_code == 404  # not attached: the copy is
    _, other = await ask_workflow(client, issuer, world, cfg)
    assert (await patch(pinned["id"], True, agent=other)).status_code == 404
    assert (await patch(pinned["id"], False)).status_code == 204
    assert sorted((await flags(client, issuer, world, aid)).values()) == [False, True]


# -- snapshot --------------------------------------------------------------------------------------------------------------------
async def test_the_run_snapshot_fixes_which_skills_are_preloaded_and_their_version(client, issuer, world, cfg, rig, engine):
    wid, aid, hot, cold = await two_skills(client, issuer, world, cfg)
    rid = (await start(client, issuer, world, wid)).json()["id"]
    snap = await snapshot_of(engine, rid, aid)
    assert [e["name"] for e in snap["preloadedSkills"]] == [hot["name"]]
    assert "HOT-BODY" not in str(snap)  # ids only, no skill content
    before = await spec_skills(engine, world, aid, snap)
    assert before == {hot["name"]: (True, "HOT-BODY-v1"), cold["name"]: (False, "COLD-BODY-v1")}

    await update_body(client, issuer, world, hot["id"], "HOT-BODY-v2")
    await attach(client, issuer, world, aid, hot["id"], preload=False)
    await attach(client, issuer, world, aid, cold["id"], preload=True)
    assert await spec_skills(engine, world, aid, snap) == before

    # a run submitted before this feature has no key: nothing is preloaded, whatever the attachment says now
    legacy = {k: v for k, v in snap.items() if k != "preloadedSkills"}
    assert {p for p, _ in (await spec_skills(engine, world, aid, legacy)).values()} == {False}

    await deactivate(client, issuer, world, hot["id"])  # a revocation still applies to the running snapshot
    assert list(await spec_skills(engine, world, aid, snap)) == [cold["name"]]


async def test_a_deactivated_skill_is_not_recorded_or_preloaded(client, issuer, world, cfg, rig, engine):
    wid, aid, hot, _ = await two_skills(client, issuer, world, cfg)
    await deactivate(client, issuer, world, hot["id"])
    rig.script(aid, Turn(text="DONE"))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    assert (await snapshot_of(engine, rid, aid))["preloadedSkills"] == []
    await rig.worker().run_once()
    sent = rig.clients[aid].seen_options[0]["instructions"]
    assert PRELOAD_OPEN not in sent and "HOT-BODY" not in sent


# -- HITL pause and checkpoint restoration ---------------------------------------------------------------------------------------
async def test_a_paused_run_resumes_with_the_same_skills_and_reloads_nothing(client, issuer, world, cfg, rig, engine):
    wid, aid, hot, cold = await two_skills(client, issuer, world, cfg)
    slug = cold["name"].lower()
    rig.script(aid, Turn(tool_calls=[("load_skill", {"skill_name": slug})]), ASK, Turn(text="DONE"))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    fake = rig.clients[aid]
    assert (await run_row(engine, rid))[:2] == ("awaiting_approval", None) and fake.calls == 2
    first = fake.seen_options[0]["instructions"]
    assert first.count("HOT-BODY-v1") == 1 and "COLD-BODY" not in first

    # everything about the preloaded skill changes while the run waits for a person
    await update_body(client, issuer, world, hot["id"], "HOT-BODY-v2")
    await attach(client, issuer, world, aid, hot["id"], preload=False)
    req = (await requests_of(client, issuer, world, rid))[0]
    assert (await answer(client, issuer, world, rid, req["id"], selected=["eu"])).status_code == 200
    await rig.worker("w2").run_once()  # a different worker restores the checkpoint

    assert (await run_row(engine, rid))[:2] == ("completed", None) and fake.calls == 3
    assert fake.seen_options[-1]["instructions"] == first
    requested = [
        c.arguments for m in fake.seen_messages[-1] for c in m.contents if c.type == "function_call" and c.name == "load_skill"
    ]
    assert len(requested) == 1  # the one on-demand load from before the pause, replayed from history, never repeated
    assert sum("COLD-BODY-v1" in r for r in tool_results(fake)[-2:]) == 1
    assert not any("HOT-BODY" in r for r in tool_results(fake))
