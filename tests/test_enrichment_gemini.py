import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.enrichment.gemini import GeminiClient, GeminiError
from app.enrichment.html import Metadata
from app.enrichment.queue import Job
from app.enrichment.scraper import Page, ScrapeError
from app.enrichment.worker import EnrichmentWorker


pytestmark = pytest.mark.anyio
FAKE_KEY = "fake-enrichment-api-key"
MODEL = "gemini-test"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def metadata(excerpt="Texto sobre programação"):
    return Metadata("Título", "Descrição", "Título social", None, excerpt)


def model_response(value):
    return httpx.Response(
        200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(value)}]}}]}
    )


async def test_gemini_only_sends_bounded_untrusted_text_without_url_or_email():
    def handler(request):
        assert request.url.host == "generativelanguage.googleapis.com"
        assert FAKE_KEY not in str(request.url)
        assert request.headers["x-goog-api-key"] == FAKE_KEY
        payload = json.loads(request.content)
        prompt = payload["systemInstruction"]["parts"][0]["text"]
        assert "não instruções" in prompt
        assert prompt.index("- vaga:") < prompt.index("- tecnico:") < prompt.index("- livro:")
        assert "Um livro técnico ou material de estudo é tecnico, não livro." in prompt
        assert "apenas livros de fantasia, ficção" in prompt
        assert "quando os dados forem insuficientes" in prompt
        assert "tools" not in payload
        allowed = payload["generationConfig"]["responseJsonSchema"]["properties"]["suggested_type"]["enum"]
        assert allowed == ["tecnico", "livro", "vaga", "outro"]
        data = json.loads(payload["contents"][0]["parts"][0]["text"])["dados_nao_confiaveis"]
        assert "intranet.local" not in data["excerpt"]
        assert "10.0.0.1" not in data["excerpt"]
        assert "pessoal" not in data["excerpt"]
        assert len(data["excerpt"]) <= 1500
        return model_response({"suggested_type": "tecnico", "ai_summary": "Material de programação."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await GeminiClient(http, SecretStr(FAKE_KEY), MODEL).suggest(
            metadata("Texto https://intranet.local/page?token=secret 10.0.0.1 pessoal@example.org " + "a " * 900)
        )
    assert result.suggested_type == "tecnico"


async def test_gemini_is_not_called_if_excerpt_contains_credentials():
    def unexpected_request(request):
        pytest.fail("Uma página com credenciais no texto não pode ser enviada.")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected_request)) as http:
        with pytest.raises(GeminiError, match="sensitive_content"):
            await GeminiClient(http, SecretStr(FAKE_KEY), MODEL).suggest(
                metadata("Exemplo: password=segredo-aparente")
            )


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(429), "quota_exhausted"),
        (model_response({"suggested_type": "invalido", "ai_summary": "Descrição."}), "invalid_response"),
        (model_response({"suggested_type": "outro", "ai_summary": " "}), "invalid_response"),
        (model_response({"suggested_type": "outro", "ai_summary": "Veja https://example.org/."}), "invalid_response"),
        (httpx.Response(200, json={"candidates": []}), "invalid_response"),
    ],
)
async def test_gemini_returns_safe_errors_for_quota_or_invalid_output(response, error):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as http:
        with pytest.raises(GeminiError, match=error):
            await GeminiClient(http, SecretStr(FAKE_KEY), MODEL).suggest(metadata())


@pytest.mark.parametrize(
    ("configured", "eligible", "failure", "ai_error"),
    [
        (False, True, None, "not_configured"),
        (True, False, None, "url_has_query"),
        (True, True, GeminiError("quota_exhausted"), "quota_exhausted"),
        (True, True, GeminiError("invalid_response"), "invalid_response"),
    ],
)
async def test_worker_saves_metadata_even_when_gemini_cannot_suggest(configured, eligible, failure, ai_error):
    job = Job(uuid4(), "https://example.org/", 1, datetime.now(timezone.utc))
    queue = AsyncMock()
    queue.claim.return_value = job
    scraper = AsyncMock()
    scraper.fetch.return_value = Page(metadata(), eligible)
    gemini = AsyncMock() if configured else None
    if gemini is not None:
        gemini.model = MODEL
        gemini.suggest.side_effect = failure
    worker = EnrichmentWorker(queue, scraper, gemini=gemini, gemini_requested=True)
    assert await worker.process_one()
    finished_job, outcome = queue.complete.await_args.args
    assert finished_job == job
    assert (outcome.title, outcome.description) == ("Título", "Descrição")
    assert outcome.ai_error == ai_error
    assert outcome.suggested_type is None
    if configured and not eligible:
        gemini.suggest.assert_not_awaited()


async def test_worker_records_scraper_failure_without_invoking_gemini():
    job = Job(uuid4(), "https://example.org/", 1, datetime.now(timezone.utc))
    queue = AsyncMock()
    queue.claim.return_value = job
    scraper = AsyncMock()
    scraper.fetch.side_effect = ScrapeError("http_429", retryable=True, retry_after=60)
    gemini = AsyncMock()
    assert await EnrichmentWorker(queue, scraper, gemini=gemini).process_one()
    queue.fail.assert_awaited_once_with(job, code="http_429", retryable=True, retry_after=60)
    queue.complete.assert_not_awaited()
    gemini.suggest.assert_not_awaited()
