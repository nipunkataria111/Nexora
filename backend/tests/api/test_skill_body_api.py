"""Optional skill.md body on POST /api/v1/skills and the C# SkillResponse shape on GET /api/v1/skills[/{id}]."""

import hashlib
import re

from sqlalchemy import text

from nexus.application import skill_service
from tests.api.test_skill_create_csharp_api import RESPONSE_KEYS, post, store, uid  # noqa: F401  (store is a fixture)
from tests.api.test_skills_api import LIB, cleanup, cs_fields  # noqa: F401  (cleanup is autouse)
from tests.api.test_tools_api import H

SKILL_MD = (
    "---\nname: report-writer\ndescription: Writes reports\n---\n"
    "# Report writer\n\n## Steps\n\n| Step | Action |\n|------|--------|\n| 1 | Gather |\n| 2 | Write |\n\n"
    "```python\ndef run():\n    return 'ok'\n```\n\n- keep  two spaces\n"
)


def no_body(**kw) -> dict:
    f = cs_fields(**kw)
    f.pop("Body")
    return f


async def get(client, issuer, world, skill_id):
    return await client.get(f"{LIB}/{skill_id}", headers=H(issuer, world, "sysadm"))


# -- POST: body sources -------------------------------------------------------------------------------------------------
async def test_markdown_body_text_is_stored_and_returned_intact(client, issuer, world, store):
    r = await post(client, issuer, world, {**cs_fields(), "Body": SKILL_MD})
    assert r.status_code == 201, r.text
    assert r.json()["body"] == SKILL_MD.strip()  # frontmatter, table, code block and inner spacing preserved
    assert (await get(client, issuer, world, r.json()["id"])).json()["body"] == SKILL_MD.strip()


async def test_create_without_body_or_documents(client, issuer, world, store, engine):
    r = await post(client, issuer, world, no_body())
    assert r.status_code == 201, r.text
    b = r.json()
    assert list(b) == RESPONSE_KEYS and b["body"] is None and b["document"] == []
    assert b["hash"] == hashlib.sha256(b"").hexdigest()
    async with engine.connect() as c:
        stored = (await c.execute(text("select body from skill_versions where skill_id = :s"), {"s": uid(b["id"])})).scalar_one()
    assert stored == ""  # no schema change: an absent body is an empty string in the NOT NULL column
    got = await get(client, issuer, world, b["id"])
    assert got.status_code == 200 and got.json() == b


async def test_uploaded_markdown_becomes_the_body_when_body_is_omitted(client, issuer, world, store):
    raw = SKILL_MD.replace("\n", "\r\n").encode("utf-8-sig")  # BOM + CRLF, as Windows editors save it
    r = await post(client, issuer, world, no_body(), [("documents", ("SKILL.md", raw, "text/markdown"))])
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["body"] == SKILL_MD.strip() and b["hash"] == hashlib.sha256(SKILL_MD.strip().encode()).hexdigest()
    assert b["reviewed"] is True  # reviewed automatically, with no Reviewed field sent
    [blob] = b["document"]
    assert re.fullmatch(rf"skills/global/{b['id']}/[0-9a-f]{{32}}-SKILL\.md", blob)
    assert store.path_of(blob).read_bytes() == raw  # the uploaded file itself is still stored, byte for byte
    assert (await get(client, issuer, world, b["id"])).json() == b


async def test_body_wins_over_an_uploaded_markdown_document(client, issuer, world, store):
    f = cs_fields(body="# From Body")
    r = await post(client, issuer, world, f, [("documents", ("SKILL.md", SKILL_MD.encode(), "text/markdown"))])
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["body"] == "# From Body" and len(b["document"]) == 1  # neither input is discarded
    assert store.path_of(b["document"][0]).read_text() == SKILL_MD


async def test_several_markdown_documents_pick_skill_md(client, issuer, world, store):
    files = [
        ("documents", ("notes.md", b"# notes", "text/markdown")),
        ("documents", ("docs/Skill.MD", b"# the skill", "text/markdown")),
        ("documents", ("tool.py", b"print(1)", "text/x-python")),
    ]
    r = await post(client, issuer, world, no_body(), files)
    assert r.status_code == 201, r.text
    assert r.json()["body"] == "# the skill" and len(r.json()["document"]) == 3


