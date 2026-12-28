"""The suite-wide guard against real provider calls (tests/conftest.py)."""

import os
import socket

import pytest

from tests.conftest import PROVIDER_ENV, RealNetworkBlocked, _is_loopback


@pytest.mark.parametrize(
    "host", ["api.anthropic.com", "api.openai.com", "example.com", "93.184.216.34", "10.0.0.5", "169.254.169.254", "8.8.8.8"]
)
def test_resolving_or_connecting_to_anything_but_loopback_is_blocked(host):
    with pytest.raises(RealNetworkBlocked):
        socket.getaddrinfo(host, 443)
    with pytest.raises(RealNetworkBlocked), socket.socket() as s:
        s.connect((host, 443))


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "127.0.0.2"])
def test_loopback_is_still_allowed_so_the_database_keeps_working(host):
    assert socket.getaddrinfo(host, 5432)
    assert _is_loopback(host)


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1.evil.example", "localhost.evil.example", "evil-localhost", "0x7f.1", "[::1]x", "10.0.0.1", "169.254.169.254"],
)
def test_lookalike_hosts_are_not_treated_as_loopback(host):
    assert not _is_loopback(host)


async def test_an_unconfigured_real_anthropic_client_cannot_reach_the_internet():
    """What a forgotten fake would look like: the SDK's default base URL, with a key. It must fail BEFORE any connection."""
    from anthropic import AsyncAnthropic

    client = AsyncAnthropic(api_key="sk-ant-not-a-real-key", max_retries=0, timeout=2)
    with pytest.raises(Exception) as e:  # noqa: PT011 - the SDK wraps the transport error
        await client.messages.create(model="m", max_tokens=1, messages=[{"role": "user", "content": "x"}])
    chain, seen = [], set()
    exc = e.value
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        chain.append(type(exc).__name__ + str(exc))
        exc = exc.__cause__ or exc.__context__
    assert any("RealNetworkBlocked" in c or "may not resolve" in c for c in chain), chain


def test_no_provider_credentials_are_visible_to_tests():
    assert all(name not in os.environ for name in PROVIDER_ENV)


def test_the_database_settings_loader_does_not_pick_up_a_provider_key_from_the_dotenv_file(tmp_path, monkeypatch):
    """A person's real key in .env must not become application configuration: Settings ignores unknown variables."""
    from nexus.core.config import Settings

    env = tmp_path / ".env"
    env.write_text(
        "DATABASE_HOST=h\nDATABASE_PORT=1\nDATABASE_NAME=n\nDATABASE_USER=u\nDATABASE_PASSWORD=p\nANTHROPIC_API_KEY=sk-ant-SHOULD-NOT-LOAD\n"
    )
    s = Settings(_env_file=env)
    assert "sk-ant-SHOULD-NOT-LOAD" not in repr(s.model_dump()) and not hasattr(s, "anthropic_api_key")
