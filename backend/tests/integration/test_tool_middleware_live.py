"""AuthorizingFunctionMiddleware on a real MAF agent (fake provider, fake upstream behind the egress policy) with the real DB."""

import uuid
from dataclasses import dataclass
from decimal import Decimal

import httpx
import pytest
from agent_framework import Agent
from sqlalchemy import text

from nexus.application.secret_service import credential_context
from nexus.application.tool_executor import RestToolExecutor
from nexus.domain.budgets import RUN_SCOPE, Limits, agent_scope
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.secrets.crypto import AesGcmCredentialCipher
from nexus.infrastructure.secrets.stores import InMemorySecretStore
from nexus.maf.middleware import RunFailureState
from nexus.maf.tools import AuthorizingFunctionMiddleware, RunToolContext, ToolGate, compile_tool
from tests.fakes.chat_client import FakeChatClient, Turn
from tests.integration.db_helpers import make_engine

HOST = "tools.vendor.example"
SECRET = "mw-secret-QQQ-909090"
CIPHER = AesGcmCredentialCipher([("test-k1", b"t" * 32)])
SCHEMA = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"], "additionalProperties": False}
LIM = Limits(max_tokens=10**9, max_cost=Decimal(1000), max_turns=1000, max_tool_calls=100)


@dataclass
class Env:
    engine: object
    ids: dict
    secrets: InMemorySecretStore
    hits: list
    state: RunFailureState

    def agent(self, client, *, tools=None, limits=LIM, role_user=None, agent_limits=None):
        row = tools if tools is not None else [self.tool_row()]
        ctx = RunToolContext(
            uuid.UUID(self.ids["run"]),
            uuid.UUID(self.ids["project"]),
            uuid.UUID(self.ids["agent"]),
            uuid.UUID(role_user or self.ids["user"]),
            limits,
            agent_limits or limits,
        )
        gate = ToolGate(
            self.engine,
            ctx,
            secrets=self.secrets,
            cipher=CIPHER,
            egress=self.egress(),
            executor=RestToolExecutor(self.egress(), max_output_chars=1000),
            state=self.state,
        )
        mw = AuthorizingFunctionMiddleware(gate, self.state)
        return Agent(client=client, instructions="x", tools=[compile_tool(r) for r in row], middleware=[mw])

    def egress(self):
        def handle(req):
            self.hits.append(req)
            return httpx.Response(200, text="upstream-says-hi")

        async def public(h, p):
            return ["93.184.216.34"]

        return EgressPolicy(
            allowed_hosts=[HOST],
            resolver=public,
            max_response_bytes=10_000,
            connect_timeout=1,
            total_timeout=3,
            transport=httpx.MockTransport(handle),
        )

    def tool_row(self, **kw):
        return {
            "id": self.ids["tool"],
            "name": "lookup",
            "description": "d",
            "kind": "rest",
            "parameters_schema": SCHEMA,
            "requires_approval": False,
            **kw,
        }

    async def one(self, sql, **p):
        async with self.engine.connect() as c:
            return (await c.execute(text(sql), p)).first()

    async def run_sql(self, sql, **p):
        async with self.engine.begin() as c:
            await c.execute(text(sql), p)


