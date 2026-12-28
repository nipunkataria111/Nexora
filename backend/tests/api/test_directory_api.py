"""Administrator read APIs: users and roles."""

import uuid

from sqlalchemy import text

from tests.api.test_members_api import role_id, uid
from tests.api.test_tools_api import H, P

U, R = "/api/v1/admin/users", "/api/v1/roles"


async def test_user_directory_requires_user_read(client, issuer, world):
    assert (await client.get(U, headers=H(issuer, world, "useradm"))).status_code == 200
    assert (await client.get(U, headers=H(issuer, world, "sysadm"))).status_code == 200
    for who in ("alice", "quinn", "roleman"):  # project admin and role manager do not get the user directory
        assert (await client.get(U, headers=H(issuer, world, who))).status_code == 403, who
    assert (await client.get(U)).status_code == 401
    assert (await client.get(f"{U}/{uid(world, 'alice')}", headers=H(issuer, world, "alice"))).status_code == 403
    assert (await client.get(f"{U}/{uid(world, 'alice')}/memberships", headers=H(issuer, world, "quinn"))).status_code == 403


async def test_user_list_filters_search_paging(client, issuer, world):
    h = H(issuer, world, "useradm")
    mine = {uid(world, n) for n in ("alice", "bob", "dave", "quinn")}
    allu = []
    cursor = None
    while True:
        url = f"{U}?limit=5" + (f"&cursor={cursor}" if cursor else "")
        body = (await client.get(url, headers=h)).json()
        allu += body["items"]
        cursor = body["page"]["nextCursor"]
        if not cursor:
            break
    ids = [u["id"] for u in allu]
    assert len(ids) == len(set(ids)) and mine <= set(ids)  # every user once across pages
    pend = (await client.get(f"{U}?status=pending", headers=h)).json()["items"]
    assert uid(world, "dave") in [u["id"] for u in pend] and all(u["status"] == "pending" for u in pend)
    assert [u["id"] for u in (await client.get(f"{U}?search=quinn", headers=h)).json()["items"]] == [uid(world, "quinn")]
    assert (await client.get(f"{U}?search=%25", headers=h)).json()["items"] == []
    assert (await client.get(f"{U}?status=bogus", headers=h)).status_code == 422
    assert (await client.get(f"{U}?kind=robot", headers=h)).status_code == 422
    sysadm = next(u for u in allu if u["id"] == uid(world, "sysadm"))
    assert [r["name"] for r in sysadm["systemRoles"]] == ["system_admin"]


async def test_user_detail_and_memberships(client, issuer, world):
    h = H(issuer, world, "useradm")
    d = (await client.get(f"{U}/{uid(world, 'quinn')}", headers=h)).json()
    assert (
        d["id"] == uid(world, "quinn") and d["identities"][0]["subject"] == world.subs["quinn"] and d["identities"][0]["issuer"]
    )
    assert "password" not in str(d).lower()
    assert (await client.get(f"{U}/{uuid.uuid4()}", headers=h)).status_code == 404
    assert (await client.get(f"{U}/not-a-uuid", headers=h)).status_code == 422
    m = (await client.get(f"{U}/{uid(world, 'quinn')}/memberships", headers=h)).json()["items"]
    assert [(x["projectId"], x["status"], [r["name"] for r in x["roles"]]) for x in m] == [
        (P(world), "active", ["project_admin"])
    ]
    assert (await client.get(f"{U}/{uid(world, 'carol')}/memberships", headers=h)).json()["items"] == []
    assert (await client.get(f"{U}/{uuid.uuid4()}/memberships", headers=h)).status_code == 404


async def test_deleted_projects_do_not_appear_in_a_users_memberships(client, issuer, world, engine):
    async with engine.begin() as c:
        await c.execute(text("update projects set deleted_at = now() where id = :p"), {"p": P(world, "B")})
    h = H(issuer, world, "useradm")
    assert (await client.get(f"{U}/{uid(world, 'bob')}/memberships", headers=h)).json()["items"] == []


async def test_role_list_and_assignments(client, issuer, world, engine):
    h = H(issuer, world, "roleman")  # custom system role with role:read
    allr, cursor = [], None
    while True:
        body = (await client.get(f"{R}?limit=4" + (f"&cursor={cursor}" if cursor else ""), headers=h)).json()
        allr += body["items"]
        cursor = body["page"]["nextCursor"]
        if not cursor:
            break
    names = [r["name"] for r in allr]
    assert len(names) == len(set(map(str, [r["id"] for r in allr]))) and {
        "project_admin",
        "system_admin",
        "project_viewer",
    } <= set(names)
    sa = next(r for r in allr if r["name"] == "system_admin")
    assert sa["builtIn"] is True and sa["scope"] == "system" and "user:approve" in sa["permissions"]
    assert {r["scope"] for r in (await client.get(f"{R}?scope=project&limit=200", headers=h)).json()["items"]} == {"project"}
    assert (await client.get(f"{R}?scope=nope", headers=h)).status_code == 422
    assert [r["name"] for r in (await client.get(f"{R}?search=project_adm", headers=h)).json()["items"]] == ["project_admin"]
    assert (await client.get(R, headers=H(issuer, world, "alice"))).status_code == 403
    assert (await client.get(R, headers=H(issuer, world, "useradm"))).status_code == 200  # user_admin has role:read

    admin = await role_id(engine, "project_admin")
    a = (await client.get(f"{R}/{admin}/assignments?projectId={P(world)}", headers=h)).json()["items"]
    assert [(x["userId"], x["projectId"]) for x in a] == [(uid(world, "quinn"), P(world))]
    sysr = await role_id(engine, "system_admin", "system")
    s = (await client.get(f"{R}/{sysr}/assignments", headers=h)).json()["items"]
    assert {uid(world, "sysadm"), uid(world, "sysadm2")} <= {x["userId"] for x in s} and all(x["projectId"] is None for x in s)
    assert (await client.get(f"{R}/{uuid.uuid4()}/assignments", headers=h)).status_code == 404
    assert (
        await client.get(f"{R}/{admin}/assignments", headers=H(issuer, world, "quinn"))
    ).status_code == 403  # project admin: no system role:read


async def test_role_assignments_paging_is_stable(client, issuer, world, engine):
    h = H(issuer, world, "roleman")
    viewer = await role_id(engine, "project_viewer")
    seen, cursor = [], None
    for _ in range(10):
        body = (
            await client.get(
                f"{R}/{viewer}/assignments?limit=1&projectId={P(world)}" + (f"&cursor={cursor}" if cursor else ""), headers=h
            )
        ).json()
        seen += [i["userId"] for i in body["items"]]
        cursor = body["page"]["nextCursor"]
        if not cursor:
            break
    expected = {uid(world, n) for n in ("alice", "erin", "target")}  # active AND suspended viewers hold the role row
    assert set(seen) == expected and len(seen) == len(expected)
