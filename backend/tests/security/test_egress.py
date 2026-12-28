"""SSRF suite for EgressPolicy: scheme/host/userinfo tricks, private + metadata ranges, DNS rebinding, redirects, limits."""

import asyncio

import httpx
import pytest

from nexus.infrastructure.egress import EgressDeniedError, EgressLimitError, EgressPolicy, is_public_address

PUBLIC = "93.184.216.34"
HOST = "api.vendor.example"


def policy(*, hosts=(HOST,), resolver=None, handler=None, **kw):
    async def default_resolver(host, port):
        return [PUBLIC]

    kw.setdefault("max_response_bytes", 1_000)
    kw.setdefault("connect_timeout", 1.0)
    kw.setdefault("total_timeout", 2.0)
    return EgressPolicy(
        allowed_hosts=list(hosts),
        resolver=resolver or default_resolver,
        transport=httpx.MockTransport(handler or (lambda r: httpx.Response(200, content=b"ok"))),
        **kw,
    )


async def denied(p, url, reason=None):
    with pytest.raises(EgressDeniedError) as e:
        await p.fetch("GET", url)
    if reason:
        assert e.value.reason == reason
    return e.value


async def test_allowed_https_host_works():
    r = await policy().fetch("GET", f"https://{HOST}/v1/models")
    assert r.status == 200 and r.body == b"ok"


@pytest.mark.parametrize(
    "url",
    [
        f"http://{HOST}/",
        "ftp://api.vendor.example/",
        "file:///etc/passwd",
        "gopher://api.vendor.example/",
        "javascript:alert(1)",
        "//api.vendor.example/",
        "api.vendor.example",
        "",
        "https://",
        "https:///path",
    ],
)
async def test_non_https_or_malformed_urls_denied(url):
    await denied(policy(), url)


@pytest.mark.parametrize(
    "url,reason",
    [
        (f"https://user:pw@{HOST}/", "userinfo_not_allowed"),
        (f"https://{HOST}@evil.example/", "userinfo_not_allowed"),  # allowed name used as userinfo
        (f"https://{HOST}\\@evil.example/", None),  # backslash confusion
        (f"https://{HOST}.evil.example/", "host_not_allowlisted"),  # suffix trick
        (f"https://evil{HOST}/", "host_not_allowlisted"),  # prefix trick
        (f"https://evil.example/{HOST}", "host_not_allowlisted"),
        (f"https://evil.example/?u=https://{HOST}", "host_not_allowlisted"),
        (f"https://{HOST}:8443/", "port_not_allowed"),
        (f"https://{HOST}:22/", "port_not_allowed"),
    ],
)
async def test_host_trick_urls_denied(url, reason):
    await denied(policy(), url, reason)


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "[::1]",
        "localhost",
        "169.254.169.254",
        "[fd00:ec2::254]",
        "0.0.0.0",
        "10.0.0.1",
        "192.168.0.1",
        "2130706433",
        "0x7f000001",
        "017700000001",
        "metadata.google.internal",
        "169.254.169.254.nip.io",
        "[::ffff:127.0.0.1]",
    ],
)
async def test_ip_literals_encodings_and_internal_names_denied_by_allowlist(host):
    await denied(policy(), f"https://{host}/latest/meta-data/")
    await denied(policy(), f"http://{host}/")


async def test_empty_allowlist_denies_everything():
    await denied(policy(hosts=()), f"https://{HOST}/", "host_not_allowlisted")


async def test_wildcard_matches_subdomains_only():
    p = policy(hosts=("*.corp.example",))
    assert (await p.fetch("GET", "https://a.corp.example/")).status == 200
    assert (await p.fetch("GET", "https://x.y.corp.example/")).status == 200
    await denied(p, "https://corp.example/", "host_not_allowlisted")
    await denied(p, "https://a.corp.example.evil.example/", "host_not_allowlisted")
    await denied(p, "https://evilcorp.example/", "host_not_allowlisted")


async def test_hostname_normalisation_case_and_trailing_dot():
    assert (await policy().fetch("GET", f"https://{HOST.upper()}./")).status == 200


@pytest.mark.parametrize(
    "addr",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.5.4",
        "172.31.255.255",
        "192.168.1.1",
        "169.254.169.254",
        "169.254.0.1",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "198.18.0.1",
        "192.0.0.1",
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "fd00:ec2::254",
        "ff02::1",
        "::ffff:10.0.0.1",
        "::ffff:169.254.169.254",
        "::ffff:127.0.0.1",
        "2002:a00:1::",
        "64:ff9b::a00:1",
        "2001:0:4136::1",
        "not-an-ip",
        "",
    ],
)
async def test_non_public_resolution_is_denied_even_for_allowlisted_host(addr):
    async def res(host, port):
        return [addr]

    await denied(policy(resolver=res), f"https://{HOST}/", "address_not_public" if addr not in ("", "not-an-ip") else None)


