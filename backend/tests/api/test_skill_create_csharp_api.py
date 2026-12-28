"""POST /api/v1/skills: contract parity with C# SkillController.Create (C# is the source of truth).

Expected values come from the C# source and from probing real ASP.NET Core model binding with the C# DTO/action signature.
"""

import hashlib
import re
import uuid

import pytest
from sqlalchemy import text

from nexus.infrastructure.storage.skill_documents import LocalSkillDocumentStorage, UnconfiguredSkillDocumentStorage
from tests.api.test_skills_api import LIB, cleanup, cs_fields, multipart  # noqa: F401  (cleanup is autouse)
from tests.api.test_tools_api import H

RESPONSE_KEYS = [
    "id",
    "version",
    "hash",
    "body",
    "reviewed",
    "conflicts",
    "provenance",
    "document",
    "description",
    "category",
    "status",
    "updatedAt",
    "hasCode",
    "name",
]
ID_RE = re.compile(r"^skill-[0-9a-f]{32}$")
DTO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?\+00:00$")  # System.Text.Json DateTimeOffset
MD = b"---\nname: helper\n---\n# Helper\n\nUse the helper.\n"


@pytest.fixture
def store(client, tmp_path):
    s = LocalSkillDocumentStorage(tmp_path)
    client._transport.app.state.skill_documents = s
    return s


def post(client, issuer, world, fields, files=None, who="sysadm", **headers):
    return client.post(LIB, files=multipart(fields, files), headers={**H(issuer, world, who), **headers})


def uid(cs_id: str) -> uuid.UUID:
    return uuid.UUID(hex=cs_id.removeprefix("skill-"))


# -- success / response structure -----------------------------------------------------------------------------------------
async def test_minimal_create_returns_the_csharp_skill_response(client, issuer, world, store):
    f = cs_fields()
    r = await post(client, issuer, world, f)
    assert r.status_code == 201, r.text
    assert r.headers["content-type"] == "application/json; charset=utf-8"
    b = r.json()
    assert list(b) == RESPONSE_KEYS  # same property names and order as the C# record
    assert ID_RE.match(b["id"]) and DTO_RE.match(b["updatedAt"])
    assert b == {
        **b,
        "version": "1.0.0",
        "body": f["Body"],
        "hash": hashlib.sha256(f["Body"].encode()).hexdigest(),
        "reviewed": True,  # no manual review: every new skill is reviewed automatically
        "conflicts": [],
        "provenance": "unspecified",
        "document": [],
        "description": "d",
        "category": "General",
        "status": "Draft",
        "hasCode": False,
        "name": f["Name"],
    }


async def test_all_fields_with_markdown_file_in_one_multipart_request(client, issuer, world, store, engine):
    f = cs_fields(
        reviewed=True,
        conflicts=["skill-a", "other"],
        provenance="imported",
        version="2.3.4",
        category="Ops",
        status="Active",
        hasCode=True,
    )
    r = await post(client, issuer, world, f, [("documents", ("SKILL.md", MD, "text/markdown"))])
    assert r.status_code == 201, r.text
    b = r.json()
    assert (b["reviewed"], b["conflicts"], b["provenance"], b["version"], b["category"], b["status"], b["hasCode"]) == (
        True,
        ["skill-a", "other"],
        "imported",
        "2.3.4",
        "Ops",
        "Active",
        True,
    )
    [blob] = b["document"]
    assert re.fullmatch(rf"skills/global/{b['id']}/[0-9a-f]{{32}}-SKILL\.md", blob)
    assert store.path_of(blob).read_bytes() == MD  # the real file is stored, byte for byte
    assert b["body"] == f["Body"]  # Body was sent: it wins, the .md is stored as a document only

    sid = uid(b["id"])
    async with engine.connect() as c:
        s = (await c.execute(text("select * from skills where id = :i"), {"i": sid})).mappings().one()
        v = (await c.execute(text("select * from skill_versions where skill_id = :i"), {"i": sid})).mappings().one()
        fl = (await c.execute(text("select * from skill_files where skill_id = :i"), {"i": sid})).mappings().one()
    assert (s["status"], s["has_code"], s["category"], s["legacy_id"], s["current_version_id"]) == (
        "active",
        True,
        "Ops",
        b["id"],
        v["id"],
    )
    assert v["reviewed"] and v["reviewed_by"] == uuid.UUID(world.ids["users"]["sysadm"]) and v["provenance"] == "imported"
    assert v["body_sha256"] == b["hash"]
    assert v["frontmatter"]["metadata"]["csharp"] == {
        "version": "2.3.4",
        "conflicts": ["skill-a", "other"],
        "document": [blob],
        "files": ["SKILL.md"],
    }
    assert (fl["storage_uri"], fl["content_type"], fl["size_bytes"], fl["sha256"]) == (
        blob,
        "text/markdown",
        len(MD),
        hashlib.sha256(MD).hexdigest(),
    )