@pytest.fixture
async def env():
    eng = make_engine(5)
    i = {k: str(uuid.uuid4()) for k in ("user", "project", "workflow", "version", "run", "agent", "tool", "ref", "other")}
    secrets = InMemorySecretStore()
    await secrets.put(f"proj-{i['ref']}", SECRET)
    async with eng.begin() as c:
        await c.execute(text("insert into users (id, display_name, status) values (:user, 'mw', 'approved')"), i)
        await c.execute(text("insert into projects (id, name) values (:project, :n)"), {**i, "n": "mw-" + i["project"]})
        mid = str(uuid.uuid4())
        await c.execute(
            text("insert into project_memberships (id, project_id, user_id, status) values (:m,:project,:user,'active')"),
            {**i, "m": mid},
        )
        await c.execute(
            text(
                "insert into project_member_roles (membership_id, role_id, project_id) select :m, id, :project "
                "from roles where name='project_builder' and built_in"
            ),
            {**i, "m": mid},
        )
        await c.execute(text("insert into workflows (id, project_id, name) values (:workflow, :project, 'w')"), i)
        await c.execute(
            text(
                "insert into workflow_versions (id, workflow_id, project_id, version, definition, definition_sha256) "
                "values (:version, :workflow, :project, 1, '{}', repeat('a',64))"
            ),
            i,
        )
        await c.execute(
            text(
                "insert into runs (id, project_id, workflow_id, workflow_version_id, initiated_by, principal_kind, "
                "instruction, budget, config_snapshot, config_snapshot_sha256) values (:run, :project, :workflow, "
                ":version, :user, 'user', 'i', '{}', '{}', repeat('a',64))"
            ),
            i,
        )
        await c.execute(text("insert into agents (id, project_id, name) values (:agent, :project, 'a')"), i)
        await c.execute(
            text("insert into secret_refs (id, project_id, name, vault_secret_name) values (:ref, :project, 'r', :v)"),
            {**i, "v": f"proj-{i['ref']}"},
        )
        await c.execute(
            text(
                "insert into tools (id, project_id, name, kind, target, parameters_schema, effect, timeout_seconds, "
                "max_retries, secret_ref_id) values (:tool, :project, 'lookup', 'rest', :t, cast(:s as jsonb), 'read', "
                "5, 0, :ref)"
            ),
            {**i, "t": f"https://{HOST}/run", "s": '{"type":"object"}'},
        )
        await c.execute(text("insert into agent_tools (agent_id, tool_id, project_id) values (:agent, :tool, :project)"), i)
    e = Env(eng, i, secrets, [], RunFailureState())
    yield e
    async with eng.begin() as c:
        await c.execute(text("delete from runs where id = :run"), i)
        for t in ("agent_tools", "agents", "tools", "secret_refs"):
            await c.execute(text(f"delete from {t} where project_id = :project"), i)  # noqa: S608
        await c.execute(text("delete from workflows where id = :workflow"), i)
        await c.execute(text("delete from project_memberships where project_id = :project"), i)
        await c.execute(text("delete from projects where id = :project"), i)
        await c.execute(text("delete from users where id = :user"), i)
    await eng.dispose()


def results(resp):
    return [x.result for m in resp.messages for x in m.contents if x.type == "function_result"]


def call(args=None):
    return Turn(tool_calls=[("lookup", args or {"q": "x"})])


async def invocations(env):
    async with env.engine.connect() as c:
        return (
            await c.execute(
                text("select status, error_code, call_id from tool_invocations where run_id=:r order by started_at"),
                {"r": env.ids["run"]},
            )
        ).all()


async def audit(env):
    async with env.engine.connect() as c:
        return (
            await c.execute(
                text(
                    "select outcome, details::text from audit_logs where action='tool.invoke' and "
                    "details->>'run_id' = :r order by id"
                ),
                {"r": env.ids["run"]},
            )
        ).all()


async def used(env, scope):
    r = await env.one(
        "select tool_calls, reserved_tool_calls from budget_usage where run_id=:r and scope_key=:s", r=env.ids["run"], s=scope
    )
    return tuple(r) if r else None


# -- happy path ----------------------------------------------------------------------------------------------------------
async def test_authorized_call_executes_records_and_accounts(env):
    c = FakeChatClient([call(), Turn(text="done")])
    r = await env.agent(c).run("go")
    assert r.text == "done" and c.calls == 2 and len(env.hits) == 1
    req = env.hits[0]
    assert req.headers["authorization"] == f"Bearer {SECRET}" and req.method == "POST"
    assert results(r) == ["upstream-says-hi"]  # result reached the model
    assert [(s, e) for s, e, _ in await invocations(env)] == [("succeeded", None)]
    assert await used(env, RUN_SCOPE) == (1, 0) and await used(env, agent_scope(env.ids["agent"])) == (1, 0)
    ((outcome, details),) = await audit(env)
    assert outcome == "success" and SECRET not in details and '"q"' not in details and "input_sha256" in details


async def test_function_cannot_be_invoked_without_the_middleware(env):
    tool = compile_tool(env.tool_row())
    with pytest.raises(Exception, match="AuthorizingFunctionMiddleware|execute"):
        await tool.invoke(arguments={"q": "x"})
    assert env.hits == []


# -- the seven checks ----------------------------------------------------------------------------------------------------
async def denied(env, code, *, client=None, expect_calls=1, **agent_kw):
    c = client or FakeChatClient([call(), Turn(text="should not happen")])
    await env.agent(c, **agent_kw).run("go")
    assert env.hits == [], "a denied call must never reach the upstream"
    assert env.state.code == code and c.calls == expect_calls  # governance denial ends the loop
    inv = await invocations(env)
    assert [(s, e) for s, e, _ in inv] == [("failed", code)]
    assert await used(env, RUN_SCOPE) in (None, (0, 0))  # no budget consumed
    ((outcome, details),) = await audit(env)
    assert outcome == "denied" and code in details and SECRET not in details