async def test_any_private_record_among_several_denies():
    async def res(host, port):
        return [PUBLIC, "10.1.2.3"]

    await denied(policy(resolver=res), f"https://{HOST}/", "address_not_public")


@pytest.mark.parametrize("addr", [PUBLIC, "8.8.8.8", "2606:4700:4700::1111"])
def test_public_addresses_are_public(addr):
    assert is_public_address(addr)


async def test_dns_rebinding_connection_is_pinned_to_the_validated_ip():
    answers = iter([[PUBLIC], ["169.254.169.254"], ["169.254.169.254"]])  # an attacker flips the record after the check
    calls = []

    async def res(host, port):
        calls.append(host)
        return next(answers)

    seen = []

    def handler(req: httpx.Request):
        seen.append((req.url.host, req.headers["host"], req.extensions.get("sni_hostname")))
        return httpx.Response(200, content=b"ok")

    await policy(resolver=res, handler=handler).fetch("GET", f"https://{HOST}/x")
    assert len(calls) == 1  # resolved once; no second lookup that could differ
    assert seen == [(PUBLIC, HOST, HOST)]  # connects to the IP, TLS/Host stay the original name


async def test_dns_failure_and_timeout_are_denied_without_detail():
    async def boom(host, port):
        raise OSError("nxdomain internal-resolver-10.0.0.2")

    async def slow(host, port):
        await asyncio.sleep(5)

    e = await denied(policy(resolver=boom), f"https://{HOST}/", "dns_failure")
    assert "10.0.0.2" not in str(e) and "internal" not in str(e)
    await denied(policy(resolver=slow, connect_timeout=0.1), f"https://{HOST}/", "dns_failure")


async def test_error_messages_never_include_addresses_or_urls():
    async def res(host, port):
        return ["10.9.8.7"]

    e = await denied(policy(resolver=res), f"https://{HOST}/secret-path?token=abc")
    assert "10.9.8.7" not in str(e) and "secret-path" not in str(e) and "token" not in str(e)


# ---- redirects -------------------------------------------------------------------------------------------------------
async def test_redirects_are_not_followed_by_default():
    r = await policy(handler=lambda req: httpx.Response(302, headers={"location": "http://169.254.169.254/"})).fetch(
        "GET", f"https://{HOST}/"
    )
    assert r.status == 302  # returned as-is; never chased


@pytest.mark.parametrize(
    "target",
    [
        "http://169.254.169.254/latest",
        "https://169.254.169.254/",
        "https://127.0.0.1/",
        "https://evil.example/",
        "file:///etc/passwd",
        "http://api.vendor.example/",
    ],
)
async def test_redirect_targets_are_revalidated(target):
    p = policy(max_redirects=3, handler=lambda req: httpx.Response(302, headers={"location": target}))
    with pytest.raises(EgressDeniedError):
        await p.fetch("GET", f"https://{HOST}/")


async def test_redirect_to_allowlisted_host_that_resolves_private_is_denied():
    async def res(host, port):
        return ["10.0.0.5"] if host == "internal.vendor.example" else [PUBLIC]

    p = policy(
        hosts=(HOST, "internal.vendor.example"),
        resolver=res,
        max_redirects=3,
        handler=lambda req: httpx.Response(302, headers={"location": "https://internal.vendor.example/"}),
    )
    await denied(p, f"https://{HOST}/", "address_not_public")


async def test_redirect_chain_to_allowed_host_works_and_strips_credentials_cross_host():
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.headers["host"], req.headers.get("authorization")))
        if req.headers["host"] == HOST:
            return httpx.Response(302, headers={"location": "https://other.vendor.example/done"})
        return httpx.Response(200, content=b"final")

    p = policy(hosts=(HOST, "other.vendor.example"), max_redirects=3, handler=handler)
    r = await p.fetch("GET", f"https://{HOST}/", headers={"Authorization": "Bearer SECRET"})
    assert r.body == b"final" and seen == [(HOST, "Bearer SECRET"), ("other.vendor.example", None)]


async def test_redirect_loop_is_bounded():
    p = policy(max_redirects=3, handler=lambda req: httpx.Response(302, headers={"location": f"https://{HOST}/again"}))
    with pytest.raises(EgressLimitError) as e:
        await p.fetch("GET", f"https://{HOST}/")
    assert e.value.reason == "too_many_redirects"


# ---- limits ----------------------------------------------------------------------------------------------------------
async def test_response_size_is_capped():
    p = policy(max_response_bytes=100, handler=lambda req: httpx.Response(200, content=b"x" * 5000))
    with pytest.raises(EgressLimitError) as e:
        await p.fetch("GET", f"https://{HOST}/")
    assert e.value.reason == "response_too_large"


