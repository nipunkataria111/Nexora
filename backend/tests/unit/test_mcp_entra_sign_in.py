"""Authentication type `entra` ("Sign in with Microsoft") without a database or the network: scopes, settings, the auth provider,
the access-token source (cache, refresh, write-back, re-authentication) and the MSAL adapter with MSAL faked.
Nothing here may print or return a token, a refresh token, the client secret or what Microsoft said."""

import asyncio
import json
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

from nexus.application import mcp_store
from nexus.application.mcp_auth import DelegatedTokenAuth
from nexus.application.mcp_oauth import TOKEN_REUSE_MARGIN_SECONDS, EntraAccessTokens
from nexus.application.ports import EntraAccessToken, EntraSignInError, McpAuthorizationRequiredError
from nexus.core.config import Settings
from nexus.core.errors import ValidationFailedError
from nexus.domain.integrations import (
    AUTH_TYPES,
    DelegatedCredential,
    McpConnection,
    authentication_headers,
    check_oauth_scopes,
)
from nexus.domain.mcp_lifecycle import auth_descriptors, credential_payload
from nexus.infrastructure.auth import entra_oauth
from nexus.infrastructure.secrets.crypto import AesGcmCredentialCipher

ADO = "https://mcp.dev.azure.com/.default"
REFRESH_STATE = "refresh-state-SECRET-1"
ACCESS = "access-token-SECRET-2"
CIPHER = AesGcmCredentialCipher([("test-k1", b"t" * 32)])


def credential(**over) -> DelegatedCredential:
    base = dict(id=uuid4(), generation=3, url="https://mcp.dev.azure.com/org", scopes=(ADO,), sealed_state=REFRESH_STATE)
    return DelegatedCredential(**(base | over))


# ---- domain --------------------------------------------------------------------------------------------------------------
def test_scopes_are_checked_and_deduplicated():
    assert check_oauth_scopes([ADO, f" {ADO} "]) == [ADO]
    assert check_oauth_scopes(["api://nexora/access_as_user", "499b84ac-1321-427f-aa17-267ca6975798/user_impersonation"])
    for bad in ([], None, ADO, ["openid"], ["offline_access"], ["mcp.dev.azure.com"], ["ftp://x/y"], ["https://x/ y"], [1]):
        with pytest.raises(ValidationFailedError):
            check_oauth_scopes(bad)
    with pytest.raises(ValidationFailedError):
        check_oauth_scopes([f"https://h{i}.example.com/.default" for i in range(11)])


def test_entra_takes_no_typed_credential():
    with pytest.raises(ValidationFailedError):
        authentication_headers("entra")
    with pytest.raises(ValidationFailedError):
        authentication_headers("entra", token="x")
    with pytest.raises(ValidationFailedError):
        credential_payload("entra", token="x", headers=None)


def test_entra_is_offered_only_where_configured():
    assert AUTH_TYPES[-1] == "entra"
    everything = [d.type for d in auth_descriptors()]
    assert everything == ["none", "bearer", "headers", "basic", "entra"]
    without = [d.type for d in auth_descriptors(tuple(t for t in AUTH_TYPES if t != "entra"))]
    assert without == ["none", "bearer", "headers", "basic"]
    entra = next(d for d in auth_descriptors() if d.type == "entra")
    assert [(f.name, f.input) for f in entra.fields] == [("microsoft", "oauth")]


def test_a_delegated_credential_never_prints_its_state():
    assert REFRESH_STATE not in repr(credential())


# ---- settings ------------------------------------------------------------------------------------------------------------
def settings(**over) -> Settings:
    base = dict(
        _env_file=None,
        environment="local",
        database_host="localhost",
        database_port=5432,
        database_name="n",
        database_user="u",
        database_password="p",
        entra_tenant_allowlist="33333333-3333-3333-3333-333333333333",
        entra_audience="api://x",
    )
    return Settings(**(base | over))


CLIENT = "00000000-0000-4000-8000-0000000000c1"


