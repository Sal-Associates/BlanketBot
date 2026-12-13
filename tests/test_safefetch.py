import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from safefetch import SafeFetcher, UnsafeURL, _PublicOnlyResolver, is_public_ip, validate_url

BLOCKED = [
    "http://127.0.0.1/a.png",
    "http://127.1/a.png",
    "http://2130706433/a.png",
    "http://0x7f000001/a.png",
    "http://017700000001/a.png",
    "http://8/a.png",
    "http://169.254.169.254/latest/meta-data",
    "http://[::1]/a.png",
    "http://10.0.0.5/a.png",
    "http://192.168.1.1/a.png",
    "http://172.16.0.1/a.png",
    "http://100.64.0.1/a.png",
    "http://0.0.0.0/a.png",
    "http://[::ffff:127.0.0.1]/a.png",
    "http://[2002:7f00:1::]/a.png",
    "ftp://example.com/a.png",
    "file:///etc/passwd",
    "gopher://example.com/",
    "https://example.com:8080/a.png",
    "https://user:pw@example.com/a.png",
]

ALLOWED = [
    "https://example.com/a.png",
    "http://example.com:80/a.png",
    "https://8.8.8.8/a.png",
    "https://cdn.discordapp.com/attachments/1/2/a.png",
]


@pytest.mark.parametrize("url", BLOCKED)
def test_unsafe_urls_rejected(url):
    with pytest.raises(UnsafeURL):
        validate_url(url)


@pytest.mark.parametrize("url", ALLOWED)
def test_public_urls_accepted(url):
    validate_url(url)


def test_is_public_ip():
    assert is_public_ip("8.8.8.8")
    assert not is_public_ip("127.0.0.1")
    assert not is_public_ip("fe80::1%eth0")
    assert not is_public_ip("not-an-ip")


def test_fetch_of_unsafe_url_returns_none_without_a_session():
    assert asyncio.run(SafeFetcher().fetch_image("http://127.0.0.1/a.png")) is None


class _FakeInner:
    def __init__(self, addresses):
        self.addresses = addresses

    async def resolve(self, host, port=0, family=0):
        return [{"hostname": host, "host": a, "port": port, "family": 2, "proto": 0, "flags": 0} for a in self.addresses]

    async def close(self):
        pass


def test_resolver_refuses_private_results_even_for_public_names():
    resolver = _PublicOnlyResolver()
    resolver._inner = _FakeInner(["10.1.2.3"])
    with pytest.raises(OSError):
        asyncio.run(resolver.resolve("looks-public.example"))


def test_resolver_filters_mixed_results_to_public_only():
    resolver = _PublicOnlyResolver()
    resolver._inner = _FakeInner(["10.1.2.3", "8.8.8.8"])
    result = asyncio.run(resolver.resolve("example.com"))
    assert [r["host"] for r in result] == ["8.8.8.8"]