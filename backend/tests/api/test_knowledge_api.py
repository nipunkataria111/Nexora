"""Approval-based saving of a run's final document into Knowledge: the document is read from the run on the server, once per
run, inside the caller's project. Needs the scratch database at migration 0013 (see the project memory: never the hosted one)."""

import asyncio
import json
import uuid

import pytest
from sqlalchemy import text

from tests.api.test_runs_api import RUNS, active_workflow, cfg, submit  # noqa: F401 - `cfg` is an autouse fixture
from tests.api.test_tools_api import H, P

KN = "/api/v1/knowledge"
_DEFAULT = object()
DOC = "# Refund policy\n\n- Refunds within **30 days**.\n- Keep the receipt.\n"


async def complete(engine, rid, output, *, status="completed", event=True):
    async with engine.begin() as c:
        await c.execute(text("update runs set status=:s where id=:i"), {"i": rid, "s": status})
        if event:
            await c.execute(
                text(
                    "insert into run_events (run_id, seq, project_id, type, data) select id, 2, project_id, 'run.completed', "
                    "cast(:d as jsonb) from runs where id=:i"
                ),
                {"i": rid, "d": json.dumps({"output": output})},
            )


async def new_run(client, issuer, world, cfg, engine, output=_DEFAULT, *, wid=None, status="completed", project="A"):
    if wid is None:
        wid, _ = await active_workflow(client, issuer, world, cfg, project=project)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    if status:
        await complete(engine, rid, {"out": DOC} if output is _DEFAULT else output, status=status, event=status == "completed")
    return wid, rid


def approve(client, issuer, world, rid, who="quinn", project="A", **extra):
    return client.post(
        f"{KN}/approve", json={"projectId": P(world, project), "workflowRunId": rid, **extra}, headers=H(issuer, world, who)
    )


async def count(engine, rid):
    async with engine.connect() as c:
        return (await c.execute(text("select count(*) from knowledge_documents where run_id=:i"), {"i": rid})).scalar_one()


async def test_approve_saves_the_runs_final_document_and_it_survives_a_new_session(client, issuer, world, cfg, engine):
    wid, rid = await new_run(client, issuer, world, cfg, engine)
    r = await approve(client, issuer, world, rid)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["title"] == "Refund policy" and d["content"] == DOC.strip() and d["documentType"] == "markdown"
    assert d["workflowRunId"] == rid and d["workflowId"] == wid and d["projectId"] == P(world)
    assert d["approvalStatus"] == "approved" and d["alreadySaved"] is False and d["projectName"].startswith("proj-A")
    # a later request (a refresh, another login) reads it from the database
    got = await client.get(f"{KN}/{d['id']}", headers=H(issuer, world, "alice"))
    assert got.status_code == 200 and got.json()["content"] == DOC.strip()
    listed = (await client.get(f"{KN}?projectId={P(world)}", headers=H(issuer, world, "alice"))).json()["items"]
    assert [i["id"] for i in listed if i["workflowRunId"] == rid] == [d["id"]]
    assert "content" not in listed[0] and "Refund policy" in listed[0]["preview"]
    by_run = (await client.get(f"{KN}/workflow-runs/{rid}", headers=H(issuer, world, "alice"))).json()["items"]
    assert [i["id"] for i in by_run] == [d["id"]]


async def test_title_may_be_renamed_but_content_is_never_taken_from_the_client(client, issuer, world, cfg, engine):
    _, rid = await new_run(client, issuer, world, cfg, engine)
    r = await approve(client, issuer, world, rid, title="  My   policy ")
    assert r.status_code == 201 and r.json()["title"] == "My policy"
    _, other = await new_run(client, issuer, world, cfg, engine)
    forged = await approve(client, issuer, world, other, content="FORGED")
    assert forged.status_code == 422 and await count(engine, other) == 0
    assert (await approve(client, issuer, world, other, title="   ")).status_code == 422


