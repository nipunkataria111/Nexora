"""EGRESS_MODEL_PRIVATE_ENDPOINTS: exact operator-listed origins for self-hosted MODEL servers (Ollama). Nothing broader opens:
not another port, scheme or host, not tools, and never a metadata/link-local address."""

import httpx
import pytest

from nexus.core.config import Settings
from nexus.infrastructure.egress import (
    EgressConfigError,
    EgressDeniedError,
    EgressLimitError,
    EgressPolicy,
    parse_private_origins,
)
from tests.security.test_egress import PUBLIC, denied, policy

OLLAMA = "http://ollama.internal:11434"


def resolving(mapping):
    async def res(host, port):
        return mapping.get(host, [PUBLIC])

    return res


def private_policy(origins=OLLAMA, resolver=None, **kw):
    return policy(
        hosts=("api.vendor.example",),
        resolver=resolver or resolving({"ollama.internal": ["10.0.4.12"], "localhost": ["127.0.0.1"]}),
        private_origins=origins,
        **kw,
    )


async def test_a_listed_private_origin_is_reachable_over_http_on_its_port():
    seen = []
    p = private_policy(handler=lambda r: seen.append(r) or httpx.Response(200, content=b"ok"))
    r = await p.fetch("GET", f"{OLLAMA}/api/tags")
    assert r.status == 200 and str(seen[0].url).startswith("http://10.0.4.12:11434")  # pinned to the validated IP
    assert seen[0].headers["host"] == "ollama.internal:11434"
    await p.validate(OLLAMA)


@pytest.mark.parametrize(
    "url,reason",
    [
        ("http://ollama.internal:11435/api/tags", "scheme_not_allowed"),  # another port is another origin
        ("https://ollama.internal:11434/api/tags", "port_not_allowed"),  # another scheme too
        ("http://ollama.internal/api/tags", "scheme_not_allowed"),
        ("http://other.internal:11434/api/tags", "scheme_not_allowed"),
        ("http://sub.ollama.internal:11434/", "scheme_not_allowed"),  # no implicit wildcard
        ("http://10.0.4.13:11434/", "scheme_not_allowed"),  # neighbouring address
    ],
)
async def test_only_the_exact_origin_is_opened(url, reason):
    await denied(private_policy(), url, reason)


async def test_metadata_and_link_local_addresses_stay_blocked_even_for_a_listed_origin():
    for addr in ("169.254.169.254", "fe80::1", "fd00:ec2::254", "0.0.0.0", "224.0.0.1", "::ffff:169.254.169.254"):
        p = private_policy(resolver=resolving({"ollama.internal": [addr]}))
        await denied(p, f"{OLLAMA}/api/tags", "address_not_allowed")
    # one bad address among good ones (DNS answer mixing) is still refused
    p = private_policy(resolver=resolving({"ollama.internal": ["10.0.4.12", "169.254.169.254"]}))
    await denied(p, f"{OLLAMA}/api/tags", "address_not_allowed")


async def test_dns_failure_is_still_reported_for_a_listed_origin():
    async def broken(host, port):
        raise OSError("nope")

    await denied(private_policy(resolver=broken), f"{OLLAMA}/api/tags", "dns_failure")


async def test_tools_can_never_use_model_private_origins():
    tools = private_policy().for_tools()
    await denied(tools, f"{OLLAMA}/api/tags", "scheme_not_allowed")
    with pytest.raises(EgressDeniedError):
        await tools.fetch("GET", "https://ollama.internal:11434/api/tags")  # resolves private: refused for tools


async def test_public_model_hosts_keep_the_allow_list_and_port_443():
    p = private_policy()
    await denied(p, "https://evil.example/v1", "host_not_allowlisted")
    await denied(p, "https://api.vendor.example:8443/v1", "port_not_allowed")
    assert (await p.fetch("GET", "https://api.vendor.example/v1")).status == 200


