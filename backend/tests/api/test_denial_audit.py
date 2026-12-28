"""Refused-for-permission attempts are audited (deduplicated, template route, no secrets); non-member 404s are not."""

from sqlalchemy import text

from tests.api.test_runs_api import RUNS, cfg  # noqa: F401
from tests.api.test_tools_api import H, P


async def denied_rows(engine, world):
    async with engine.connect() as c:
        return (
            await c.execute(
                text(
                    "select actor_user_id, project_id, target_id, outcome, details, actor_kind from audit_logs "
                    "where action='authz.denied' and (project_id = :p or project_id is null) and actor_user_id = any(:u)"
                ),
                {"p": P(world), "u": [world.ids["users"][n] for n in ("alice", "bob", "target")]},
            )
        ).all()


async def test_a_member_without_permission_is_audited_once_per_minute(client, issuer, world, cfg, engine):
    body = {"workflowId": "00000000-0000-0000-0000-000000000001", "instruction": "x", "inputs": {}}
    for _ in range(3):
        assert (await client.post(RUNS(world), json=body, headers=H(issuer, world, "alice"))).status_code == 403  # viewer
    rows = await denied_rows(engine, world)
    assert len(rows) == 1  # three identical denials collapse into one row
    actor, project, route, outcome, details, kind = rows[0]
    assert str(actor) == world.ids["users"]["alice"] and str(project) == str(P(world))
    assert route == "/projects/{project_id}/runs"  # the route TEMPLATE, never the concrete URL
    assert outcome == "denied" and kind == "user"
    assert details == {"permission": "run:create", "method": "POST", "action": "run.start"}


async def test_a_different_permission_is_a_different_row_and_non_members_are_not_audited(client, issuer, world, cfg, engine):
    await client.post(
        RUNS(world),
        json={"workflowId": "00000000-0000-0000-0000-000000000001", "instruction": "x"},
        headers=H(issuer, world, "alice"),
    )
    await client.post(f"{RUNS(world)}/00000000-0000-0000-0000-000000000001/cancel", headers=H(issuer, world, "alice"))
    assert (await client.get(RUNS(world), headers=H(issuer, world, "bob"))).status_code == 404  # non-member
    rows = await denied_rows(engine, world)
    perms = sorted(r[4]["permission"] for r in rows)
    assert perms == ["run:cancel", "run:create"] and all(str(r[0]) == world.ids["users"]["alice"] for r in rows)


async def test_a_failing_audit_never_changes_the_403(client, issuer, world, cfg, engine, monkeypatch):
    from nexus.application import audit_service

    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(audit_service, "record", boom)
    r = await client.post(
        RUNS(world),
        json={"workflowId": "00000000-0000-0000-0000-000000000001", "instruction": "x"},
        headers=H(issuer, world, "alice"),
    )
    assert r.status_code == 403 and r.json()["code"] == "permission.required"


async def test_two_users_denied_the_same_permission_get_two_rows(client, issuer, world, cfg, engine):
    body = {"workflowId": "00000000-0000-0000-0000-000000000001", "instruction": "x"}
    for who in ("alice", "target"):  # both are viewers in project A
        assert (await client.post(RUNS(world), json=body, headers=H(issuer, world, who))).status_code == 403
    assert sorted(str(r[0]) for r in await denied_rows(engine, world)) == sorted(
        [world.ids["users"]["alice"], world.ids["users"]["target"]]
    )


async def test_system_permission_denials_are_audited_without_a_project(client, issuer, world, cfg, engine):
    r = await client.post(f"/api/v1/admin/users/{world.ids['users']['dave']}/approve", headers=H(issuer, world, "alice"))
    assert r.status_code == 403
    rows = [x for x in await denied_rows(engine, world) if x[1] is None]
    assert len(rows) == 1 and rows[0][2] == "/admin/users/{user_id}/approve" and rows[0][4]["permission"] == "user:approve"
