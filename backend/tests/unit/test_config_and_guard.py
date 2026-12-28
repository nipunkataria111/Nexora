import pytest

from nexus.core.config import Settings
from nexus.core.errors import MigrationGuardError
from nexus.infrastructure.db.safety import verify_settings, verify_target

BASE = dict(
    database_host="localhost",
    database_port=5432,
    database_name="test_db",
    database_user="test_user",
    database_password="pw-not-real",
)


def make(**kw):
    return Settings(_env_file=None, **{**BASE, **kw})


def test_guard_accepts_any_configured_loopback_target():
    verify_target("localhost", 5432, "any_db_from_env", "any_user")
    verify_target("127.0.0.1", 6543, "NEXORA", "someone")


@pytest.mark.parametrize(
    "args",
    [
        ("db.example.com", 5432, "NEXORA", "someone"),
        ("localhost", None, "NEXORA", "someone"),
        ("localhost", 5432, "", "someone"),
        ("localhost", 5432, "NEXORA", None),
        (None, None, None, None),
    ],
)
def test_guard_rejects_everything_else(args):
    with pytest.raises(MigrationGuardError):
        verify_target(*args)


REMOTE = dict(database_host="db.example.com", database_remote_host="db.example.com", database_ssl_mode="require")


def test_guard_accepts_the_named_remote_host_over_tls():
    verify_settings(make(**REMOTE))


@pytest.mark.parametrize(
    "override",
    [{"database_ssl_mode": ""}, {"database_remote_host": ""}, {"database_remote_host": "other.example.com"}],
)
def test_guard_rejects_a_remote_host_without_both_opt_ins(override):
    with pytest.raises(MigrationGuardError):
        verify_settings(make(**{**REMOTE, **override}))


def test_tls_option_is_named_per_driver_and_absent_by_default():
    s = make(**REMOTE)
    assert dict(s.database_url("postgresql+asyncpg").query) == {"ssl": "require"}
    assert dict(s.database_url("postgresql+psycopg").query) == {"sslmode": "require"}
    assert dict(make().database_url("postgresql+asyncpg").query) == {}


def test_guard_message_has_no_password():
    try:
        verify_target("evil", 1, "x", "y")
    except MigrationGuardError as e:
        assert "pw-not-real" not in str(e)


def test_password_not_in_repr_or_masked_url():
    s = make()
    assert "pw-not-real" not in repr(s)
    assert "pw-not-real" not in s.database_url("postgresql+asyncpg").render_as_string()


def test_wildcard_cors_rejected():
    with pytest.raises(ValueError):
        make(cors_allowed_origins="*")


def test_local_dev_auth_rejected_in_production():
    with pytest.raises(ValueError):
        make(environment="production", auth_mode="local-dev")


def test_production_requires_entra_values():
    with pytest.raises(ValueError):
        make(environment="production", auth_mode="entra")


def test_missing_required_setting_fails(monkeypatch):
    monkeypatch.delenv("DATABASE_NAME", raising=False)  # the suite may be configured through the environment
    with pytest.raises(ValueError):
        Settings(_env_file=None, database_host="localhost")


def test_local_http_egress_exception_rejected_outside_local_and_test():
    with pytest.raises(ValueError):
        make(
            environment="staging",
            auth_mode="entra",
            entra_tenant_allowlist="t",
            entra_audience="a",
            entra_issuer="i",
            egress_allow_local_http=True,
        )
    make(environment="test", egress_allow_local_http=True)