async def test_loopback_rules_are_unchanged_without_a_listing():
    p = private_policy(origins="")
    await denied(p, "http://localhost:11434/api/tags", "scheme_not_allowed")  # EGRESS_ALLOW_LOCAL_HTTP is off
    p = private_policy(origins="", allow_local_http=True)
    assert (await p.fetch("GET", "http://localhost:11434/api/tags")).status == 200


@pytest.mark.parametrize(
    "raw",
    [
        "http://*.internal:11434",
        "http://10.0.0.0/8",
        "http://ollama.internal:11434/api",
        "http://user:pw@ollama.internal:11434",
        "ollama.internal:11434",
        "ftp://ollama.internal:21",
        "http://169.254.169.254",
        "http://[fe80::1]:11434",
        "http://ollama.internal:11434?x=1",
    ],
)
def test_malformed_or_broad_entries_are_refused_at_start_up(raw):
    with pytest.raises(EgressConfigError):
        parse_private_origins(raw)


def test_entries_are_normalized_and_default_ports_applied():
    assert parse_private_origins(" http://Ollama.Internal:11434 , https://gpu.lan ,http://10.0.0.5:11434/") == {
        ("http", "ollama.internal", 11434),
        ("https", "gpu.lan", 443),
        ("http", "10.0.0.5", 11434),
    }


def test_settings_wire_the_private_list_and_the_timeout_ceiling():
    s = Settings(
        _env_file=None,
        environment="test",
        database_host="localhost",
        database_port=5432,
        database_name="x",
        database_user="u",
        database_password="p",
        egress_allowed_hosts="api.vendor.example",
        egress_model_private_endpoints=OLLAMA,
        egress_model_timeout_ceiling_seconds=300,
    )
    p = EgressPolicy.from_settings(s)
    assert p.model_timeout_ceiling == 300 and p.with_total_timeout(240).total_timeout == 240
    with pytest.raises(ValueError):
        p.with_total_timeout(301)  # a configuration can never exceed the operator ceiling
    assert p.for_tools().model_timeout_ceiling == p.total_timeout  # tools never get the longer model timeout
    with pytest.raises(ValueError):
        Settings(**{**s.model_dump(), "egress_model_timeout_ceiling_seconds": 5}, _env_file=None)  # below the total


async def test_a_refused_connection_falls_back_to_the_next_validated_address_only():
    """`localhost` -> ::1 first, but Ollama listens on 127.0.0.1 only: the other address of the SAME answer is used."""
    seen = []

    def handler(req):
        seen.append(req.url.host)
        if req.url.host == "::1":
            raise httpx.ConnectError("refused", request=req)
        return httpx.Response(200, content=b"ok")

    p = policy(hosts=(), resolver=resolving({"localhost": ["::1", "127.0.0.1"]}), handler=handler, allow_local_http=True)
    assert (await p.fetch("GET", "http://localhost:11434/api/tags")).status == 200
    assert seen == ["::1", "127.0.0.1"]


async def test_a_failure_after_sending_is_never_retried_on_another_address():
    seen = []

    def handler(req):
        seen.append(req.url.host)
        raise httpx.ReadError("reset mid-response", request=req)  # the request was already sent

    p = policy(hosts=(), resolver=resolving({"localhost": ["::1", "127.0.0.1"]}), handler=handler, allow_local_http=True)
    with pytest.raises(EgressLimitError):
        await p.fetch("POST", "http://localhost:11434/api/chat", content=b"{}")
    assert seen == ["::1"]  # no duplicate chat request


async def test_fallback_never_leaves_the_validated_answer():
    seen = []

    def handler(req):
        seen.append(req.url.host)
        raise httpx.ConnectError("refused", request=req)

    p = private_policy(resolver=resolving({"ollama.internal": ["10.0.4.12", "10.0.4.13"]}), handler=handler)
    with pytest.raises(EgressLimitError) as e:
        await p.fetch("GET", f"{OLLAMA}/api/tags")
    assert e.value.reason == "connection_failed" and seen == ["10.0.4.12", "10.0.4.13"]