async def test_two_runs_of_one_workflow_keep_their_own_documents(client, issuer, world, cfg, engine):
    wid, first = await new_run(client, issuer, world, cfg, engine, {"out": "# First\n\nONE"})
    _, second = await new_run(client, issuer, world, cfg, engine, {"out": "# Second\n\nTWO"}, wid=wid)
    a, b = await approve(client, issuer, world, first), await approve(client, issuer, world, second)
    assert a.status_code == b.status_code == 201 and a.json()["id"] != b.json()["id"]
    assert a.json()["content"].endswith("ONE") and b.json()["content"].endswith("TWO")
    assert (await client.get(f"{KN}/workflow-runs/{first}", headers=H(issuer, world, "alice"))).json()["items"][0][
        "title"
    ] == "First"
    assert (await client.get(f"{KN}/workflow-runs/{second}", headers=H(issuer, world, "alice"))).json()["items"][0][
        "title"
    ] == "Second"


async def test_the_runs_own_output_is_left_unchanged(client, issuer, world, cfg, engine):
    _, rid = await new_run(client, issuer, world, cfg, engine)
    assert (await approve(client, issuer, world, rid)).status_code == 201
    out = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "quinn"))).json()["output"]
    assert out == {"out": DOC}


async def test_approving_twice_returns_the_same_document_and_never_a_second(client, issuer, world, cfg, engine):
    _, rid = await new_run(client, issuer, world, cfg, engine)
    first = await approve(client, issuer, world, rid)
    again = await approve(client, issuer, world, rid, title="Another title")
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["id"] == first.json()["id"] and again.json()["alreadySaved"] is True
    assert again.json()["title"] == first.json()["title"] and await count(engine, rid) == 1


async def test_concurrent_approvals_of_one_run_make_exactly_one_document(client, issuer, world, cfg, engine):
    _, rid = await new_run(client, issuer, world, cfg, engine)
    rs = await asyncio.gather(*(approve(client, issuer, world, rid) for _ in range(5)))
    assert sorted(r.status_code for r in rs) == [200, 200, 200, 200, 201] and len({r.json()["id"] for r in rs}) == 1
    assert await count(engine, rid) == 1


@pytest.mark.parametrize("status", ["queued", "running", "failed", "cancelled", "interrupted", "awaiting_approval"])
async def test_a_run_that_did_not_complete_cannot_be_approved(client, issuer, world, cfg, engine, status):
    _, rid = await new_run(client, issuer, world, cfg, engine, status=status)
    r = await approve(client, issuer, world, rid)
    assert r.status_code == 409 and "run.not_completed" in r.text and await count(engine, rid) == 0


@pytest.mark.parametrize("output", [None, {}, {"out": ""}, {"out": "   "}, "", {"truncated": True, "preview": "partial…"}])
async def test_a_completed_run_without_a_savable_document_is_refused(client, issuer, world, cfg, engine, output):
    _, rid = await new_run(client, issuer, world, cfg, engine, output)
    assert (await approve(client, issuer, world, rid)).status_code == 422 and await count(engine, rid) == 0


async def test_a_truncated_journal_output_falls_back_to_the_complete_original_reply(client, issuer, world, cfg, engine):
    wid, rid = await new_run(client, issuer, world, cfg, engine, {"truncated": True, "preview": "# Big\n\npart"})
    async with engine.begin() as c:
        await c.execute(
            text(
                "insert into agent_output_versions (project_id, run_id, workflow_id, output_id, version, step_key, agent_id, "
                "run_attempt, content, content_hash) select project_id, id, workflow_id, gen_random_uuid(), 1, 'go', "
                "gen_random_uuid(), 1, '# Big\n\nthe complete original', repeat('b',64) from runs where id=:i"
            ),
            {"i": rid},
        )
    r = await approve(client, issuer, world, rid)
    assert r.status_code == 201 and r.json()["content"] == "# Big\n\nthe complete original"


async def test_non_markdown_and_structured_outputs(client, issuer, world, cfg, engine):
    _, plain = await new_run(client, issuer, world, cfg, engine, {"out": "Just a sentence.\nSecond line."})
    p = (await approve(client, issuer, world, plain)).json()
    assert p["documentType"] == "text" and p["title"] == "Just a sentence."
    _, obj = await new_run(client, issuer, world, cfg, engine, {"out": {"a": 1}})
    o = (await approve(client, issuer, world, obj)).json()
    assert o["documentType"] == "json" and json.loads(o["content"]) == {"a": 1}
    _, many = await new_run(client, issuer, world, cfg, engine, {"summary": "S", "details": "D"})
    m = (await approve(client, issuer, world, many)).json()
    assert m["documentType"] == "markdown" and "## details\n\nD" in m["content"] and "## summary\n\nS" in m["content"]