def test_sign_in_settings_are_optional_and_checked():
    assert not settings().integration_sign_in_configured
    s = settings(entra_integration_client_id=CLIENT, entra_integration_client_secret="s3cret-value")
    assert s.integration_sign_in_configured
    assert s.integration_oauth_redirect_uri_effective.startswith("http://localhost:8000/")
    assert s.frontend_base_url_effective == "http://localhost:5173"
    for bad in (
        dict(entra_integration_client_id=CLIENT),  # no credential
        dict(entra_integration_client_id="not-a-guid", entra_integration_client_secret="x"),
        dict(entra_integration_client_id=CLIENT, entra_integration_client_secret="x", entra_integration_cert_path="c.pem"),
        dict(entra_integration_client_id=CLIENT, entra_integration_cert_path="c.pem"),  # no thumbprint
        dict(entra_integration_client_id=CLIENT, entra_integration_client_secret="x", frontend_base_url="ftp://x"),
    ):
        with pytest.raises(ValueError) as e:
            settings(**bad)
        assert "s3cret" not in str(e.value)


def test_production_needs_a_certificate_and_https_addresses():
    prod = dict(
        environment="production",
        azure_key_vault_url="https://kv.vault.azure.net/",
        credential_encryption_keys="k1:" + "A" * 43 + "=",
        entra_integration_client_id=CLIENT,
    )
    with pytest.raises(ValueError, match="certificate"):
        settings(**prod, entra_integration_client_secret="s3cret-value")
    with pytest.raises(ValueError, match="REQUIRED|required"):
        settings(**prod, entra_integration_cert_path="c.pem", entra_integration_cert_thumbprint="AB")


# ---- the auth provider and the stored credential ------------------------------------------------------------------------
class FixedTokens:
    def __init__(self) -> None:
        self.asked: list[DelegatedCredential] = []

    async def access_token(self, credential: DelegatedCredential) -> str:
        self.asked.append(credential)
        return ACCESS


async def test_provider_sends_a_fresh_bearer_token_for_its_own_connection_only():
    tokens = FixedTokens()
    auth = DelegatedTokenAuth("c1", credential(), tokens)
    assert REFRESH_STATE not in repr(auth) and ACCESS not in repr(auth)
    assert await auth.request_headers(McpConnection("c1", "https://x/mcp", 5), None) == {"Authorization": f"Bearer {ACCESS}"}
    with pytest.raises(ValueError, match="another"):
        await auth.request_headers(McpConnection("c2", "https://x/mcp", 5), None)


def stored(state: str = REFRESH_STATE, url: str = "https://mcp.dev.azure.com/org") -> mcp_store.StoredCredential:
    cid = uuid4()
    key, blob = CIPHER.encrypt(json.dumps({"state": state}), context=mcp_store.credential_context(cid, url))
    return mcp_store.StoredCredential(cid, 7, "active", key, blob)


async def test_authorization_builds_the_delegated_provider_from_what_is_stored():
    tokens, cred = FixedTokens(), stored()
    auth = mcp_store.authorization(
        CIPHER, connection_id="c1", auth_type="entra", url="https://mcp.dev.azure.com/org", credential=cred,
        tokens=tokens, oauth_scopes=[ADO],
    )  # fmt: skip
    await auth.request_headers(McpConnection("c1", "https://mcp.dev.azure.com/org", 5), None)
    (asked,) = tokens.asked
    assert (asked.id, asked.generation, asked.scopes, asked.sealed_state) == (cred.id, 7, (ADO,), REFRESH_STATE)
    with pytest.raises(McpAuthorizationRequiredError):  # a deployment without Microsoft sign-in cannot use it
        mcp_store.authorization(
            CIPHER, connection_id="c1", auth_type="entra", url="https://mcp.dev.azure.com/org", credential=cred
        )


# ---- the access-token source ---------------------------------------------------------------------------------------------
class FakeConn:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    async def execute(self, statement, values=None):
        self.log.append(str(statement))

        class Result:
            rowcount = 1

        return Result()


class FakeEngine:
    def __init__(self, fail: bool = False) -> None:
        self.sql: list[str] = []
        self.fail = fail

    @asynccontextmanager
    async def begin(self):
        if self.fail:
            raise RuntimeError("database down")
        yield FakeConn(self.sql)


