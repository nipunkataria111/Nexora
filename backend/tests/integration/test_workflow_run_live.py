"""Compiled workflow + AgentFactory + ToolGate + PostgresCheckpointStorage against the real database (fake model, fake upstream)."""

import os
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text

from nexus.application.tool_executor import RestToolExecutor
from nexus.core.errors import NotFoundError
from nexus.domain.budgets import Limits
from nexus.domain.config_resolution import ConfigResolutionError
from nexus.domain.workflows import AgentRef, ToolRef, validate_definition
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.secrets.stores import InMemorySecretStore
from nexus.maf.agents import AgentFactory, RunScope
from nexus.maf.checkpoint_keys import CheckpointContext, CheckpointKeyring
from nexus.maf.checkpoints import PostgresCheckpointStorage
from nexus.maf.middleware import RunFailureState
from nexus.maf.runtime import RunRuntime, load_specs
from nexus.maf.tools import RunToolContext, ToolGate
from nexus.maf.workflow import CHECKPOINT_TYPES, RunInput, RunTerminatedError, compile_workflow
from tests.fakes.chat_client import FakeChatClient, Turn
from tests.integration.db_helpers import make_engine

HOST = "tools.vendor.example"
NAME = "wf:v1"
RUN_LIMITS = Limits(max_tokens=100_000, max_cost=Decimal(10), max_turns=50, max_tool_calls=20)


class Env:
    def __init__(self, engine, ids):
        self.engine, self.ids = engine, ids
        self.hits: list[httpx.Request] = []
        self.status = 200
        self.key = os.urandom(32)

    def egress(self):
        def handle(req):
            self.hits.append(req)
            return httpx.Response(self.status, text="upstream-facts")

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

    def storage(self, allowed=()):
        ctx = CheckpointContext(*(uuid.UUID(self.ids[k]) for k in ("run", "project", "workflow", "user")))
        return PostgresCheckpointStorage(
            self.engine,
            ctx,
            CheckpointKeyring([("t", self.key)]),
            max_bytes=1_000_000,
            allowed_types=[*CHECKPOINT_TYPES, *allowed],
        )

    async def build(self, definition, clients, state=None, storage=None):
        state = state or RunFailureState()
        egress, secrets = self.egress(), InMemorySecretStore()
        executor = RestToolExecutor(egress, max_output_chars=1000)

        def gate(ctx: RunToolContext) -> ToolGate:
            return ToolGate(self.engine, ctx, secrets=secrets, egress=egress, executor=executor, state=state)

        uid, pid, rid = (uuid.UUID(self.ids[k]) for k in ("user", "project", "run"))
        async with self.engine.connect() as c:
            specs = await load_specs(c, pid, definition)
        factory = AgentFactory(
            self.engine,
            RunScope(rid, pid, uid, RUN_LIMITS),
            state=state,
            gate_factory=gate,
            client_factory=lambda spec: clients[str(spec.agent_id)],
        )
        step_gate = gate(RunToolContext(rid, pid, None, uid, RUN_LIMITS, None))
        rt = RunRuntime(rid, factory, specs, step_gate, state)
        return compile_workflow(definition, name=NAME, runtime=rt, checkpoint_storage=storage), state

    async def one(self, sql, **p):
        async with self.engine.connect() as c:
            return (await c.execute(text(sql), {**self.ids, **p})).all()


