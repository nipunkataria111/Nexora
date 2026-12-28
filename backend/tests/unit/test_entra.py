"""Entra ID support: validator rules, issuer canonicalisation, OIDC discovery, configuration, Swagger security. No network, no DB."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from nexus.api.main import create_app
from nexus.core.config import Settings
from nexus.infrastructure.auth.entra import OidcKeyProvider, UnconfiguredValidator, build_validator, entra_issuers
from nexus.infrastructure.auth.jwt_validator import AuthError, TokenValidator, canonical_issuer

TID = "11111111-1111-1111-1111-111111111111"
OTHER_TID = "22222222-2222-2222-2222-222222222222"
AUD = "api://00000000-0000-0000-0000-0000000000aa"
V2, V1 = entra_issuers(TID)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Keys:
    def signing_key(self, token: str):
        return KEY.public_key()


def tok(**over) -> str:
    now = int(time.time())
    c = {
        "iss": V2,
        "aud": AUD,
        "tid": TID,
        "oid": "oid-1",
        "scp": "access_as_user",
        "iat": now,
        "nbf": now - 5,
        "exp": now + 600,
        **over,
    }
    return jwt.encode({k: v for k, v in c.items() if v is not None}, KEY, algorithm="RS256")


def validator(**kw) -> TokenValidator:
    args = {"issuers": [V2, V1], "audience": [AUD], "tenants": {TID}} | kw
    return TokenValidator(Keys(), **({"required_scope": "access_as_user"} | args))


def settings(**kw) -> Settings:
    base = {
        "_env_file": None,
        "environment": "local",
        "database_host": "h",
        "database_port": 5432,
        "database_name": "d",
        "database_user": "u",
        "database_password": "p",
    }
    return Settings(**(base | kw))


# ---- validator -------------------------------------------------------------------------------------------------------------
def test_v1_and_v2_tokens_yield_the_same_canonical_issuer():
    assert validator().validate(tok(iss=V2)).issuer == validator().validate(tok(iss=V1)).issuer == V2


def test_canonical_issuer_leaves_foreign_issuers_alone():
    assert canonical_issuer("https://evil.example/x", TID) == "https://evil.example/x"
    assert canonical_issuer(entra_issuers(OTHER_TID)[1], TID) == entra_issuers(OTHER_TID)[1]


@pytest.mark.parametrize(
    "over",
    [
        {"iss": "https://sts.windows.net/" + OTHER_TID + "/"},  # another tenant's issuer
        {"aud": "00000003-0000-0000-c000-000000000000"},  # a Microsoft Graph token
        {"aud": "api://other"},
        {"tid": OTHER_TID},
        {"exp": int(time.time()) - 3600},
        {"oid": None, "sub": None},
    ],
)
def test_bad_tokens_are_rejected(over):
    with pytest.raises(AuthError):
        validator().validate(tok(**over))


def test_wrong_signature_and_none_algorithm_rejected():
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(AuthError):
        validator().validate(
            jwt.encode(
                {"iss": V2, "aud": AUD, "tid": TID, "oid": "x", "scp": "access_as_user", "iat": 1, "nbf": 1, "exp": 9**10},
                other,
                "RS256",
            )
        )
    with pytest.raises(AuthError):
        validator().validate(jwt.encode({"iss": V2, "aud": AUD}, None, algorithm="none"))


def test_roles_alone_do_not_authorise_unless_allow_listed():
    t = tok(scp=None, roles=["Anything"])
    with pytest.raises(AuthError):
        validator().validate(t)
    with pytest.raises(AuthError):
        validator(app_roles={"Nexus.Service"}).validate(t)
    assert validator(app_roles={"Anything"}).validate(t).roles == {"Anything"}


def test_required_scope_is_configurable():
    t = tok(scp="custom.scope")
    with pytest.raises(AuthError):
        validator().validate(t)
    assert validator(required_scope="custom.scope").validate(t).scopes == {"custom.scope"}


def test_any_listed_audience_is_accepted_and_upn_is_a_contact_fallback():
    v = validator(audience=["api://a", AUD])
    assert v.validate(tok(upn="a@b.test", aud="api://a")).email == "a@b.test"
    assert v.validate(tok()).subject == "oid-1"


def test_oid_is_the_identity_and_sub_alone_is_rejected():
    assert validator().validate(tok(sub="s", oid="o")).subject == "o"
    with pytest.raises(AuthError):  # `sub` is pairwise per application: never an identity key (tid + oid only)
        validator().validate(tok(sub="s", oid=None))


def test_validator_refuses_empty_configuration():
    for kw in ({"issuers": []}, {"audience": []}, {"tenants": set()}):
        with pytest.raises(ValueError):
            validator(**kw)


# ---- OIDC discovery --------------------------------------------------------------------------------------------------------
AUTH = f"https://login.microsoftonline.com/{TID}/v2.0"
JWKS = "https://login.microsoftonline.com/common/discovery/v2.0/keys"


class Client:
    def get_signing_key_from_jwt(self, token):
        class K:
            key = "KEY"

        return K()


def provider(doc, calls, **kw):
    def fetch(url):
        calls.append(url)
        if isinstance(doc, Exception):
            raise doc
        return doc

    made = []
    return OidcKeyProvider(authority=AUTH, fetch_json=fetch, key_client_factory=lambda u: made.append(u) or Client(), **kw), made


def test_discovery_is_lazy_cached_and_uses_the_metadata_jwks_uri():
    calls: list[str] = []
    p, made = provider({"jwks_uri": JWKS}, calls)
    assert calls == []  # nothing fetched until the first token
    assert p.signing_key("t") == "KEY" and p.signing_key("t") == "KEY"
    assert calls == [AUTH + "/.well-known/openid-configuration"] and made == [JWKS]


@pytest.mark.parametrize(
    "uri",
    [
        "http://login.microsoftonline.com/keys",
        "https://evil.example/keys",
        None,
        5,
        "https://login.microsoftonline.com.evil.example/k",
    ],
)
def test_a_tampered_metadata_document_is_refused(uri):
    p, made = provider({"jwks_uri": uri}, [])
    with pytest.raises(AuthError):
        p.signing_key("t")
    assert made == []


def test_discovery_failure_fails_closed_with_backoff_then_recovers():
    now = [0.0]
    calls: list[str] = []
    p, _ = provider(OSError("down"), calls, failure_backoff=30, clock=lambda: now[0])
    with pytest.raises(AuthError):
        p.signing_key("t")
    with pytest.raises(AuthError):
        p.signing_key("t")
    assert len(calls) == 1  # not hammered during the backoff
    now[0] = 31
    with pytest.raises(AuthError):
        p.signing_key("t")
    assert len(calls) == 2


def test_non_https_authority_refused_outside_local():
    p = OidcKeyProvider(authority="http://login.microsoftonline.com/x/v2.0", fetch_json=lambda u: {"jwks_uri": JWKS})
    with pytest.raises(AuthError):
        p.signing_key("t")


def test_provider_needs_an_authority_or_jwks_url():
    with pytest.raises(ValueError):
        OidcKeyProvider()


# ---- configuration ---------------------------------------------------------------------------------------------------------
def prod(**kw):
    base = {
        "environment": "production",
        "auth_mode": "entra",
        "entra_tenant_allowlist": TID,
        "entra_audience": AUD,
        "azure_key_vault_url": "https://kv.test",
        "credential_encryption_keys": "k1:" + "A" * 43,
    }
    return settings(**(base | kw))


def test_issuers_and_authority_are_derived_from_the_tenant():
    s = prod()
    assert s.issuers == [V2, V1] and s.entra_authority_effective == AUTH and s.audiences == [AUD]


def test_production_fails_closed_without_entra_values():
    for drop in ("entra_tenant_allowlist", "entra_audience"):
        with pytest.raises(ValueError):
            prod(**{drop: ""})


@pytest.mark.parametrize(
    "kw",
    [
        {"entra_tenant_allowlist": "not-a-guid"},
        {"entra_audience": "00000003-0000-0000-c000-000000000000"},
        {"entra_audience": "https://graph.microsoft.com"},
        {"entra_authority": "http://login.microsoftonline.com/x/v2.0"},
        {"entra_jwks_url": "http://x.test/keys"},
        {"entra_tenant_allowlist": f"{TID},{OTHER_TID}"},  # several tenants need an explicit authority
    ],
)
def test_invalid_entra_configuration_is_refused(kw):
    with pytest.raises(ValueError):
        prod(**kw)


def test_several_tenants_are_fine_with_an_explicit_authority_when_explicitly_allow_listed():
    s = prod(entra_account_type="allowlisted_tenants", entra_tenant_allowlist=f"{TID},{OTHER_TID}", entra_authority=AUTH)
    assert s.tenants == {TID, OTHER_TID}


# ---- single-tenant account restriction (your organisation only) -------------------------------------------------------------------
MSA = "9188040d-6c67-4c5b-b112-36a304b66dad"


@pytest.mark.parametrize(
    "kw",
    [
        {"entra_tenant_allowlist": f"{TID},{OTHER_TID}", "entra_authority": AUTH},  # single_tenant (default) = exactly one
        {"entra_tenant_allowlist": MSA},  # personal Microsoft accounts
        {"entra_account_type": "allowlisted_tenants", "entra_tenant_allowlist": f"{TID},{MSA}", "entra_authority": AUTH},
        {"entra_authority": "https://login.microsoftonline.com/common/v2.0"},
        {"entra_authority": "https://login.microsoftonline.com/organizations/v2.0"},
        {"entra_authority": "https://login.microsoftonline.com/consumers/v2.0"},
        {"entra_authority": f"https://login.microsoftonline.com/{OTHER_TID}/v2.0"},  # authority of a different tenant
    ],
)
def test_only_the_configured_organisation_tenant_can_be_configured(kw):
    with pytest.raises(ValueError):
        prod(**kw)


def test_single_tenant_is_the_default_and_accepts_the_tenant_specific_authority():
    s = prod(entra_authority=f"https://login.microsoftonline.com/{TID}/v2.0")
    assert s.entra_account_type == "single_tenant" and s.tenants == {TID}


def test_client_application_allow_list_is_enforced_when_configured():
    v = validator(allowed_client_ids={"spa-client"})
    assert v.validate(tok(azp="spa-client")).subject == "oid-1"
    assert v.validate(tok(appid="spa-client")).subject == "oid-1"  # v1 tokens name the client in `appid`
    for bad in ({"azp": "other-app"}, {}):
        with pytest.raises(AuthError):
            v.validate(tok(**bad))
    assert build_validator(prod(entra_allowed_client_ids="a,b"), Keys())._clients == {"a", "b"}


# ---- credential encryption keyring -------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    ["no-separator", "k1:not*base64", "k1:" + "A" * 10, "bad id!:" + "A" * 43, "k1:" + "A" * 43 + ",k1:" + "B" * 43],
)
def test_malformed_keyrings_are_refused_without_echoing_the_value(raw):
    from nexus.core.config import get_settings  # noqa: F401  (import check only)

    with pytest.raises(ValueError) as e:
        settings(credential_encryption_keys=raw)
    assert "A" * 10 not in str(e.value) and "not*base64" not in str(e.value)


def test_production_requires_a_credential_encryption_key():
    with pytest.raises(ValueError):
        prod(credential_encryption_keys="")


def test_unconfigured_local_builds_a_validator_that_rejects_everything():
    v = build_validator(settings())
    assert isinstance(v, UnconfiguredValidator)
    with pytest.raises(AuthError):
        v.validate(tok())


def test_configured_settings_build_a_real_validator():
    assert isinstance(build_validator(prod(), Keys()), TokenValidator)


# ---- Swagger / OpenAPI -----------------------------------------------------------------------------------------------------
def schema(**kw):
    s = settings(entra_tenant_allowlist=TID, entra_audience=AUD, **kw)
    return create_app(s).openapi(), s


def test_openapi_declares_bearer_and_marks_every_operation_except_health():
    sch, _ = schema()
    assert sch["components"]["securitySchemes"] == {"bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}}
    for path, item in sch["paths"].items():
        for op in item.values():
            assert ("security" not in op) == path.startswith("/health"), path


def test_oauth_flow_appears_only_with_a_swagger_client_and_has_no_secret():
    sch, s = schema(entra_swagger_client_id="cid", entra_swagger_scopes=f"{AUD}/access_as_user")
    flow = sch["components"]["securitySchemes"]["entraOAuth"]["flows"]["authorizationCode"]
    assert flow["authorizationUrl"] == f"https://login.microsoftonline.com/{TID}/oauth2/v2.0/authorize"
    assert flow["tokenUrl"].endswith("/oauth2/v2.0/token") and list(flow["scopes"]) == [f"{AUD}/access_as_user"]
    assert "clientSecret" not in str(sch)
    assert "entraOAuth" not in schema()[0]["components"]["securitySchemes"]
    assert s.environment == "local"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.test/a", "gopher://x.test/"])
def test_default_fetcher_refuses_non_http_schemes(url):
    from nexus.infrastructure.auth.entra import default_fetch_json

    with pytest.raises(AuthError):
        default_fetch_json(url)


@pytest.mark.parametrize("over", [{"scp": "something_else"}])
def test_scope_enforced_when_configured_and_not_required_by_default(over):
    with pytest.raises(AuthError):
        validator().validate(tok(**over))
    assert validator(required_scope="").validate(tok(**over)).subject == "oid-1"  # C# parity for ANY delegated scope
    assert build_validator(prod(), Keys())._scope == ""  # the default configuration requires none
