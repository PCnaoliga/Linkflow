import asyncio
from contextlib import asynccontextmanager
from ipaddress import ip_address
from unittest.mock import AsyncMock

import httpcore
import pytest

from app.enrichment.scraper import ScrapeError, Scraper, _PinnedBackend


pytestmark = pytest.mark.anyio
PUBLIC_ADDRESS = "93.184.216.34"
HTML = b"<title>LinkFlow</title><meta name='description' content='Resumo da pagina'>"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Body:
    def __init__(self, chunks):
        self.chunks = chunks
        self.read = 0

    async def __aiter__(self):
        for chunk in self.chunks:
            self.read += 1
            yield chunk


class ScriptedStream:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    @asynccontextmanager
    async def __call__(self, url, address, port):
        self.calls.append((url.host, str(address), port))
        yield self.responses.pop(0)


def response(status=200, headers=None, chunks=(HTML,)):
    headers = [(b"Content-Type", b"text/html")] if headers is None else headers
    return httpcore.Response(status, headers=headers, content=Body(chunks))


async def test_extracts_html_via_pinned_stream_and_keeps_only_visible_excerpt():
    html = HTML + b"""
      <meta property="og:title" content="Titulo social">
      <meta property="og:description" content="Descricao social">
      <body><script>hidden script</script><style>hidden CSS</style><p>Texto visivel</p></body>
    """
    stream = ScriptedStream(response(chunks=(html,)))
    resolver = AsyncMock(return_value=["2606:4700::1111", PUBLIC_ADDRESS])
    page = await Scraper(resolve=resolver, stream=stream).fetch("https://example.org/article")
    assert stream.calls == [("example.org", PUBLIC_ADDRESS, 443)]
    assert page.ai_eligible
    assert page.metadata.title == "LinkFlow"
    assert page.metadata.description == "Resumo da pagina"
    assert page.metadata.og_title == "Titulo social"
    assert page.metadata.og_description == "Descricao social"
    assert page.metadata.excerpt == "Texto visivel"


async def test_public_redirect_is_resolved_independently_and_query_disables_ai():
    stream = ScriptedStream(
        response(302, [(b"Location", b"https://pages.example.org/article?item=1")]),
        response(headers=[(b"Content-Type", b"application/xhtml+xml; charset=utf-8")]),
    )
    resolver = AsyncMock(side_effect=[[PUBLIC_ADDRESS], ["1.1.1.1"]])
    page = await Scraper(resolve=resolver, stream=stream).fetch("https://example.org/article")
    assert stream.calls == [("example.org", PUBLIC_ADDRESS, 443), ("pages.example.org", "1.1.1.1", 443)]
    assert not page.ai_eligible


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254",
                                     "100.64.0.1", "::1", "fe80::1", "fc00::1",
                                     "::ffff:127.0.0.1", "64:ff9b::a00:1", "2002:7f00:1::"])
async def test_rejects_non_public_dns_answers_even_when_one_answer_is_public(address):
    stream = ScriptedStream()
    resolver = AsyncMock(return_value=[PUBLIC_ADDRESS, address])
    with pytest.raises(ScrapeError, match="non_public_address") as error:
        await Scraper(resolve=resolver, stream=stream).fetch("https://example.org/")
    assert not error.value.retryable
    assert stream.calls == []


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("http://127.0.0.1/", "non_public_address"),
        ("https://[::1]/", "non_public_address"),
        ("https://user:secret@example.org/", "invalid_url"),
        ("https://example.org:8443/", "port_blocked"),
        ("https://example.org/?X-Amz-Signature=example", "sensitive_url"),
        ("file:///tmp/default.html", "invalid_url"),
    ],
)
async def test_blocks_literal_addresses_ports_and_credentials_without_opening_connection(url, code):
    stream = ScriptedStream()
    resolver = AsyncMock()
    with pytest.raises(ScrapeError, match=code):
        await Scraper(resolve=resolver, stream=stream).fetch(url)
    resolver.assert_not_awaited()
    assert stream.calls == []


async def test_blocks_redirect_to_non_public_address_before_second_connection():
    stream = ScriptedStream(response(302, [(b"Location", b"https://private.example.org/")]))
    resolver = AsyncMock(side_effect=[[PUBLIC_ADDRESS], ["192.168.0.1"]])
    with pytest.raises(ScrapeError, match="non_public_address"):
        await Scraper(resolve=resolver, stream=stream).fetch("https://example.org/")
    assert stream.calls == [("example.org", PUBLIC_ADDRESS, 443)]


async def test_connection_backend_uses_validated_numeric_ip_not_a_second_hostname_resolution(monkeypatch):
    connect = AsyncMock()
    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", connect)
    backend = _PinnedBackend("example.org", 443, ip_address(PUBLIC_ADDRESS))
    await backend.connect_tcp("example.org", 443, timeout=5)
    connect.assert_awaited_once_with(PUBLIC_ADDRESS, 443, 5, None, None)
    with pytest.raises(httpcore.ConnectError):
        await backend.connect_tcp("other.example.org", 443)


async def test_limits_body_while_streaming(monkeypatch):
    monkeypatch.setattr("app.enrichment.scraper.MAX_BODY_BYTES", 8)
    body = Body([b"1234", b"56789", b"unused"])
    stream = ScriptedStream(httpcore.Response(200, headers=[(b"content-type", b"text/html")], content=body))
    with pytest.raises(ScrapeError, match="body_too_large") as error:
        await Scraper(resolve=AsyncMock(return_value=[PUBLIC_ADDRESS]), stream=stream).fetch("https://example.org/")
    assert body.read == 2
    assert not error.value.retryable


@pytest.mark.parametrize(
    ("status", "headers", "code", "retry"),
    [
        (429, [(b"Retry-After", b"42")], "http_429", True),
        (503, [], "http_503", True),
        (404, [], "http_404", False),
        (200, [(b"Content-Type", b"application/pdf")], "not_html", False),
        (200, [(b"Content-Type", b"text/html"), (b"Content-Length", b"9999999")], "body_too_large", False),
        (200, [(b"Content-Type", b"text/html"), (b"Content-Encoding", b"gzip")], "unsupported_content_encoding", False),
    ],
)
async def test_distinguishes_retryable_responses_without_downloading_rejected_bodies(status, headers, code, retry):
    raw = response(status, headers)
    with pytest.raises(ScrapeError, match=code) as error:
        await Scraper(
            resolve=AsyncMock(return_value=[PUBLIC_ADDRESS]), stream=ScriptedStream(raw),
        ).fetch("https://example.org/")
    assert error.value.retryable is retry
    assert error.value.retry_after == (42 if status == 429 else None)
    assert raw.stream.read == 0


async def test_total_timeout_covers_dns(monkeypatch):
    monkeypatch.setattr("app.enrichment.scraper.MAX_SECONDS", 0.01)

    async def never_returns(host, port):
        await asyncio.Future()

    with pytest.raises(ScrapeError, match="timeout") as error:
        await Scraper(resolve=never_returns, stream=ScriptedStream()).fetch("https://example.org/")
    assert error.value.retryable