@pytest.fixture
async def env():
    eng = make_engine(6)
    i = {
        k: str(uuid.uuid4())
        for k in ("user", "project", "run", "workflow", "version", "sr", "cfg", "agent_a", "agent_b", "tool", "tool2")
    }
    async with eng.begin() as c:
        await c.execute(
            text(
                "update system_limits set max_temperature=1.5, max_output_tokens=1000, max_run_tokens=1000000, "
                "max_run_cost=100, max_turns=100, max_tool_calls=100 where id = 1"
            )
        )
        await c.execute(text("insert into users (id, display_name, status) values (:user, 'wr', 'approved')"), i)
        await c.execute(text("insert into projects (id, name) values (:project, :n)"), {**i, "n": "wr-" + i["project"]})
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
        await c.execute(
            text("insert into secret_refs (id, name, vault_secret_name) values (:sr, :n, 'v')"), {**i, "n": "wr" + i["sr"]}
        )
        await c.execute(
            text(
                "insert into llm_configurations (id, name, provider, secret_ref_id) values (:cfg, :n, 'openai_compatible', :sr)"
            ),
            {**i, "n": "wr-" + i["cfg"]},
        )
        for a in ("agent_a", "agent_b"):
            await c.execute(
                text(
                    "insert into agents (id, project_id, name, instructions, llm_configuration_id, model_id, temperature, "
                    "max_output_tokens, max_tokens, max_cost, max_turns, max_tool_calls, model_context_tokens) values (:a, :project, :n, 'be useful', "
                    ":cfg, 'm1', 0.5, 500, 100000, 10, 20, 10, 128000)"
                ),
                {**i, "a": i[a], "n": a},
            )
        for t in ("tool", "tool2"):
            await c.execute(
                text(
                    "insert into tools (id, project_id, name, kind, target, parameters_schema, effect, timeout_seconds, max_retries) "
                    "values (:t, :project, :n, 'rest', :u, cast(:s as jsonb), 'read', 5, 0)"
                ),
                {**i, "t": i[t], "n": t, "u": f"https://{HOST}/{t}", "s": '{"type":"object"}'},
            )
        await c.execute(text("insert into agent_tools (agent_id, tool_id, project_id) values (:agent_a, :tool, :project)"), i)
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
                "insert into runs (id, project_id, workflow_id, workflow_version_id, initiated_by, principal_kind, instruction, "
                "budget, config_snapshot, config_snapshot_sha256) values (:run, :project, :workflow, :version, :user, 'user', "
                "'i', '{}', '{}', repeat('a',64))"
            ),
            i,
        )
    yield Env(eng, i)
    async with eng.begin() as c:
        await c.execute(text("delete from runs where id = :run"), i)
        await c.execute(text("delete from workflows where id = :workflow"), i)
        for t in ("agent_tools", "agents", "tools"):
            await c.execute(text(f"delete from {t} where project_id = :project"), i)  # noqa: S608
        await c.execute(text("delete from llm_configurations where id = :cfg"), i)
        await c.execute(text("delete from secret_refs where id = :sr"), i)
        await c.execute(text("delete from project_memberships where project_id = :project"), i)
        await c.execute(text("delete from projects where id = :project"), i)
        await c.execute(text("delete from users where id = :user"), i)
        await c.execute(
            text(
                "update system_limits set max_temperature=null, max_output_tokens=null, max_run_tokens=null, max_run_cost=null, "
                "max_turns=null, max_tool_calls=null, max_concurrent_runs=null where id = 1"
            )
        )
    await eng.dispose()


def defn(env):
    return {
        "entryStepKey": "write",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {"key": "write", "type": "agent", "agentId": env.ids["agent_a"], "reads": ["topic"], "writes": ["draft"]},
            {"key": "review", "type": "agent", "agentId": env.ids["agent_b"], "reads": ["draft"], "writes": ["verdict"]},
            {"key": "lookup", "type": "tool", "toolId": env.ids["tool2"], "reads": ["verdict"], "writes": ["facts"]},
            {"key": "end", "type": "terminal", "reads": ["draft", "verdict", "facts"]},
        ],
        "edges": [{"from": "write", "to": "review"}, {"from": "review", "to": "lookup"}, {"from": "lookup", "to": "end"}],
    }


def clients(env, a_turns=None, b_turns=None):
    return {
        env.ids["agent_a"]: FakeChatClient(a_turns or [Turn(text="DRAFT")]),
        env.ids["agent_b"]: FakeChatClient(b_turns or [Turn(text="LGTM")]),
    }


async def test_definition_passes_the_single_validator_against_the_real_project(env):
    d = defn(env)
    agents = {env.ids["agent_a"]: AgentRef(True), env.ids["agent_b"]: AgentRef(True)}
    tools = {env.ids["tool"]: ToolRef(True, True), env.ids["tool2"]: ToolRef(True, True)}
    assert validate_definition(d, agents=agents, tools=tools) == []


async def test_full_run_agents_tools_budget_and_checkpoints(env):
    cl = clients(env, [Turn(tool_calls=[("tool", {"q": "x"})]), Turn(text="DRAFT-WITH-FACTS")])
    st = env.storage()
    wf, state = await env.build(defn(env), cl, storage=st)
    res = await wf.run(RunInput("write about it", {"topic": "cats"}))
    assert res.get_outputs() == [{"draft": "DRAFT-WITH-FACTS", "verdict": "LGTM", "facts": "upstream-facts"}]
    assert state.code is None and len(env.hits) == 2  # one agent tool call + one tool step
    inv = await env.one("select tool_name, status, agent_id is null from tool_invocations where run_id=:run order by started_at")
    assert [(r[0], r[1], r[2]) for r in inv] == [("tool", "succeeded", False), ("tool2", "succeeded", True)]
    usage = {
        r[0]: r[1:]
        for r in await env.one(
            "select scope_key, tokens, turns, tool_calls, reserved_tokens, reserved_turns, "
            "reserved_tool_calls from budget_usage where run_id=:run"
        )
    }
    assert set(usage) == {"run", f"agent:{env.ids['agent_a']}", f"agent:{env.ids['agent_b']}"}
    # 3 model turns (A twice because of its tool call, B once) at 10 in + 5 out; run scope also counts the tool step
    assert usage["run"] == (45, 3, 2, 0, 0, 0)
    assert usage[f"agent:{env.ids['agent_a']}"] == (30, 2, 1, 0, 0, 0)  # A's own tool call counted on A
    assert usage[f"agent:{env.ids['agent_b']}"] == (15, 1, 0, 0, 0, 0)
    assert len(await st.list_checkpoints(workflow_name=NAME)) >= 3


