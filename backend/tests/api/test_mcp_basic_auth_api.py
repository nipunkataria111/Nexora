"""Authentication type `basic` through the real API, PostgreSQL and a real SDK server on loopback: the user enters a user name
and a token; the server receives `Authorization: Basic base64(user:token)`. Nothing is echoed or stored in clear."""

import base64

from sqlalchemy import text

from tests.api.mcp_support import (  # noqa: F401  (mcp_client is a fixture)
    TOKEN,
    Admin,
    mcp_client,
    remote,
    wire,
)
from tests.api.test_tools_api import P

USER = "jane.doe@example.com"


async def test_the_form_describes_basic(mcp_client, issuer, world):
    admin = Admin(mcp_client, issuer, world)
    body = (await mcp_client.get(f"{admin.base}/auth-types", headers=admin.headers)).json()
    basic = next(t for t in body["authTypes"] if t["type"] == "basic")
    assert [(f["name"], f["input"]) for f in basic["fields"]] == [("username", "text"), ("token", "secret")]


async def test_basic_sends_the_built_header_and_stores_nothing_in_clear(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire()) as server:
        sid = (await admin.create(server.url, "basic"))["id"]

        r = await mcp_client.put(f"{admin.base}/{sid}/my-credential", json={"token": TOKEN}, headers=admin.headers)
        assert r.status_code == 422 and TOKEN not in r.text  # the user name is missing
        r = await mcp_client.put(
            f"{admin.base}/{sid}/my-credential", json={"username": "a:b", "token": TOKEN}, headers=admin.headers
        )
        assert r.status_code == 422 and TOKEN not in r.text
        r = await mcp_client.put(
            f"{admin.base}/{sid}/my-credential", json={"headers": {"Authorization": "x"}}, headers=admin.headers
        )
        assert r.status_code == 422

        await admin.credential(sid, username=USER, token=TOKEN)
        assert (await admin.get(sid))["credential"]["state"] == "active"
        ok = (await admin.post(f"{sid}/test")).json()
        assert ok["ok"] is True, ok
        sent = {h.get("authorization") for h in server.effects.headers}
        assert sent == {"Basic " + base64.b64encode(f"{USER}:{TOKEN}".encode()).decode()}

        seen = [(await mcp_client.get(path, headers=admin.headers)).text for path in (admin.base, f"{admin.base}/{sid}")]
    assert all(TOKEN not in body and USER not in body for body in seen)
    async with engine.connect() as c:
        stored = (await c.execute(text("select kind, ciphertext from mcp_credentials where server_id = :s"), {"s": sid})).one()
        logged = (
            await c.execute(
                text("select coalesce(string_agg(details::text, ' '), '') from audit_logs where project_id = :p"), {"p": P(world)}
            )
        ).scalar_one()
    assert stored.kind == "basic"
    assert TOKEN.encode() not in bytes(stored.ciphertext) and USER.encode() not in bytes(stored.ciphertext)
    assert TOKEN not in logged and USER not in logged


async def test_switching_an_integration_to_basic_asks_everyone_to_reconnect(mcp_client, issuer, world):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire()) as server:
        created = await admin.create(server.url, "headers")
        sid = created["id"]
        await admin.credential(sid, headers={"Authorization": "Basic old"})
        current = await admin.get(sid)
        r = await mcp_client.patch(
            f"{admin.base}/{sid}",
            json={"authType": "basic"},
            headers={**admin.headers, "If-Match": f'"{current["version"]}"'},
        )
        assert r.status_code == 200, r.text
        assert r.json()["authType"] == "basic"
        assert r.json()["credential"] is None or r.json()["credential"]["state"] != "active"
        await admin.credential(sid, username=USER, token=TOKEN)
        assert (await admin.post(f"{sid}/test")).json()["ok"] is True
