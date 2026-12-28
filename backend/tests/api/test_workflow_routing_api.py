"""Auto mode over the real API: which workflows are offered to the router, who may ask, and what comes back."""

import json
import uuid

import httpx
import pytest
from sqlalchemy import text

from nexus.api.main import create_app
from nexus.application.workflow_routing_service import ModelReply, RouterModelError
from tests.api.conftest import make_egress, settings
from tests.api.test_runs_api import WF, _custom_role, active_workflow, cfg  # noqa: F401
from tests.api.test_tools_api import H, P

ROUTE = lambda world, k="A": f"/api/v1/projects/{P(world, k)}/workflow-routing"  # noqa: E731


class ScriptedRouter:
    """Stands in for the model: `answer(sent)` sees exactly what the model would and returns its reply."""

    def __init__(self) -> None:
        self.asked: list[dict] = []
        self.answer = lambda sent: json.dumps({"workflow": None, "reason": "nothing fits"})

    async def complete(self, config, *, project_id, instructions, prompt):
        self.asked.append(json.loads(prompt))
        return ModelReply(self.answer(self.asked[-1]), 11, 3)


def pick(name):
    return lambda sent: json.dumps(
        {"workflow": next(w["number"] for w in sent["workflows"] if w["name"] == name), "reason": "it fits"}
    )


@pytest.fixture
def router() -> ScriptedRouter:
    return ScriptedRouter()


@pytest.fixture
async def routed(engine, issuer, secret_store, upstream, router):
    app = create_app(
        settings(),
        engine=engine,
        key_provider=issuer,
        secret_store=secret_store,
        egress=make_egress(upstream),
        workflow_router_factory=lambda *_: router,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c


async def name_of(client, issuer, world, wid):
    return (await client.get(f"{WF(world)}/{wid}", headers=H(issuer, world, "quinn"))).json()["name"]


async def ask(client, issuer, world, who="quinn", project="A", **body):
    return await client.post(
        ROUTE(world, project), json={"instruction": "SECRET-REQUEST-TEXT", **body}, headers=H(issuer, world, who)
    )


async def test_the_model_chooses_among_the_runnable_workflows_and_the_choice_can_be_run(
    routed, issuer, world, cfg, router, engine
):
    first, _ = await active_workflow(routed, issuer, world, cfg)
    second, _ = await active_workflow(routed, issuer, world, cfg)
    router.answer = pick(await name_of(routed, issuer, world, second))

    r = await ask(routed, issuer, world, attachmentNames=["brief.pdf"], previousWorkflowId=first)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "outcome": "matched",
        "workflowId": second,
        "workflowName": await name_of(routed, issuer, world, second),
        "reason": "it fits",
    }
    sent = router.asked[0]
    assert (sent["request"], sent["attachedFiles"], sent["previousWorkflow"]) == ("SECRET-REQUEST-TEXT", ["brief.pdf"], 1)
    assert len(sent["workflows"]) == 2 and sent["workflows"][0]["agents"]

    async with engine.connect() as c:
        row = (
            await c.execute(
                text("select target_id, details from audit_logs where action = 'workflow.route' and project_id = :p"),
                {"p": P(world)},
            )
        ).one()
    assert row[0] == second and row[1]["outcome"] == "matched" and row[1]["model"] == "m1"
    assert "SECRET-REQUEST-TEXT" not in json.dumps(row[1])


async def test_no_suitable_workflow_is_an_answer_not_an_error(routed, issuer, world, cfg, router):
    await active_workflow(routed, issuer, world, cfg)
    r = await ask(routed, issuer, world)
    assert r.status_code == 200
    assert r.json() == {"outcome": "no_match", "workflowId": None, "workflowName": None, "reason": "nothing fits"}


async def test_without_a_runnable_workflow_no_model_is_asked(routed, issuer, world, cfg, router):
    wid, _ = await active_workflow(routed, issuer, world, cfg)
    assert (await routed.post(f"{WF(world)}/{wid}/pause", headers=H(issuer, world, "quinn"))).status_code == 200
    r = await ask(routed, issuer, world)
    assert r.status_code == 200 and r.json()["outcome"] == "no_workflows"
    assert router.asked == []


async def test_a_workflow_whose_agent_is_inactive_is_not_offered(routed, issuer, world, cfg, router, engine):
    usable, _ = await active_workflow(routed, issuer, world, cfg)
    _, agent = await active_workflow(routed, issuer, world, cfg)
    async with engine.begin() as c:
        await c.execute(text("update agents set status = 'inactive' where id = :a"), {"a": agent})
    assert (await ask(routed, issuer, world)).status_code == 200
    assert [w["name"] for w in router.asked[0]["workflows"]] == [await name_of(routed, issuer, world, usable)]


async def test_workflows_the_caller_cannot_see_are_not_offered(routed, issuer, world, cfg, router, engine):
    visible, _ = await active_workflow(routed, issuer, world, cfg)
    hidden, _ = await active_workflow(routed, issuer, world, cfg)
    async with engine.begin() as c:  # in no phase and restricted to no role at all: only its creator and view-all holders see it
        await c.execute(text("delete from project_phase_workflows where workflow_id = :w"), {"w": hidden})
        await c.execute(text("update workflows set role_restricted = true where id = :w"), {"w": hidden})
    assert (await ask(routed, issuer, world, who="builder")).status_code == 200
    assert [w["name"] for w in router.asked[0]["workflows"]] == [await name_of(routed, issuer, world, visible)]


async def test_only_who_may_start_runs_may_ask(routed, issuer, world, cfg, router, engine):
    await active_workflow(routed, issuer, world, cfg)
    await _custom_role(engine, world, "target", ["project:read", "workflow:read", "run:create"])  # no workflow:execute
    assert (await ask(routed, issuer, world, who="target")).status_code == 403
    assert (await ask(routed, issuer, world, who="bob", project="B")).status_code in (403, 404)
    r = await routed.post(
        f"/api/v1/projects/{uuid.uuid4()}/workflow-routing", json={"instruction": "x"}, headers=H(issuer, world, "quinn")
    )
    assert r.status_code == 404
    assert router.asked == []


@pytest.mark.parametrize("failure", ["call", "reply"])
async def test_a_model_that_cannot_answer_is_reported_and_nothing_is_chosen(routed, issuer, world, cfg, router, failure):
    await active_workflow(routed, issuer, world, cfg)

    def broken(sent):
        if failure == "call":
            raise RouterModelError("llm.auth_failed")
        return "no idea"

    router.answer = broken
    r = await ask(routed, issuer, world)
    assert r.status_code == 503 and r.json()["code"] == "routing.unavailable"
    assert ("llm.auth_failed" if failure == "call" else "routing.unreadable_reply") in r.json()["detail"]


async def test_without_a_router_auto_mode_is_unavailable(client, issuer, world, cfg):
    r = await ask(client, issuer, world)
    assert r.status_code == 503 and r.json()["code"] == "routing.unavailable"


async def test_the_request_is_validated(routed, issuer, world):
    for body in ({"instruction": ""}, {"instruction": "x", "previousWorkflowId": "nope"}, {"instruction": "x", "other": 1}):
        r = await routed.post(ROUTE(world), json=body, headers=H(issuer, world, "quinn"))
        assert r.status_code == 422, body