async def test_1_tool_not_mapped_to_this_agent(env):
    await env.run_sql("delete from agent_tools where agent_id = :agent", **env.ids)
    await denied(env, "tool.denied.not_mapped")


async def test_1a_tool_mapped_only_to_a_different_agent_in_the_same_project_is_not_mapped(env):
    other = str(uuid.uuid4())
    await env.run_sql("insert into agents (id, project_id, name) values (:o, :project, 'other')", o=other, **env.ids)
    await env.run_sql("update agent_tools set agent_id = :o where agent_id = :agent", o=other, **env.ids)
    await denied(env, "tool.denied.not_mapped")


async def test_1b_tool_from_another_project_is_not_mapped(env):
    other = {**env.ids, "p2": str(uuid.uuid4()), "t2": str(uuid.uuid4())}
    await env.run_sql("insert into projects (id, name) values (:p2, :n)", p2=other["p2"], n="mw2-" + other["p2"])
    await env.run_sql(
        "insert into tools (id, project_id, name, kind, target, parameters_schema, effect, timeout_seconds, max_retries) "
        "values (:t2, :p2, 'lookup', 'rest', 'https://tools.vendor.example/x', '{\"type\":\"object\"}', 'read', 5, 0)",
        t2=other["t2"],
        p2=other["p2"],
    )
    try:
        await denied(env, "tool.denied.not_mapped", tools=[env.tool_row(id=other["t2"])])
    finally:
        await env.run_sql("delete from tools where project_id = :p2", p2=other["p2"])
        await env.run_sql("delete from projects where id = :p2", p2=other["p2"])


@pytest.mark.parametrize(
    "sql", ["update tools set enabled = false where id = :tool", "update tools set deleted_at = now() where id = :tool"]
)
async def test_2_tool_disabled_or_deleted_after_compile(env, sql):
    await env.run_sql(sql, **env.ids)
    await denied(env, "tool.denied.disabled" if "enabled" in sql else "tool.denied.not_mapped")


@pytest.mark.parametrize(
    "sql",
    [
        "delete from project_member_roles where project_id = :project",  # role removed
        "update project_memberships set status = 'suspended' where project_id = :project",  # membership suspended
        "update users set status = 'disabled' where id = :user",  # user disabled
        "update projects set deleted_at = now() where id = :project",  # project deleted
    ],
)
async def test_3_principal_loses_access_mid_run(env, sql):
    await env.run_sql(sql, **env.ids)
    await denied(env, "tool.denied.permission")


async def test_3b_role_without_tool_execute_is_denied(env):
    await env.run_sql(
        "update project_member_roles set role_id = (select id from roles where name='project_viewer' and built_in) "
        "where project_id = :project",
        **env.ids,
    )
    await denied(env, "tool.denied.permission")


async def test_4_secret_missing_from_store_is_denied_without_detail(env):
    await env.secrets.delete(f"proj-{env.ids['ref']}")
    await denied(env, "tool.denied.secret_unavailable")


async def store_in_database(env, cipher):
    kid, blob = cipher.encrypt(SECRET, context=credential_context(env.ids["ref"]))
    await env.run_sql(
        "update secret_refs set ciphertext = :c, encryption_key_id = :k, vault_secret_name = null where id = :ref",
        c=blob,
        k=kid,
        **env.ids,
    )
    await env.secrets.delete(f"proj-{env.ids['ref']}")


async def test_a_database_secret_is_decrypted_and_sent_to_the_tool(env):
    await store_in_database(env, CIPHER)
    await env.agent(FakeChatClient([call(), Turn(text="done")])).run("go")
    assert env.hits[0].headers["authorization"] == f"Bearer {SECRET}" and env.secrets.values == {}


async def test_4_secret_under_an_unconfigured_key_is_denied_without_detail(env):
    await store_in_database(env, AesGcmCredentialCipher([("other", b"o" * 32)]))
    await denied(env, "tool.denied.secret_unavailable")


async def test_5_endpoint_changed_to_a_disallowed_host_is_denied_before_any_call(env):
    await env.run_sql("update tools set target = 'https://169.254.169.254/latest' where id = :tool", **env.ids)
    await denied(env, "tool.denied.egress")