class FakeClient:
    def __init__(self, *results) -> None:
        self.results, self.calls = list(results), 0

    def refresh(self, state, scopes):
        self.calls += 1
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


async def test_a_token_is_reused_until_shortly_before_it_expires():
    clock, engine = Clock(), FakeEngine()
    client = FakeClient(EntraAccessToken("t1", clock.now + 3600), EntraAccessToken("t2", clock.now + 7200))
    tokens = EntraAccessTokens(engine, CIPHER, client, clock=clock)
    cred = credential()
    assert await tokens.access_token(cred) == "t1"
    clock.now += 3600 - TOKEN_REUSE_MARGIN_SECONDS - 1
    assert await tokens.access_token(cred) == "t1" and client.calls == 1
    clock.now += 2
    assert await tokens.access_token(cred) == "t2" and client.calls == 2
    assert engine.sql == []  # nothing changed in the stored sign-in: nothing written
    assert "t1" not in repr(tokens) and "t2" not in repr(tokens)


async def test_concurrent_operations_refresh_once():
    clock = Clock()
    client = FakeClient(EntraAccessToken("t1", clock.now + 3600))
    tokens = EntraAccessTokens(FakeEngine(), CIPHER, client, clock=clock)
    cred = credential()
    assert await asyncio.gather(*(tokens.access_token(cred) for _ in range(5))) == ["t1"] * 5
    assert client.calls == 1


async def test_a_renewed_sign_in_is_written_back_for_the_same_value():
    clock, engine = Clock(), FakeEngine()
    client = FakeClient(EntraAccessToken("t1", clock.now + 3600, state="renewed-state"))
    tokens = EntraAccessTokens(engine, CIPHER, client, clock=clock)
    await tokens.access_token(credential())
    (setting, update) = engine.sql
    assert "lock_timeout" in setting
    assert "update mcp_credentials" in update and "generation = :g" in update and "generation + 1" not in update


async def test_a_write_back_failure_does_not_fail_the_operation():
    clock = Clock()
    client = FakeClient(EntraAccessToken("t1", clock.now + 3600, state="renewed-state"))
    tokens = EntraAccessTokens(FakeEngine(fail=True), CIPHER, client, clock=clock)
    assert await tokens.access_token(credential()) == "t1"


async def test_a_refused_sign_in_asks_for_reconnection_and_an_unreachable_provider_does_not():
    engine = FakeEngine()
    tokens = EntraAccessTokens(engine, CIPHER, FakeClient(EntraSignInError("invalid_grant", reauthenticate=True)))
    with pytest.raises(McpAuthorizationRequiredError, match="reconnect"):
        await tokens.access_token(credential())
    assert any("reauth_required" in sql for sql in engine.sql)

    engine = FakeEngine()
    tokens = EntraAccessTokens(engine, CIPHER, FakeClient(EntraSignInError("unreachable")))
    with pytest.raises(McpAuthorizationRequiredError, match="try again"):
        await tokens.access_token(credential())
    assert engine.sql == []


async def test_a_connection_without_scopes_is_refused_without_asking_microsoft():
    client = FakeClient()
    tokens = EntraAccessTokens(FakeEngine(), CIPHER, client)
    with pytest.raises(McpAuthorizationRequiredError):
        await tokens.access_token(credential(scopes=()))
    assert client.calls == 0


# ---- the MSAL adapter (MSAL faked: no network) ----------------------------------------------------------------------------
class FakeCache:
    def __init__(self) -> None:
        self.state, self.has_state_changed = "", False

    def deserialize(self, state):
        if state == "garbage":
            raise ValueError("bad")
        self.state = state

    def serialize(self):
        return self.state or "fresh-state"


