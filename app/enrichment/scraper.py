import asyncio
import re
import socket
import ssl
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from ipaddress import IPv4Address, IPv6Address, IPv6Network, ip_address
from urllib.parse import unquote_plus, urlsplit

import httpcore
import httpx

from app.enrichment.html import Metadata, extract_metadata


MAX_BODY_BYTES = 1_500_000
MAX_REDIRECTS = 5
MAX_SECONDS = 15
_HTML_TYPES = {"text/html", "application/xhtml+xml"}
_REDIRECTS = {301, 302, 303, 307, 308}
_IPV6_TRANSLATION = tuple(
    IPv6Network(network)
    for network in ("2002::/16", "2001::/32", "64:ff9b::/96", "64:ff9b:1::/48")
)
_SENSITIVE_QUERY = re.compile(
    r"(?:^|[-_])(?:token|secret|signature|sig|key|password|passwd|credential|"
    r"authorization|auth|session|jwt|code)(?:$|[-_])",
    re.IGNORECASE,
)

Address = IPv4Address | IPv6Address
Resolver = Callable[[str, int], Awaitable[Sequence[str]]]
Stream = Callable[[httpx.URL, Address, int], AbstractAsyncContextManager[httpcore.Response]]


class ScrapeError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False, retry_after: int | None = None):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after


@dataclass(frozen=True)
class Page:
    metadata: Metadata
    ai_eligible: bool


async def _resolve(host: str, port: int) -> Sequence[str]:
    records = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [record[4][0] for record in records]


def _public_address(address: Address) -> bool:
    if not address.is_global or address.is_multicast or address.is_reserved or address.is_link_local:
        return False
    if isinstance(address, IPv6Address):
        return (
            address.scope_id is None
            and address.ipv4_mapped is None
            and not address.is_site_local
            and not any(address in network for network in _IPV6_TRANSLATION)
        )
    return True


class _PinnedBackend(httpcore.AnyIOBackend):
    """Conecta ao IP validado sem mudar o host HTTP, o SNI ou a validação do certificado."""

    def __init__(self, host: str, port: int, address: Address) -> None:
        self._host = host
        self._port = port
        self._address = address

    async def connect_tcp(
        self, host: str, port: int, timeout=None, local_address=None, socket_options=None
    ) -> httpcore.AsyncNetworkStream:
        if host != self._host or port != self._port:
            raise httpcore.ConnectError("unexpected_destination")
        return await super().connect_tcp(
            str(self._address), port, timeout, local_address, socket_options
        )


def _target(value: str) -> tuple[httpx.URL, int]:
    if len(value) > 4096 or any(char.isspace() or not char.isprintable() or char == "\\" for char in value):
        raise ScrapeError("invalid_url")
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname or "@" in parts.netloc:
            raise ScrapeError("invalid_url")
        if "%" in parts.hostname:
            raise ScrapeError("invalid_url")
        url = httpx.URL(value)
        port = parts.port if parts.port is not None else (443 if url.scheme == "https" else 80)
    except (ValueError, httpx.InvalidURL):
        raise ScrapeError("invalid_url") from None
    if port not in {80, 443}:
        raise ScrapeError("port_blocked")
    for item in re.split(r"[&;]", parts.query):
        key = unquote_plus(item.partition("=")[0]).lower()
        if _SENSITIVE_QUERY.search(key) or key.startswith(("x-amz-", "x-goog-", "x-ms-")):
            raise ScrapeError("sensitive_url")
    return url, port


def _header(headers: list[tuple[bytes, bytes]], name: bytes) -> str:
    return next((value.decode("latin-1") for key, value in headers if key.lower() == name), "")


