import os
import subprocess
import sys

from nexus.infrastructure.db.seed_catalogue import ALL_PERMISSIONS, BUILT_IN_ROLES, PERMISSIONS


def test_permission_codes_unique_and_wildcard_free():
    codes = [c for c, *_ in PERMISSIONS]
    assert len(codes) == len(set(codes))
    assert not any("*" in c for c in codes)


def test_roles_only_hold_same_scope_permissions():
    scope = {c: s for c, s, *_ in PERMISSIONS}
    for name, rscope, _, perms in BUILT_IN_ROLES:
        assert perms, name
        assert all(scope[p] == rscope for p in perms), name


def test_project_admin_lacks_system_permissions_and_no_implicit_bypass():
    scope = {c: s for c, s, *_ in PERMISSIONS}
    admin = next(r for r in BUILT_IN_ROLES if r[0] == "project_admin")
    assert all(scope[p] == "project" for p in admin[3])


def test_offline_sql_generation_has_no_secret_and_seeds_everything():
    env = {**os.environ, "DATABASE_PASSWORD": "pw-not-real-123", "PYTHONUTF8": "1"}
    out = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    assert "pw-not-real-123" not in out
    assert (
        out.lower().count("insert into permissions") == len(ALL_PERMISSIONS) + 4
    )  # + platform:administer (0015), workflow:read_all (0016), document:* (0017)
    assert out.lower().count("insert into roles") == len(BUILT_IN_ROLES)
    assert "audit_logs" in out and "append-only" in out