async def test_slow_upstream_hits_total_timeout():
    async def handler(req):
        await asyncio.sleep(5)
        return httpx.Response(200)

    with pytest.raises(EgressLimitError) as e:
        await policy(total_timeout=0.2, handler=handler).fetch("GET", f"https://{HOST}/")
    assert e.value.reason == "timeout"


async def test_validate_preflight_matches_fetch_rules():
    await policy().validate(f"https://{HOST}/v1")
    with pytest.raises(EgressDeniedError):
        await policy().validate("https://169.254.169.254/")


# ---- local-development exception (loopback over http) ---------------------------------------------------------------
async def test_loopback_http_denied_unless_explicitly_enabled():
    async def res(host, port):
        return ["127.0.0.1"]

    await denied(policy(resolver=res, hosts=()), "http://127.0.0.1:8080/")
    ok = policy(resolver=res, hosts=(), allow_local_http=True)
    assert (await ok.fetch("GET", "http://127.0.0.1:8080/")).status == 200
    await denied(ok, "http://169.254.169.254/")  # the exception covers loopback ONLY
    await denied(ok, "http://10.0.0.1:8080/")


async def test_localhost_name_that_resolves_elsewhere_is_denied_even_in_local_mode():
    async def res(host, port):
        return ["10.0.0.9"]

    await denied(
        policy(resolver=res, hosts=(), allow_local_http=True), "http://localhost:8080/", "loopback_name_resolves_elsewhere"
    )


async def test_real_socket_roundtrip_size_cap_and_redirect_to_metadata_blocked():
    """Uses the real httpx transport against a throw-away loopback server (local mode)."""

    async def serve(reader, writer):
        req = (await reader.readuntil(b"\r\n\r\n")).decode()
        if req.startswith("GET /big"):
            body = b"x" * 10_000
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)
        elif req.startswith("GET /redir"):
            writer.write(
                b"HTTP/1.1 302 Found\r\nLocation: http://169.254.169.254/\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
        else:
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:

        async def res(host, p):
            return ["127.0.0.1"]

        p = EgressPolicy(
            allowed_hosts=[],
            allow_local_http=True,
            max_response_bytes=500,
            connect_timeout=1,
            total_timeout=3,
            max_redirects=3,
            resolver=res,
            allowed_ports=frozenset({port}),
        )
        assert (await p.fetch("GET", f"http://127.0.0.1:{port}/ok")).body == b"ok"
        with pytest.raises(EgressLimitError):
            await p.fetch("GET", f"http://127.0.0.1:{port}/big")
        with pytest.raises(EgressDeniedError):
            await p.fetch("GET", f"http://127.0.0.1:{port}/redir")
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize("url", [f"http://{HOST}/", f"http://{HOST}:443/", f"http://{HOST}:80/"])
async def test_local_http_mode_never_downgrades_non_loopback_hosts_to_plaintext(url):
    await denied(policy(allow_local_http=True), url, "scheme_not_allowed")


# ---- project tools: any public endpoint, every other control kept ----------------------------------------------------
@pytest.mark.parametrize("url", ["https://anything.example/run", "https://another.example:8443/run"])
async def test_for_tools_needs_no_allow_list_and_leaves_the_original_policy_strict(url):
    async def public(host, port):
        return ["93.184.216.34"]

    strict = EgressPolicy(allowed_hosts=[], resolver=public, max_response_bytes=10, connect_timeout=1, total_timeout=1)
    await strict.for_tools().validate(url)
    with pytest.raises(EgressDeniedError):
        await strict.validate(url)


@pytest.mark.parametrize(
    "url,address,reason",
    [
        ("http://anything.example/", "93.184.216.34", "scheme_not_allowed"),
        ("https://u:p@anything.example/", "93.184.216.34", "userinfo_not_allowed"),
        ("https://localhost/", "127.0.0.1", "host_not_allowlisted"),
        ("https://metadata.example/", "169.254.169.254", "address_not_public"),
        ("https://intranet.example/", "10.0.0.5", "address_not_public"),
        ("https://rebind.example/", "127.0.0.1", "address_not_public"),
    ],
)
async def test_for_tools_keeps_the_ssrf_controls(url, address, reason):
    async def resolve(host, port):
        return [address]

    p = EgressPolicy(allowed_hosts=[], resolver=resolve, max_response_bytes=10, connect_timeout=1, total_timeout=1)
    with pytest.raises(EgressDeniedError) as e:
        await p.for_tools().validate(url)
    assert e.value.reason == reason


@pytest.mark.parametrize(
    "url", ["https://169.254.169.254/latest", "https://10.0.0.5/", "https://[::1]:8443/", "https://[fd00::1]/"]
)
async def test_for_tools_refuses_non_public_ip_literals_even_if_the_resolver_says_otherwise(url):
    with pytest.raises(EgressDeniedError):
        await policy(hosts=()).for_tools().validate(url)
