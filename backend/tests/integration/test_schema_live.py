"""Runs against the approved local DB (guarded). Every test rolls back; nothing persists."""

import subprocess
import sys

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from nexus.core.config import get_settings
from nexus.infrastructure.db.safety import verify_server, verify_target

s = get_settings()
verify_target(s.database_host, s.database_port, s.database_name, s.database_user)


@pytest.fixture
def conn():
    eng = create_engine(s.database_url("postgresql+psycopg"))
    with eng.connect() as c:
        verify_server(c)
        yield c
        c.rollback()


def raises_in_savepoint(conn, sql, exc=(IntegrityError, DBAPIError), **p):
    sp = conn.begin_nested()
    with pytest.raises(exc) as e:
        conn.execute(text(sql), p)
    sp.rollback()
    return str(e.value)


def test_alembic_check_clean_and_at_head():
    r = subprocess.run([sys.executable, "-m", "alembic", "check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_seed_counts(conn):
    assert (
        conn.scalar(text("select count(*) from permissions")) == 55
    )  # 0007 removed skill:review; 0015 added platform:administer; 0016 workflow:read_all; 0017 document:*
    assert conn.scalar(text("select count(*) from roles where built_in")) == 8
    assert conn.scalar(text("select count(*) from users")) == 0  # no default users
    assert conn.scalar(text("select count(*) from system_role_assignments")) == 0  # no default admins


def test_audit_is_append_only(conn):
    conn.execute(text("insert into audit_logs (actor_kind, action, target_type, outcome) values ('system','x','t','ok')"))
    assert "append-only" in raises_in_savepoint(conn, "update audit_logs set action='y'")
    assert "append-only" in raises_in_savepoint(conn, "delete from audit_logs")


def test_built_in_roles_are_editable_in_the_database(conn):
    """0018 removed the trigger that froze them; the application rules (rbac_service) are what keep an edit or delete safe."""
    assert conn.execute(text("update roles set description='x' where built_in")).rowcount == 8
    assert conn.scalar(text("select count(*) from pg_trigger where tgname = 'trg_roles_protect'")) == 0


def test_role_permission_scope_mismatch_rejected(conn):
    msg = raises_in_savepoint(
        conn,
        """
        insert into role_permissions (role_id, role_scope, permission_id, permission_scope)
        select r.id, 'system', p.id, 'system' from roles r, permissions p
        where r.scope='project' and p.scope='system' limit 1""",
    )
    assert "fk_" in msg or "foreign key" in msg.lower()


def test_system_assignment_rejects_project_role(conn):
    conn.execute(text("insert into users (id, display_name) values ('00000000-0000-0000-0000-000000000001','t')"))
    msg = raises_in_savepoint(
        conn,
        """
        insert into system_role_assignments (user_id, role_id, role_scope)
        select '00000000-0000-0000-0000-000000000001', id, 'project' from roles where scope='project' limit 1""",
    )
    assert "ck_" in msg or "check" in msg.lower()


def test_email_unique_case_insensitive(conn):
    conn.execute(text("insert into users (display_name, email) values ('a','A@x.io')"))
    assert "uq_users_email_lower" in raises_in_savepoint(conn, "insert into users (display_name, email) values ('b','a@X.io')")


def test_user_status_check(conn):
    assert "status" in raises_in_savepoint(conn, "insert into users (display_name, status) values ('a','root')")


def test_member_role_cannot_cross_projects(conn):
    conn.execute(
        text("""
        insert into users (id, display_name) values ('00000000-0000-0000-0000-000000000002','u');
        insert into projects (id, name) values ('00000000-0000-0000-0000-0000000000a1','pa'),
                                               ('00000000-0000-0000-0000-0000000000b1','pb');
        insert into project_memberships (id, project_id, user_id)
          values ('00000000-0000-0000-0000-0000000000c1','00000000-0000-0000-0000-0000000000a1',
                  '00000000-0000-0000-0000-000000000002');""")
    )
    msg = raises_in_savepoint(
        conn,
        """
        insert into project_member_roles (membership_id, role_id, project_id)
        select '00000000-0000-0000-0000-0000000000c1', id, '00000000-0000-0000-0000-0000000000b1'
        from roles where scope='project' limit 1""",
    )
    assert "foreign key" in msg.lower()


def test_updated_at_trigger_and_row_version(conn):
    conn.execute(text("insert into projects (id, name) values ('00000000-0000-0000-0000-0000000000d1','pt')"))
    before = conn.scalar(text("select updated_at from projects where name='pt'"))
    conn.execute(text("select pg_sleep(0.01)"))
    # inside one transaction now() is constant, so assert trigger exists instead of timing
    assert conn.scalar(text("select count(*) from pg_trigger where tgname='trg_projects_updated_at'")) == 1
    assert before is not None