async def test_created_id_works_on_the_python_endpoints(client, issuer, world, store):
    b = (await post(client, issuer, world, cs_fields(status="Active"))).json()
    got = await client.get(f"{LIB}/{b['id']}", headers=H(issuer, world, "sysadm"))
    assert got.status_code == 200 and got.json() == b  # GET returns the same SkillResponse as POST
    assert (await client.get(f"{LIB}/{uid(b['id'])}", headers=H(issuer, world, "sysadm"))).json() == b


async def test_reviewed_false_is_ignored_and_the_skill_is_reviewed_and_current(client, issuer, world, store, engine):
    b = (await post(client, issuer, world, cs_fields(reviewed=False))).json()
    assert b["reviewed"] is True
    async with engine.connect() as c:
        s = (await c.execute(text("select current_version_id from skills where id = :i"), {"i": uid(b["id"])})).scalar_one()
        v = (await c.execute(text("select * from skill_versions where skill_id = :i"), {"i": uid(b["id"])})).mappings().one()
    assert s == v["id"] and v["reviewed"] and v["reviewed_by"] == uuid.UUID(world.ids["users"]["sysadm"]) and v["reviewed_at"]


async def test_several_documents_and_client_paths(client, issuer, world, store):
    files = [
        ("documents", ("dir/a.md", b"# a", "text/markdown")),
        ("Documents", ("a.md", b"# again", "text/markdown")),  # key is case-insensitive; same name twice is allowed
        ("documents", ("tool.PY", b"print(1)", "text/x-python")),
        ("files", ("ignored.md", b"x", "text/markdown")),  # only `documents` binds
    ]
    r = await post(client, issuer, world, cs_fields(), files)
    assert r.status_code == 201, r.text
    docs = r.json()["document"]
    assert [d.rsplit("-", 1)[-1] for d in docs] == ["a.md", "a.md", "tool.PY"]
    assert len(set(docs)) == 3 and all("dir/" not in d for d in docs)


async def test_body_is_normalised_and_hashed_like_csharp(client, issuer, world, store):
    r = await post(client, issuer, world, {**cs_fields(), "Body": "  \r\n# T\r\nline\r\n  "})
    assert r.json()["body"] == "# T\nline"
    assert r.json()["hash"] == hashlib.sha256(b"# T\nline").hexdigest()


# -- optional / nullable / binding rules ----------------------------------------------------------------------------------
async def test_empty_or_whitespace_optional_values_take_their_defaults(client, issuer, world, store):
    f = {**cs_fields(), "Version": "", "Status": "  ", "Description": "", "Category": " ", "Provenance": ""}
    b = (await post(client, issuer, world, f)).json()
    assert (b["version"], b["status"], b["description"], b["category"], b["provenance"]) == (
        "1.0.0",
        "Draft",
        "",
        "General",
        "unspecified",
    )


async def test_case_insensitive_keys_first_value_wins_and_conflict_forms(client, issuer, world, store):
    f = cs_fields()
    parts = [("body", (None, f["Body"])), ("NAME", (None, f["Name"])), ("Name", (None, "ignored-second"))]
    parts += [("Reviewed", (None, "TRUE")), ("hascode", (None, " false ")), ("Conflicts", (None, "x")), ("Conflicts", (None, ""))]
    b = (await client.post(LIB, files=parts, headers=H(issuer, world, "sysadm"))).json()
    assert (b["name"], b["reviewed"], b["hasCode"], b["conflicts"]) == (f["Name"], True, False, ["x", None])
    idx = multipart({**cs_fields(), "Conflicts[0]": "p", "Conflicts[1]": "q", "Conflicts[3]": "gap"})
    assert (await client.post(LIB, files=idx, headers=H(issuer, world, "sysadm"))).json()["conflicts"] == ["p", "q"]


# -- errors (C# shapes) ---------------------------------------------------------------------------------------------------
def _assert_validation(r, errors):
    assert r.status_code == 400 and r.headers["content-type"] == "application/problem+json; charset=utf-8"
    b = r.json()
    assert (b["type"], b["title"], b["status"], b["errors"]) == (
        "https://tools.ietf.org/html/rfc9110#section-15.5.1",
        "One or more validation errors occurred.",
        400,
        errors,
    )
    assert re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-00", b["traceId"]) and set(b) == {
        "type",
        "title",
        "status",
        "errors",
        "traceId",
    }


async def test_missing_required_fields(client, issuer, world, store):
    r = await post(client, issuer, world, {"Reviewed": True})
    _assert_validation(r, {"Name": ["The Name field is required."]})  # Body is optional (Python deviation from C#)
    r = await post(client, issuer, world, {**cs_fields(), "Name": "   "})
    _assert_validation(r, {"Name": ["The Name field is required."]})
    name = cs_fields()["Name"]
    r = await client.post(
        LIB, files=[("Body", ("b.md", b"x", "text/markdown")), ("Name", (None, name))], headers=H(issuer, world, "sysadm")
    )
    assert r.status_code == 201 and r.json()["body"] is None  # a file never binds to Body, and only `documents` is read