async def test_project_isolation_and_permissions(client, issuer, world, cfg, engine):
    _, rid = await new_run(client, issuer, world, cfg, engine)
    # bob belongs to project B only: project A does not exist for him
    assert (await approve(client, issuer, world, rid, who="bob")).status_code == 404
    # a viewer may read but not save
    assert (await approve(client, issuer, world, rid, who="alice")).status_code == 403
    # a run of project A can never be approved under project B (a system administrator belongs to every project)
    assert (await approve(client, issuer, world, rid, who="sysadm", project="B")).status_code == 404
    assert (await approve(client, issuer, world, str(uuid.uuid4()))).status_code == 404
    assert (await client.post(f"{KN}/approve", json={}, headers=H(issuer, world, "quinn"))).status_code == 422
    assert await count(engine, rid) == 0
    doc = (await approve(client, issuer, world, rid)).json()
    for path in (f"{KN}/{doc['id']}", f"{KN}/workflow-runs/{rid}"):
        assert (await client.get(path, headers=H(issuer, world, "bob"))).status_code == 404
        assert (await client.get(path, headers=H(issuer, world, "frank"))).status_code == 403  # member without artifact:read
    assert (await client.get(f"{KN}?projectId={P(world)}", headers=H(issuer, world, "bob"))).status_code == 404
    theirs = (await client.get(f"{KN}?projectId={P(world, 'B')}", headers=H(issuer, world, "bob"))).json()["items"]
    assert [i for i in theirs if i["id"] == doc["id"]] == []
    assert (await client.get(f"{KN}?projectId={P(world)}")).status_code == 401
    assert (await client.get(f"{KN}/{uuid.uuid4()}", headers=H(issuer, world, "quinn"))).status_code == 404


async def test_listing_filters_search_and_pagination(client, issuer, world, cfg, engine):
    w1, r1 = await new_run(client, issuer, world, cfg, engine, {"out": "# Alpha plan\n\nx"})
    w2, r2 = await new_run(client, issuer, world, cfg, engine, {"out": "# Beta report\n\ny"})
    _, r3 = await new_run(client, issuer, world, cfg, engine, {"out": "# Gamma_100% done\n\nz"}, wid=w2)
    ids = {}
    for rid in (r1, r2, r3):
        ids[rid] = (await approve(client, issuer, world, rid)).json()["id"]
    h = H(issuer, world, "alice")
    base = f"{KN}?projectId={P(world)}"
    titles = lambda r: [i["title"] for i in r.json()["items"]]  # noqa: E731
    assert titles(await client.get(base, headers=h)) == ["Gamma_100% done", "Beta report", "Alpha plan"]  # newest first
    assert titles(await client.get(f"{base}&q=beta", headers=h)) == ["Beta report"]
    assert titles(await client.get(f"{base}&q=100%25", headers=h)) == ["Gamma_100% done"]  # % and _ are not wildcards
    assert titles(await client.get(f"{base}&q=Alph_", headers=h)) == []  # "_" is not a one-character wildcard
    assert titles(await client.get(f"{base}&q=%25", headers=h)) == ["Gamma_100% done"]
    assert titles(await client.get(f"{base}&workflowId={w2}", headers=h)) == ["Gamma_100% done", "Beta report"]
    first = (await client.get(f"{base}&limit=2", headers=h)).json()
    rest = (await client.get(f"{base}&limit=2&cursor={first['page']['nextCursor']}", headers=h)).json()
    assert [i["title"] for i in first["items"] + rest["items"]] == ["Gamma_100% done", "Beta report", "Alpha plan"]
    assert rest["page"]["nextCursor"] is None
    item = first["items"][0]
    assert item["workflowName"] and item["projectName"] and item["workflowRunId"] == r3 and item["approvedAt"]
    assert (await client.get(f"{base}&limit=0", headers=h)).status_code == 422
    assert (await client.get(f"{base}&cursor=bad", headers=h)).status_code == 422