async def test_6_budget_exhaustion_denies_and_stops(env):
    one = Limits(max_tokens=10**9, max_cost=Decimal(1000), max_turns=1000, max_tool_calls=1)
    c = FakeChatClient([call(), call(), Turn(text="x")])
    await env.agent(c, limits=one).run("go")
    assert len(env.hits) == 1 and env.state.code == "tool.denied.budget" and c.calls == 2
    assert await used(env, RUN_SCOPE) == (1, 0)
    assert [s for s, _, _ in await invocations(env)] == ["succeeded", "failed"]


async def test_6b_agent_scope_limit_is_enforced_even_if_run_scope_has_room(env):
    tight = Limits(max_tokens=10**9, max_cost=Decimal(1000), max_turns=1000, max_tool_calls=1)
    c = FakeChatClient([call(), call(), Turn(text="x")])
    await env.agent(c, agent_limits=tight).run("go")
    assert len(env.hits) == 1 and env.state.code == "tool.denied.budget"
    assert await used(env, RUN_SCOPE) == (1, 0)  # the failed all-or-nothing reservation left nothing behind


# -- approval / replay ---------------------------------------------------------------------------------------------------
async def test_tool_requiring_approval_does_not_run_before_approval(env):
    c = FakeChatClient([call(), Turn(text="x")])
    r = await env.agent(c, tools=[env.tool_row(requires_approval=True)]).run("go")
    assert env.hits == [] and r.user_input_requests and await invocations(env) == []


def seeded_call_id(env) -> str:
    """The ledger key the gate derives for the scripted model's first call (provider id `call-1-0`) in this agent context."""
    from nexus.maf.tools import qualify_call_id

    return qualify_call_id(uuid.UUID(env.ids["agent"]), None, "call-1-0")


async def test_replay_of_a_completed_call_is_not_executed_again(env):
    await env.run_sql(
        "insert into tool_invocations (run_id, project_id, tool_id, tool_name, call_id, status) "
        "values (:run, :project, :tool, 'lookup', :call, 'succeeded')",
        call=seeded_call_id(env),
        **env.ids,
    )
    c = FakeChatClient([call(), Turn(text="done")])
    r = await env.agent(c).run("go")
    assert env.hits == [] and r.text == "done"


async def test_non_idempotent_indeterminate_call_is_not_repeated_on_replay(env):
    await env.run_sql(
        "insert into tool_invocations (run_id, project_id, tool_id, tool_name, call_id, status) "
        "values (:run, :project, :tool, 'lookup', :call, 'indeterminate')",
        call=seeded_call_id(env),
        **env.ids,
    )
    c = FakeChatClient([call(), Turn(text="x")])
    await env.agent(c).run("go")
    assert env.hits == [] and env.state.code == "tool.denied.indeterminate_replay"


async def test_idempotent_indeterminate_call_is_retried_on_replay(env):
    await env.run_sql("update tools set is_idempotent = true where id = :tool", **env.ids)
    await env.run_sql(
        "insert into tool_invocations (run_id, project_id, tool_id, tool_name, call_id, status) "
        "values (:run, :project, :tool, 'lookup', :call, 'indeterminate')",
        call=seeded_call_id(env),
        **env.ids,
    )
    c = FakeChatClient([call(), Turn(text="done")])
    await env.agent(c).run("go")
    assert len(env.hits) == 1 and [s for s, _, _ in await invocations(env)] == ["succeeded"]


# -- tool-level failures are not governance denials ----------------------------------------------------------------------
async def test_invalid_arguments_return_a_generic_error_to_the_model_and_the_run_continues(env):
    await env.run_sql(
        "update tools set parameters_schema = cast(:s as jsonb) where id = :tool",
        s=str(SCHEMA).replace("'", '"').replace("False", "false"),
        **env.ids,
    )
    c = FakeChatClient([Turn(tool_calls=[("lookup", {"q": "x", "extra": "SENTINEL-ARG"})]), Turn(text="recovered")])
    r = await env.agent(c).run("go")
    assert r.text == "recovered" and env.hits == [] and env.state.code is None
    assert [(s, e) for s, e, _ in await invocations(env)] == [("failed", "tool.invalid_arguments")]
    assert all("SENTINEL-ARG" not in d for _, d in await audit(env))


async def test_a_run_already_stopped_refuses_every_further_tool_call_without_side_effects(env):
    env.state.fail("run.cancelled")
    c = FakeChatClient([call(), Turn(text="x")])
    await env.agent(c).run("go")
    assert env.hits == [] and env.state.code == "run.cancelled"
    assert await invocations(env) == [] and await audit(env) == []  # nothing recorded: the call was never attempted
    assert await used(env, RUN_SCOPE) is None