async def test_only_non_markdown_documents_leave_the_body_empty(client, issuer, world, store):
    r = await post(client, issuer, world, no_body(), [("documents", ("data.json", b"{}", "application/json"))])
    assert r.status_code == 201 and r.json()["body"] is None and len(r.json()["document"]) == 1


async def test_ambiguous_or_undecodable_markdown_is_rejected_before_anything_is_stored(
    client, issuer, world, store, engine, tmp_path
):
    cases = [
        (
            [("documents", ("a.md", b"# a", "text/markdown")), ("documents", ("b.md", b"# b", "text/markdown"))],
            "Body was not sent and several .md documents were uploaded: send Body, or name one document SKILL.md.",
        ),
        (
            [("documents", ("SKILL.md", b"\xff\xfe\x00bad", "text/markdown"))],
            "The Markdown document used as Body must be UTF-8 text.",
        ),
    ]
    for files, msg in cases:
        f = no_body()
        r = await post(client, issuer, world, f, files)
        assert (r.status_code, r.headers["content-type"], r.text) == (400, "text/plain; charset=utf-8", msg)
        async with engine.connect() as c:
            assert (await c.execute(text("select count(*) from skills where name = :n"), {"n": f["Name"]})).scalar_one() == 0
    assert not any(tmp_path.rglob("*"))  # nothing uploaded
    # with Body sent, the same documents are fine: they are only attachments
    files = [("documents", ("a.md", b"# a", "text/markdown")), ("documents", ("b.md", b"\xff", "text/markdown"))]
    assert (await post(client, issuer, world, cs_fields(), files)).status_code == 201


async def test_invalid_document_types_are_still_rejected_without_body(client, issuer, world, store):
    r = await post(client, issuer, world, no_body(), [("documents", ("evil.exe", b"MZ", "application/octet-stream"))])
    assert (r.status_code, r.text) == (400, "Documents must be non-empty .md, .py, .json, .txt, or .zip files.")
    r = await post(client, issuer, world, no_body(), [("documents", ("SKILL.md", b"", "text/markdown"))])
    assert (r.status_code, r.text) == (400, "Documents must be non-empty .md, .py, .json, .txt, or .zip files.")


# -- GET: structure -----------------------------------------------------------------------------------------------------
async def test_get_one_and_list_share_the_post_response_structure(client, issuer, world, store):
    with_md = (
        await post(client, issuer, world, no_body(), [("documents", ("SKILL.md", SKILL_MD.encode(), "text/markdown"))])
    ).json()
    empty = (await post(client, issuer, world, no_body(category="Ops", status="Active", reviewed=True))).json()
    for b in (with_md, empty):
        got = await get(client, issuer, world, b["id"])
        assert got.status_code == 200 and list(got.json()) == RESPONSE_KEYS and got.json() == b
        assert got.headers["ETag"] == '"1"'
    lst = await client.get(LIB, params={"limit": 200}, headers=H(issuer, world, "sysadm"))
    assert lst.status_code == 200 and set(lst.json()) == {"items", "page"}
    items = {i["id"]: i for i in lst.json()["items"]}
    assert items[with_md["id"]] == with_md and items[empty["id"]] == empty
    assert all(list(i) == RESPONSE_KEYS for i in items.values())
    assert items[with_md["id"]]["body"] == SKILL_MD.strip() and items[empty["id"]]["body"] is None


async def test_list_keeps_filters_and_pagination(client, issuer, world, store):
    a = (await post(client, issuer, world, no_body(category="tst-cat-x", status="Active", reviewed=True))).json()
    b = (await post(client, issuer, world, cs_fields(category="tst-cat-x"))).json()
    h = H(issuer, world, "sysadm")
    got = (await client.get(LIB, params={"category": "tst-cat-x"}, headers=h)).json()["items"]
    assert [i["id"] for i in got] == [a["id"], b["id"]]  # created order
    got = (await client.get(LIB, params={"category": "tst-cat-x", "status": "active"}, headers=h)).json()["items"]
    assert [i["id"] for i in got] == [a["id"]]
    p1 = (await client.get(LIB, params={"category": "tst-cat-x", "limit": 1}, headers=h)).json()
    assert [i["id"] for i in p1["items"]] == [a["id"]] and p1["page"]["nextCursor"]
    p2 = await client.get(LIB, params={"category": "tst-cat-x", "limit": 1, "cursor": p1["page"]["nextCursor"]}, headers=h)
    assert [i["id"] for i in p2.json()["items"]] == [b["id"]] and p2.json()["page"]["nextCursor"] is None