async def test_the_list_holds_one_projects_documents_and_requires_the_project(client, issuer, world, cfg, engine):
    _, in_a = await new_run(client, issuer, world, cfg, engine, {"out": "# Only A\n\nx"})
    a = (await approve(client, issuer, world, in_a)).json()
    h = H(issuer, world, "sysadm")  # may read both projects, and still gets only the one asked for
    ids_a = [i["id"] for i in (await client.get(f"{KN}?projectId={P(world)}", headers=h)).json()["items"]]
    ids_b = [i["id"] for i in (await client.get(f"{KN}?projectId={P(world, 'B')}", headers=h)).json()["items"]]
    assert a["id"] in ids_a and a["id"] not in ids_b
    assert (await client.get(KN, headers=h)).status_code == 422


async def test_delete_is_limited_to_the_approver_or_a_project_manager(client, issuer, world, cfg, engine):
    _, rid = await new_run(client, issuer, world, cfg, engine)
    doc = (await approve(client, issuer, world, rid, who="builder")).json()
    url = f"{KN}/{doc['id']}"
    assert (await client.delete(url, headers=H(issuer, world, "alice"))).status_code == 403  # viewer
    assert (await client.delete(url, headers=H(issuer, world, "bob"))).status_code == 404
    _, rid2 = await new_run(client, issuer, world, cfg, engine)
    mine = (await approve(client, issuer, world, rid2, who="quinn")).json()
    assert (await client.delete(f"{KN}/{mine['id']}", headers=H(issuer, world, "builder"))).status_code == 403  # not theirs
    assert (await client.delete(url, headers=H(issuer, world, "builder"))).status_code == 204  # the approver
    assert (await client.delete(f"{KN}/{mine['id']}", headers=H(issuer, world, "quinn"))).status_code == 204
    assert (await client.get(url, headers=H(issuer, world, "quinn"))).status_code == 404
    assert (await client.delete(url, headers=H(issuer, world, "quinn"))).status_code == 404
    again = await approve(client, issuer, world, rid)  # a deleted document can be approved again
    assert again.status_code == 201 and again.json()["id"] != doc["id"]


async def test_a_failure_while_saving_leaves_nothing_behind_and_a_retry_succeeds(client, issuer, world, cfg, engine, monkeypatch):
    _, rid = await new_run(client, issuer, world, cfg, engine)
    from nexus.application import knowledge_service

    real = knowledge_service.audit_service.record
    calls = {"n": 0}

    async def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database went away")
        return await real(*a, **kw)

    monkeypatch.setattr(knowledge_service.audit_service, "record", flaky)
    try:
        failed = await approve(client, issuer, world, rid)
        assert failed.status_code >= 500
    except RuntimeError:
        pass
    assert await count(engine, rid) == 0  # the insert was rolled back with the failed audit write
    retry = await approve(client, issuer, world, rid)
    assert retry.status_code == 201 and await count(engine, rid) == 1


async def test_an_archived_project_is_read_only(client, issuer, world, cfg, engine):
    _, rid = await new_run(client, issuer, world, cfg, engine)
    doc = (await approve(client, issuer, world, rid)).json()
    _, rid2 = await new_run(client, issuer, world, cfg, engine)
    async with engine.begin() as c:
        await c.execute(text("update projects set status='archived' where id=:p"), {"p": P(world)})
    try:
        assert (await approve(client, issuer, world, rid2)).status_code == 409
        assert (await client.delete(f"{KN}/{doc['id']}", headers=H(issuer, world, "quinn"))).status_code == 409
        assert (await client.get(f"{KN}/{doc['id']}", headers=H(issuer, world, "alice"))).status_code == 200
    finally:
        async with engine.begin() as c:
            await c.execute(text("update projects set status='active' where id=:p"), {"p": P(world)})


def check(client, issuer, world, title="", who="quinn", project="A"):
    return client.get(f"{KN}/title-check", params={"projectId": P(world, project), "title": title}, headers=H(issuer, world, who))


