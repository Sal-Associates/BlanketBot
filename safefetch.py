import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver

ALLOWED_PORTS = {None, 80, 443}
MAX_REDIRECTS = 3
USER_AGENT = "BlanketBot-ImageScan/1.0"


class UnsafeURL(Exception):
    pass


def is_public_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    if ip.version == 6 and (ip.sixtofour is not None or ip.teredo is not None):
        return False
    return ip.is_global


def validate_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURL("scheme")
    if not parts.hostname:
        raise UnsafeURL("host")
    if parts.username is not None or parts.password is not None:
        raise UnsafeURL("credentials")
    try:
        port = parts.port
    except ValueError:
        raise UnsafeURL("port")
    if port not in ALLOWED_PORTS:
        raise UnsafeURL("port")
    host = parts.hostname
    try:
        ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        pass
    else:
        if not is_public_ip(host):
            raise UnsafeURL("address")
        return
    try:
        legacy = socket.inet_ntoa(socket.inet_aton(host))
    except OSError:
        return
    if not is_public_ip(legacy):
        raise UnsafeURL("address")


class _PublicOnlyResolver(AbstractResolver):
    def __init__(self):
        self._inner = None

    async def resolve(self, host, port=0, family=socket.AF_INET):
        if self._inner is None:
            self._inner = aiohttp.ThreadedResolver()
        results = await self._inner.resolve(host, port, family)
        public = [r for r in results if is_public_ip(r["host"])]
        if not public:
            raise OSError(f"{host} does not resolve to a public address")
        return public

    async def close(self):
        if self._inner is not None:
            await self._inner.close()


class SafeFetcher:
    def __init__(self, max_bytes: int = 8 * 1024 * 1024, timeout: float = 10.0):
        self.max_bytes = max_bytes
        self.timeout = timeout
        self._session: aiohttp.ClientSession | None = None

    async def start(self):
        connector = aiohttp.TCPConnector(resolver=_PublicOnlyResolver(), limit=8)
        self._session = aiohttp.ClientSession(
            connector=connector,
            timeout=aiohttp.ClientTimeout(total=self.timeout),
            headers={"User-Agent": USER_AGENT},
        )

    async def close(self):
        if self._session:
            await self._session.close()

    async def fetch_image(self, url: str) -> bytes | None:
        try:
            return await self._fetch(url)
        except (UnsafeURL, aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            return None

    async def _fetch(self, url: str) -> bytes | None:
        for _ in range(MAX_REDIRECTS + 1):
            validate_url(url)
            async with self._session.get(url, allow_redirects=False) as resp:
                if resp.status in (301, 302, 303, 307, 308):
                    location = resp.headers.get("Location")
                    if not location:
                        return None
                    url = urljoin(url, location)
                    continue
                if resp.status != 200:
                    return None
                ctype = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if not ctype.startswith("image/"):
                    return None
                if resp.content_length is not None and resp.content_length > self.max_bytes:
                    return None
                data = bytearray()
                async for chunk in resp.content.iter_chunked(65536):
                    data += chunk
                    if len(data) > self.max_bytes:
                        return None
                return bytes(data)
        return None