@pytest.mark.parametrize(
    ("field", "raw", "msg"),
    [
        ("Reviewed", "abc", "The value 'abc' is not valid."),
        ("Reviewed", "", "The value '' is invalid."),
        ("HasCode", "1", "The value '1' is not valid."),
    ],
)
async def test_invalid_boolean_values(client, issuer, world, store, field, raw, msg):
    r = await client.post(LIB, files=multipart(cs_fields()) + [(field, (None, raw))], headers=H(issuer, world, "sysadm"))
    _assert_validation(r, {field: [msg]})


async def test_invalid_status_is_a_plain_string_with_csharp_negotiation(client, issuer, world, store):
    f = {**cs_fields(), "Status": "active"}  # case-sensitive in C#
    r = await post(client, issuer, world, f)
    assert (r.status_code, r.headers["content-type"], r.text) == (
        400,
        "text/plain; charset=utf-8",
        "Status must be Active, Draft, or Inactive.",
    )
    r = await post(client, issuer, world, f, accept="application/json")
    assert (
        r.headers["content-type"] == "application/json; charset=utf-8"
        and r.json() == "Status must be Active, Draft, or Inactive."
    )
    r = await post(client, issuer, world, f, accept="application/json, text/plain, */*")  # */* -> Accept ignored (MVC default)
    assert r.headers["content-type"].startswith("text/plain")


@pytest.mark.parametrize(
    "doc",
    [("empty.md", b"", "text/markdown"), ("evil.exe", b"MZ", "application/octet-stream"), ("noext", b"x", "text/plain")],
)
async def test_empty_or_disallowed_documents_create_nothing(client, issuer, world, store, engine, tmp_path, doc):
    f = cs_fields()
    files = [("documents", ("ok.md", MD, "text/markdown")), ("documents", doc)]
    r = await post(client, issuer, world, f, files)
    assert (r.status_code, r.text) == (400, "Documents must be non-empty .md, .py, .json, .txt, or .zip files.")
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from skills where name = :n"), {"n": f["Name"]})).scalar_one() == 0
    assert not any(tmp_path.rglob("*.md"))  # validation happens before any upload


async def test_non_multipart_body_is_415(client, issuer, world, store):
    for kw in ({"json": {"body": "b", "name": "n"}}, {"data": {"Body": "b", "Name": "n"}}):
        r = await client.post(LIB, headers=H(issuer, world, "sysadm"), **kw)
        assert r.status_code == 415 and r.headers["content-type"] == "application/problem+json"
        assert {k: v for k, v in r.json().items() if k != "traceId"} == {
            "type": "https://tools.ietf.org/html/rfc9110#section-15.5.16",
            "title": "Unsupported Media Type",
            "status": 415,
        }


async def test_unconfigured_storage_is_a_platform_problem_only_when_documents_are_sent(client, issuer, world):
    client._transport.app.state.skill_documents = UnconfiguredSkillDocumentStorage()
    assert (await post(client, issuer, world, cs_fields())).status_code == 201
    r = await post(client, issuer, world, cs_fields(), [("documents", ("a.md", MD, "text/markdown"))])
    assert r.status_code == 400 and r.headers["content-type"].startswith("application/problem+json")
    b = r.json()
    assert (b["title"], b["code"], b["status"]) == ("Platform request rejected", "config.invalid", 400) and b["detail"]


async def test_permissions_are_unchanged(client, issuer, world, store):
    for who in ("alice", "quinn", "useradm"):
        assert (await post(client, issuer, world, cs_fields(), who=who)).status_code == 403, who
    assert (await client.post(LIB, files=multipart(cs_fields()))).status_code == 401


# -- swagger --------------------------------------------------------------------------------------------------------------
async def test_openapi_exposes_the_csharp_multipart_contract(client):
    spec = (await client.get("/api/v1/openapi.json")).json()
    op = spec["paths"]["/api/v1/skills"]["post"]
    schema = op["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert list(op["requestBody"]["content"]) == ["multipart/form-data"]
    assert set(schema["properties"]) == {
        "Body",
        "Reviewed",
        "Name",
        "Conflicts",
        "Provenance",
        "Version",
        "Description",
        "Category",
        "Status",
        "HasCode",
        "documents",
    }
    assert schema["required"] == ["Name"]  # Body is optional
    assert schema["properties"]["documents"] == {**schema["properties"]["documents"], "type": "array"}
    assert schema["properties"]["documents"]["items"] == {"type": "string", "format": "binary"}  # Swagger UI file picker
    assert schema["properties"]["Reviewed"]["type"] == "boolean" and schema["properties"]["Conflicts"]["type"] == "array"
    assert schema["properties"]["Reviewed"]["deprecated"] is True  # accepted for compatibility, ignored
    ok = op["responses"]["201"]["content"]["application/json"]["schema"]
    resp = spec["components"]["schemas"][ok["$ref"].rsplit("/", 1)[-1]]
    assert list(resp["properties"]) == RESPONSE_KEYS
    assert {"400", "415"} <= set(op["responses"])