class FakeApp:
    """Stands in for msal.ConfidentialClientApplication; `script` says what each call returns."""

    script: dict = {}

    def __init__(self, client_id, client_credential, authority, token_cache=None, http_cache=None, timeout=None):
        self.cache, self.authority = token_cache, authority
        FakeApp.authority_seen = authority

    def initiate_auth_code_flow(self, scopes, redirect_uri, login_hint=None, response_mode=None):
        return {"auth_uri": "https://login.microsoftonline.com/t/oauth2/v2.0/authorize?x=1", "state": "st", "scope": scopes}

    def acquire_token_by_auth_code_flow(self, flow, params):
        result = FakeApp.script["finish"]
        if isinstance(result, Exception):
            raise result
        return result

    def get_accounts(self):
        return FakeApp.script.get("accounts", [{"home_account_id": "a"}])

    def acquire_token_silent_with_error(self, scopes, account):
        result = FakeApp.script["refresh"]
        if isinstance(result, Exception):
            raise result
        if result and "access_token" in result:
            self.cache.has_state_changed = True
            self.cache.state = "renewed-state"
        return result


@pytest.fixture
def msal_client(monkeypatch):
    monkeypatch.setattr(entra_oauth.msal, "ConfidentialClientApplication", FakeApp)
    monkeypatch.setattr(entra_oauth.msal, "SerializableTokenCache", FakeCache)
    FakeApp.script = {}
    return entra_oauth.MsalEntraClient(
        client_id=CLIENT,
        client_credential="s3cret-value",
        authority="https://login.microsoftonline.com/tenant/v2.0",
        redirect_uri="http://localhost:8000/cb",
    )


def test_adapter_uses_the_tenant_authority_and_never_prints_the_secret(msal_client):
    url, flow = msal_client.begin([ADO], login_hint="someone")
    assert url.startswith("https://login.microsoftonline.com/") and flow["state"] == "st"
    assert FakeApp.authority_seen == "https://login.microsoftonline.com/tenant"  # MSAL form, no /v2.0
    assert "s3cret" not in repr(msal_client)


def test_adapter_finish_needs_an_identity_and_a_refresh_token(msal_client):
    ok = {
        "access_token": ACCESS,
        "refresh_token": "r",
        "scope": f"{ADO} offline_access",
        "id_token_claims": {"tid": "t", "oid": "o"},
    }
    FakeApp.script["finish"] = ok
    signed_in = msal_client.finish({"state": "st"}, {"code": "c", "state": "st"})
    assert (signed_in.tenant_id, signed_in.object_id, signed_in.state) == ("t", "o", "fresh-state")
    assert ACCESS not in repr(signed_in) and "fresh-state" not in repr(signed_in)
    for result, reason in (
        ({**ok, "refresh_token": None}, "no_refresh_token"),
        ({**ok, "id_token_claims": {}}, "no_identity"),
        ({"error": "access_denied", "error_description": "user jane@example.com declined"}, "denied"),
        ({"error": "invalid_client", "error_description": "secret expired"}, "app_misconfigured"),
        (ValueError("state mismatch"), "state_mismatch"),
        (OSError("network"), "unreachable"),
    ):
        FakeApp.script["finish"] = result
        with pytest.raises(EntraSignInError) as e:
            msal_client.finish({"state": "st"}, {"code": "c", "state": "st"})
        assert e.value.reason == reason and "jane" not in str(e.value) and "secret expired" not in str(e.value)


def test_adapter_refresh_says_when_to_reconnect(msal_client):
    FakeApp.script["refresh"] = {"access_token": ACCESS, "expires_in": 3600}
    token = msal_client.refresh(REFRESH_STATE, [ADO])
    assert token.token == ACCESS and token.state == "renewed-state" and token.expires_at > 0
    cases = (
        ({"error": "invalid_grant", "error_description": "AADSTS700082 expired"}, True),
        ({"error": "interaction_required"}, True),
        ({"error": "temporarily_unavailable"}, False),
        (None, True),  # no refresh token left
        (OSError("network"), False),
    )
    for result, reconnect in cases:
        FakeApp.script["refresh"] = result
        with pytest.raises(EntraSignInError) as e:
            msal_client.refresh(REFRESH_STATE, [ADO])
        assert e.value.reauthenticate is reconnect
    FakeApp.script["refresh"] = {"access_token": ACCESS, "expires_in": 3600}
    for state, accounts in (("garbage", None), (REFRESH_STATE, [])):
        if accounts is not None:
            FakeApp.script["accounts"] = accounts
        with pytest.raises(EntraSignInError) as e:
            msal_client.refresh(state, [ADO])
        assert e.value.reauthenticate is True
