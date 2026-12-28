"""Suite-wide safety net: the automated tests must NEVER reach a real provider.

* every non-loopback network lookup/connection raises immediately (database traffic to localhost is untouched), so a test that forgets
  to inject a fake transport cannot call api.anthropic.com or anywhere else;
* provider credentials are removed from the environment, so even a mistaken real client has no key to send.

Real-API validation lives in `scripts/validate_anthropic.py`, which is run by a person on purpose and is never collected by pytest."""

import ipaddress
import os
import socket

import pytest

PROVIDER_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL_ID", "ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "AZURE_OPENAI_API_KEY")
for _name in PROVIDER_ENV:  # also before collection: modules that read the environment at import time see nothing
    os.environ.pop(_name, None)

LOOPBACK_NAMES = {"localhost", "ip6-localhost"}


class RealNetworkBlocked(RuntimeError):
    """Raised for any attempt to touch a non-loopback address from the test suite."""


def _is_loopback(host: object) -> bool:
    if isinstance(host, bytes):
        host = host.decode(errors="ignore")
    if host in (None, "", "0.0.0.0"):  # noqa: S104 - a wildcard BIND address, not a destination
        return True
    if not isinstance(host, str):
        return False
    if host.lower() in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True, scope="session")
def _block_real_network():
    real_getaddrinfo, real_connect = socket.getaddrinfo, socket.socket.connect

    def guarded_getaddrinfo(host, *a, **k):
        if not _is_loopback(host):
            raise RealNetworkBlocked(f"the test suite may not resolve {host!r}: inject a fake transport")
        return real_getaddrinfo(host, *a, **k)

    def guarded_connect(self, address, *a, **k):
        if isinstance(address, tuple) and not _is_loopback(address[0]):
            raise RealNetworkBlocked(f"the test suite may not connect to {address[0]!r}: inject a fake transport")
        return real_connect(self, address, *a, **k)

    socket.getaddrinfo, socket.socket.connect = guarded_getaddrinfo, guarded_connect
    yield
    socket.getaddrinfo, socket.socket.connect = real_getaddrinfo, real_connect


@pytest.fixture(autouse=True)
def _no_provider_keys(monkeypatch):
    for name in PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)