async def test_denied_tool_step_fails_the_run_with_a_stable_code_and_records_it(env):
    async with env.engine.begin() as c:
        await c.execute(text("delete from project_member_roles where project_id = :project"), env.ids)
    wf, state = await env.build(defn(env), clients(env))
    with pytest.raises(RunTerminatedError) as e:
        await wf.run(RunInput("go", {"topic": "cats"}))
    assert e.value.failure_code == "tool.denied.permission" and state.code == "tool.denied.permission" and env.hits == []
    assert [(r[0], r[1]) for r in await env.one("select status, error_code from tool_invocations where run_id=:run")] == [
        ("failed", "tool.denied.permission")
    ]


async def test_failed_tool_step_can_be_resumed_from_the_postgres_checkpoint_without_rerunning_agents(env):
    cl = clients(env)
    st = env.storage()
    env.status = 500
    wf, _ = await env.build(defn(env), cl, storage=st)
    with pytest.raises(RunTerminatedError) as e:
        await wf.run(RunInput("go", {"topic": "cats"}))
    assert e.value.failure_code == "tool.upstream_5xx"
    calls_before = {k: c.calls for k, c in cl.items()}
    assert calls_before == {env.ids["agent_a"]: 1, env.ids["agent_b"]: 1}

    env.status = 200  # operator fixed the upstream; resume
    wf2, _ = await env.build(defn(env), cl, storage=st)
    latest = await env.storage().get_latest(workflow_name=NAME)
    assert latest is not None
    res = await wf2.run(checkpoint_id=latest.checkpoint_id, checkpoint_storage=env.storage())
    assert res.get_outputs() == [{"draft": "DRAFT", "verdict": "LGTM", "facts": "upstream-facts"}]
    assert {k: c.calls for k, c in cl.items()} == calls_before  # agents were NOT run again
    assert [r[0] for r in await env.one("select status from tool_invocations where run_id=:run")] == [
        "succeeded"
    ]  # same row retried


async def test_replay_of_a_succeeded_tool_step_fails_closed_instead_of_inventing_a_result(env):
    await env.one("select 1")
    async with env.engine.begin() as c:
        await c.execute(
            text(
                "insert into tool_invocations (run_id, project_id, tool_id, tool_name, call_id, status) "
                "values (:run, :project, :tool2, 'tool2', :cid, 'succeeded')"
            ),
            {**env.ids, "cid": f"{env.ids['run']}:lookup"},
        )
    wf, _ = await env.build(defn(env), clients(env))
    with pytest.raises(RunTerminatedError) as e:
        await wf.run(RunInput("go", {"topic": "cats"}))
    assert e.value.failure_code == "tool.replay_result_unavailable" and env.hits == []


async def test_budget_exhaustion_on_the_run_scope_stops_the_whole_workflow(env, monkeypatch):
    import tests.integration.test_workflow_run_live as me

    monkeypatch.setattr(me, "RUN_LIMITS", Limits(max_tokens=100_000, max_cost=Decimal(10), max_turns=1, max_tool_calls=20))
    cl = clients(env, [Turn(tool_calls=[("tool", {"q": "x"})]), Turn(text="never reached")])
    wf, state = await env.build(defn(env), cl)
    with pytest.raises(RunTerminatedError) as e:
        await wf.run(RunInput("go", {"topic": "cats"}))
    assert e.value.failure_code == "budget.exceeded" and state.code == "budget.exceeded"
    assert cl[env.ids["agent_a"]].calls == 1 and cl[env.ids["agent_b"]].calls == 0  # no model call beyond the budget
    assert len(env.hits) == 1  # only the agent's own tool call ran; the workflow tool step never did


async def test_agent_config_failures_abort_before_the_run_starts(env):
    async with env.engine.begin() as c:
        await c.execute(text("update system_limits set max_turns = null where id = 1"))  # ceiling removed: fail closed
    with pytest.raises(ConfigResolutionError):
        await env.build(defn(env), clients(env))
    async with env.engine.begin() as c:
        await c.execute(text("update system_limits set max_turns = 100 where id = 1"))
        await c.execute(text("update agents set status = 'inactive' where id = :agent_b"), env.ids)
    with pytest.raises(NotFoundError):
        await env.build(defn(env), clients(env))


async def test_agent_spec_contains_only_enabled_mapped_tools_and_no_secrets(env):
    from nexus.maf.agents import load_agent_spec

    pid, aid = uuid.UUID(env.ids["project"]), uuid.UUID(env.ids["agent_a"])
    async with env.engine.connect() as c:
        assert [t["name"] for t in (await load_agent_spec(c, pid, aid)).tools] == ["tool"]
    async with env.engine.begin() as c:
        await c.execute(text("update tools set enabled = false where id = :tool"), env.ids)
    async with env.engine.connect() as c:
        spec = await load_agent_spec(c, pid, aid)
    assert spec.tools == () and "secret" not in repr(spec).lower() and "api_key" not in repr(spec).lower()