async def test_get_shows_the_latest_version_after_an_update(client, issuer, world, store):
    b = (await post(client, issuer, world, cs_fields(body="# v1"))).json()
    h = {**H(issuer, world, "sysadm"), "If-Match": (await get(client, issuer, world, b["id"])).headers["ETag"]}
    assert (await client.patch(f"{LIB}/{b['id']}", json={"body": "# v2"}, headers=h)).status_code == 200
    got = (await get(client, issuer, world, b["id"])).json()
    assert (got["body"], got["version"], got["reviewed"], got["hash"]) == (
        "# v2",
        "2.0.0",
        True,
        hashlib.sha256(b"# v2").hexdigest(),
    )
    assert got["document"] == [] and got["conflicts"] == []


async def test_get_accepts_both_id_forms_and_keeps_permissions(client, issuer, world, store):
    b = (await post(client, issuer, world, cs_fields())).json()
    assert (await get(client, issuer, world, str(uid(b["id"])))).json() == b
    for who in ("alice", "quinn"):
        assert (await client.get(f"{LIB}/{b['id']}", headers=H(issuer, world, who))).status_code == 403
        assert (await client.get(LIB, headers=H(issuer, world, who))).status_code == 403
    assert (await client.get(f"{LIB}/{b['id']}")).status_code == 401


# -- swagger --------------------------------------------------------------------------------------------------------------
async def test_openapi_body_optional_upload_kept_and_get_schemas(client):
    spec = (await client.get("/api/v1/openapi.json")).json()
    form = spec["paths"]["/api/v1/skills"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert "Body" not in form["required"] and form["properties"]["documents"]["items"] == {"type": "string", "format": "binary"}
    schemas = spec["components"]["schemas"]
    resp = schemas["SkillResponse"]
    assert list(resp["properties"]) == RESPONSE_KEYS and "body" not in resp.get("required", [])
    one = spec["paths"]["/api/v1/skills/{skill_id}"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert one["$ref"].endswith("/SkillResponse")
    lst = spec["paths"]["/api/v1/skills"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    page = schemas[lst["$ref"].rsplit("/", 1)[-1]]
    assert page["properties"]["items"]["items"]["$ref"].endswith("/SkillResponse")


async def test_openapi_skill_id_accepts_the_csharp_form(client):
    """Swagger UI validates format: uuid client-side; the C# id skill-<hex> must not be documented as a uuid."""
    spec = (await client.get("/api/v1/openapi.json")).json()
    params = [
        (path, p["schema"])
        for path, ops in spec["paths"].items()
        for op in ops.values()
        for p in op.get("parameters", [])
        if p["name"] == "skill_id"
    ]
    assert params and all(s["type"] == "string" and "format" not in s for _, s in params)
    pattern = re.compile(params[0][1]["pattern"])
    assert pattern.match("skill-80d89fc147e144df83ef562afc857d90")
    assert pattern.match("80d89fc1-47e1-44df-83ef-562afc857d90") and not pattern.match("skill-xyz")


async def test_update_by_csharp_id_keeps_documents_and_reviewed(client, issuer, world, store, engine):
    b = (await post(client, issuer, world, no_body(), [("documents", ("SKILL.md", SKILL_MD.encode(), "text/markdown"))])).json()
    assert b["reviewed"] is True and b["document"]
    h = {**H(issuer, world, "sysadm"), "If-Match": (await get(client, issuer, world, b["id"])).headers["ETag"]}
    assert (await client.patch(f"{LIB}/{b['id']}", json={"body": "# edited"}, headers=h)).status_code == 200
    got = (await get(client, issuer, world, b["id"])).json()
    assert (got["body"], got["reviewed"], got["version"], got["document"]) == ("# edited", True, "2.0.0", b["document"])
    async with engine.connect() as c:
        assert (await skill_service.get_version(c, uid(b["id"]), 1))["body"] == SKILL_MD.strip()  # history kept