async def test_a_title_is_unique_within_its_project(client, issuer, world, cfg, engine):
    wid, first = await new_run(client, issuer, world, cfg, engine)
    _, second = await new_run(client, issuer, world, cfg, engine, wid=wid)
    name = f"Plan {uuid.uuid4().hex[:8]}"
    assert (await check(client, issuer, world, name)).json()["available"] is True
    assert (await approve(client, issuer, world, first, title=name)).status_code == 201
    assert (await check(client, issuer, world, f"  {name.upper()} ")).json()["available"] is False
    r = await approve(client, issuer, world, second, title=name.upper())
    assert r.status_code == 409 and r.json()["code"] == "knowledge.duplicate_title"
    assert await count(engine, second) == 0
    # saving the already saved run again is still a replay, not a clash with itself
    assert (await approve(client, issuer, world, first, title=name)).status_code == 200


async def test_a_title_taken_from_the_document_is_numbered_when_taken(client, issuer, world, cfg, engine):
    heading = f"Report {uuid.uuid4().hex[:8]}"
    wid, first = await new_run(client, issuer, world, cfg, engine, {"out": f"# {heading}\n\nONE"})
    _, second = await new_run(client, issuer, world, cfg, engine, {"out": f"# {heading}\n\nTWO"}, wid=wid)
    assert (await approve(client, issuer, world, first)).json()["title"] == heading
    assert (await approve(client, issuer, world, second)).json()["title"] == f"{heading} (2)"


async def test_concurrent_saves_under_one_title_keep_only_one(client, issuer, world, cfg, engine):
    wid, first = await new_run(client, issuer, world, cfg, engine)
    _, second = await new_run(client, issuer, world, cfg, engine, wid=wid)
    name = f"Race {uuid.uuid4().hex[:8]}"
    results = await asyncio.gather(
        approve(client, issuer, world, first, title=name), approve(client, issuer, world, second, title=name)
    )
    assert sorted(r.status_code for r in results) == [201, 409]
    assert await count(engine, first) + await count(engine, second) == 1


async def test_the_default_name_follows_the_highest_one_saved(client, issuer, world, cfg, engine):
    before = (await check(client, issuer, world)).json()["suggestion"]
    number = int(before.removeprefix("untitled-")) + 5
    _, rid = await new_run(client, issuer, world, cfg, engine)
    assert (await approve(client, issuer, world, rid, title=f"untitled-{number}")).status_code == 201
    assert (await check(client, issuer, world)).json()["suggestion"] == f"untitled-{number + 1}"


def rename(client, issuer, world, doc_id, title, who="quinn"):
    return client.patch(f"{KN}/{doc_id}", json={"title": title}, headers=H(issuer, world, who))


async def test_a_document_can_be_renamed_to_a_free_title_only(client, issuer, world, cfg, engine):
    wid, first = await new_run(client, issuer, world, cfg, engine)
    _, second = await new_run(client, issuer, world, cfg, engine, wid=wid)
    tag = uuid.uuid4().hex[:8]
    a = (await approve(client, issuer, world, first, title=f"One {tag}")).json()
    b = (await approve(client, issuer, world, second, title=f"Two {tag}")).json()

    r = await rename(client, issuer, world, a["id"], f"  Renamed   {tag} ")
    assert r.status_code == 200 and r.json()["title"] == f"Renamed {tag}" and r.json()["content"] == a["content"]
    got = await client.get(f"{KN}/{a['id']}", headers=H(issuer, world, "alice"))
    assert got.json()["title"] == f"Renamed {tag}"
    # a change of letter case is the document's own title, not a clash
    assert (await rename(client, issuer, world, a["id"], f"RENAMED {tag}")).status_code == 200
    clash = await rename(client, issuer, world, b["id"], f"renamed {tag}")
    assert clash.status_code == 409 and clash.json()["code"] == "knowledge.duplicate_title"
    assert (await rename(client, issuer, world, b["id"], "   ")).status_code == 422


async def test_concurrent_renames_to_one_title_keep_only_one(client, issuer, world, cfg, engine):
    wid, first = await new_run(client, issuer, world, cfg, engine)
    _, second = await new_run(client, issuer, world, cfg, engine, wid=wid)
    tag = uuid.uuid4().hex[:8]
    a = (await approve(client, issuer, world, first, title=f"A {tag}")).json()
    b = (await approve(client, issuer, world, second, title=f"B {tag}")).json()
    results = await asyncio.gather(
        rename(client, issuer, world, a["id"], f"Same {tag}"), rename(client, issuer, world, b["id"], f"Same {tag}")
    )
    assert sorted(r.status_code for r in results) == [200, 409]