def _retry_after(value: str) -> int | None:
    if not value:
        return None
    if len(value) <= 9 and value.isascii() and value.isdecimal():
        return int(value)
    try:
        retry_date = parsedate_to_datetime(value)
        if retry_date.tzinfo is not None:
            return max(0, int((retry_date - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, OverflowError, TypeError):
        pass
    return None


class Scraper:
    def __init__(self, *, resolve: Resolver = _resolve, stream: Stream | None = None) -> None:
        self._resolve = resolve
        self._stream = stream or self._open
        self._ssl = ssl.create_default_context()

    async def _address(self, host: str, port: int) -> Address:
        try:
            literal = ip_address(host)
        except ValueError:
            try:
                addresses = [ip_address(value) for value in await self._resolve(host, port)]
            except (OSError, ValueError):
                raise ScrapeError("dns_error", retryable=True) from None
        else:
            addresses = [literal]
        if not addresses:
            raise ScrapeError("dns_error", retryable=True)
        if not all(_public_address(address) for address in addresses):
            raise ScrapeError("non_public_address")
        return next((address for address in addresses if address.version == 4), addresses[0])

    @asynccontextmanager
    async def _open(self, url: httpx.URL, address: Address, port: int) -> AsyncIterator[httpcore.Response]:
        host = url.raw_host
        authority = b"[" + host + b"]" if b":" in host else host
        if url.port is not None:
            authority += b":" + str(url.port).encode("ascii")
        request_url = httpcore.URL(
            scheme=url.raw_scheme, host=host, port=url.port, target=url.raw_path
        )
        async with httpcore.AsyncConnectionPool(
            ssl_context=self._ssl,
            network_backend=_PinnedBackend(host.decode("ascii"), port, address),
            max_connections=1,
            max_keepalive_connections=0,
        ) as pool:
            async with pool.stream(
                "GET",
                request_url,
                headers=[
                    (b"Host", authority),
                    (b"Accept", b"text/html, application/xhtml+xml"),
                    (b"Accept-Encoding", b"identity"),
                    (b"User-Agent", b"LinkFlow/1.0"),
                ],
                extensions={"timeout": {"connect": 5.0, "read": 8.0, "write": 5.0, "pool": 5.0}},
            ) as response:
                yield response

    async def fetch(self, value: str) -> Page:
        try:
            async with asyncio.timeout(MAX_SECONDS):
                return await self._fetch(value)
        except (TimeoutError, httpcore.TimeoutException):
            raise ScrapeError("timeout", retryable=True) from None
        except (OSError, httpcore.NetworkError, httpcore.ProtocolError):
            raise ScrapeError("network_error", retryable=True) from None

    async def _fetch(self, value: str) -> Page:
        ai_eligible = True
        for hop in range(MAX_REDIRECTS + 1):
            url, port = _target(value)
            ai_eligible = ai_eligible and not url.query
            address = await self._address(url.raw_host.decode("ascii"), port)
            async with self._stream(url, address, port) as response:
                status = response.status
                if status in _REDIRECTS:
                    location = _header(response.headers, b"location").strip()
                    if not location or hop == MAX_REDIRECTS:
                        raise ScrapeError("redirect_limit" if location else "redirect_missing")
                    if any(char.isspace() or not char.isprintable() or char == "\\" for char in location):
                        raise ScrapeError("invalid_url")
                    try:
                        redirected = url.join(location)
                    except (ValueError, httpx.InvalidURL):
                        raise ScrapeError("invalid_url") from None
                    if url.scheme == "https" and redirected.scheme != "https":
                        raise ScrapeError("insecure_redirect")
                    value = str(redirected)
                    continue
                if not 200 <= status < 300:
                    retryable = status in {408, 429} or 500 <= status <= 599
                    raise ScrapeError(
                        f"http_{status}", retryable=retryable,
                        retry_after=_retry_after(_header(response.headers, b"retry-after")) if retryable else None,
                    )
                content_type = _header(response.headers, b"content-type")
                if content_type.partition(";")[0].strip().lower() not in _HTML_TYPES:
                    raise ScrapeError("not_html")
                if _header(response.headers, b"content-encoding").lower().strip() not in {"", "identity"}:
                    raise ScrapeError("unsupported_content_encoding")
                content_length = _header(response.headers, b"content-length").strip()
                if content_length and (
                    not content_length.isascii() or not content_length.isdecimal()
                    or len(content_length) > 8 or int(content_length) > MAX_BODY_BYTES
                ):
                    raise ScrapeError("body_too_large")
                body = bytearray()
                async for chunk in response.aiter_stream():
                    if len(body) + len(chunk) > MAX_BODY_BYTES:
                        raise ScrapeError("body_too_large")
                    body.extend(chunk)
                try:
                    metadata = extract_metadata(bytes(body), content_type)
                except (ValueError, AssertionError):
                    raise ScrapeError("invalid_html") from None
                return Page(metadata, ai_eligible)
        raise ScrapeError("redirect_limit")
