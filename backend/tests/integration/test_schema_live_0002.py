"""Live constraint/trigger tests for migration 0002. Each test rolls back."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from nexus.core.config import get_settings
from nexus.infrastructure.db.safety import verify_server, verify_target

s = get_settings()
verify_target(s.database_host, s.database_port, s.database_name, s.database_user)
PA, PB = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000b1"
U = "00000000-0000-0000-0000-000000000001"
AG, TL = "00000000-0000-0000-0000-0000000000a2", "00000000-0000-0000-0000-0000000000a3"


@pytest.fixture
def conn():
    eng = create_engine(s.database_url("postgresql+psycopg"))
    with eng.connect() as c:
        verify_server(c)
        c.execute(
            text(f"""
            insert into users (id, display_name) values ('{U}','u');
            insert into projects (id, name) values ('{PA}','pa'), ('{PB}','pb');
            insert into agents (id, project_id, name) values ('{AG}','{PA}','agent1');
            insert into tools (id, project_id, name, kind, parameters_schema, effect)
              values ('{TL}','{PB}','tool1','rest','{{}}','read');""")
        )
        yield c
        c.rollback()


def bad(conn, sql):
    sp = conn.begin_nested()
    with pytest.raises((IntegrityError, DBAPIError)) as e:
        conn.execute(text(sql))
    sp.rollback()
    return str(e.value).lower()


def test_agent_cannot_use_tool_from_other_project(conn):
    assert "foreign key" in bad(conn, f"insert into agent_tools (agent_id, tool_id, project_id) values ('{AG}','{TL}','{PA}')")


def test_agent_names_unique_per_project_case_insensitive(conn):
    assert "uq_agents_name_lower" in bad(conn, f"insert into agents (project_id, name) values ('{PA}','AGENT1')")
    conn.execute(text(f"insert into agents (project_id, name) values ('{PB}','agent1')"))  # other project: ok


def test_agent_budget_must_be_positive(conn):
    assert "positive" in bad(conn, f"insert into agents (project_id, name, max_tokens) values ('{PA}','x',0)")


def test_tool_kind_without_executor_rejected(conn):
    assert "kind" in bad(
        conn, f"insert into tools (project_id,name,kind,parameters_schema,effect) values ('{PA}','p','process','{{}}','read')"
    )


def test_tool_secret_ref_must_be_same_project(conn):
    conn.execute(
        text(
            f"insert into secret_refs (id, project_id, name, vault_secret_name) values "
            f"('00000000-0000-0000-0000-0000000000e1','{PB}','k','vault-k')"
        )
    )
    assert "foreign key" in bad(
        conn,
        f"insert into tools (project_id,name,kind,parameters_schema,effect,secret_ref_id) "
        f"values ('{PA}','t2','rest','{{}}','read','00000000-0000-0000-0000-0000000000e1')",
    )


def test_skill_scope_shape(conn):
    assert "scope_shape" in bad(conn, f"insert into skills (scope, project_id, name) values ('library','{PA}','s')")
    assert "scope_shape" in bad(
        conn, f"insert into skills (scope, project_id, owner_agent_id, name) values ('agent_copy','{PA}','{AG}','s')"
    )


def test_skill_version_immutable_but_reviewable(conn):
    conn.execute(
        text("""
        insert into skills (id, scope, name) values ('00000000-0000-0000-0000-0000000000f1','library','sk');
        insert into skill_versions (id, skill_id, version, body, body_sha256)
          values ('00000000-0000-0000-0000-0000000000f2','00000000-0000-0000-0000-0000000000f1',1,'b',repeat('a',64));""")
    )
    assert "immutable" in bad(conn, "update skill_versions set body='changed'")
    # unreviewed -> reviewed requires reviewer fields
    assert "review_complete" in bad(conn, "update skill_versions set reviewed = true")
    conn.execute(text(f"update skill_versions set reviewed=true, reviewed_by='{U}', reviewed_at=now()"))


def test_workflow_step_reserved_type_rejected(conn):
    conn.execute(text(f"insert into workflows (id, project_id, name) values ('00000000-0000-0000-0000-0000000000d1','{PA}','w')"))
    assert "type" in bad(
        conn,
        f"insert into workflow_steps (workflow_id, project_id, step_key, type) "
        f"values ('00000000-0000-0000-0000-0000000000d1','{PA}','s','sub_workflow')",  # still reserved (0012 added handoff)
    )


def test_orchestration_step_types_are_accepted_since_0012(conn):
    conn.execute(
        text(f"insert into workflows (id, project_id, name) values ('00000000-0000-0000-0000-0000000000d2','{PA}','w2')")
    )
    for i, kind in enumerate(("group_chat", "handoff", "magentic")):
        conn.execute(
            text(
                f"insert into workflow_steps (workflow_id, project_id, step_key, type, config) "
                f"values ('00000000-0000-0000-0000-0000000000d2','{PA}','s{i}','{kind}', '{{\"maxRounds\": 3}}'::jsonb)"
            )
        )


def test_workflow_step_cannot_reference_other_project_agent(conn):
    conn.execute(text(f"insert into workflows (id, project_id, name) values ('00000000-0000-0000-0000-0000000000d1','{PB}','w')"))
    assert "foreign key" in bad(
        conn,
        f"insert into workflow_steps (workflow_id, project_id, step_key, type, agent_id) "
        f"values ('00000000-0000-0000-0000-0000000000d1','{PB}','s','agent','{AG}')",
    )


def test_published_workflow_version_immutable(conn):
    conn.execute(
        text(f"""
        insert into workflows (id, project_id, name) values ('00000000-0000-0000-0000-0000000000d1','{PA}','w');
        insert into workflow_versions (id, workflow_id, project_id, version, definition, definition_sha256)
          values ('00000000-0000-0000-0000-0000000000d2','00000000-0000-0000-0000-0000000000d1','{PA}',1,'{{}}',repeat('a',64));""")
    )
    assert "immutable" in bad(conn, "update workflow_versions set notes='x'")


def test_system_limits_single_row_all_null(conn):
    row = conn.execute(text("select * from system_limits")).mappings().all()
    assert len(row) == 1 and row[0]["id"] == 1
    assert all(v is None for k, v in row[0].items() if k.startswith("max_"))  # nothing invented
    assert "single_row" in bad(conn, "insert into system_limits (id) values (2)")


def test_budget_cannot_go_negative(conn):
    assert "foreign key" in bad(conn, "insert into budget_usage (run_id, scope_key) values (gen_random_uuid(),'run')")


WF, WV = "00000000-0000-0000-0000-0000000000d1", "00000000-0000-0000-0000-0000000000d2"


def _workflow_version(conn, project):
    conn.execute(
        text(
            f"insert into workflows (id, project_id, name) values ('{WF}','{project}','w');"
            f"insert into workflow_versions (id, workflow_id, project_id, version, definition, definition_sha256) "
            f"values ('{WV}','{WF}','{project}',1,'{{}}',repeat('a',64))"
        )
    )


def _run_sql(project, key, status=None):
    cols = (
        "project_id, workflow_id, workflow_version_id, initiated_by, principal_kind, instruction, budget, "
        "config_snapshot, config_snapshot_sha256, idempotency_key"
    )
    vals = f"'{project}','{WF}','{WV}','{U}','user','i','{{}}','{{}}',repeat('a',64),'{key}'"
    if status:
        cols, vals = cols + ", status", vals + f", '{status}'"
    return f"insert into runs ({cols}) values ({vals})"


def test_run_idempotency_unique_and_status_check(conn):
    _workflow_version(conn, PA)
    conn.execute(text(_run_sql(PA, "k1")))
    assert "uq_runs_idempotency" in bad(conn, _run_sql(PA, "k1"))
    assert "status" in bad(conn, _run_sql(PA, "k2", "bogus"))


def test_run_cannot_pin_workflow_version_of_another_project(conn):
    _workflow_version(conn, PA)
    assert "foreign key" in bad(conn, _run_sql(PB, "k9"))


def test_run_events_are_immutable(conn):
    _workflow_version(conn, PA)
    rid = conn.scalar(text(_run_sql(PA, "ke") + " returning id"))
    conn.execute(text(f"insert into run_events (run_id, seq, project_id, type) values ('{rid}',1,'{PA}','started')"))
    assert "immutable" in bad(conn, "update run_events set type='x'")
    assert "seq" in bad(conn, f"insert into run_events (run_id, seq, project_id, type) values ('{rid}',0,'{PA}','x')")
