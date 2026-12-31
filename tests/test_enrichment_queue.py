import asyncio
import os
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import Interval, func, insert, literal, select, update

from app.config import Settings
from app.database import create_database_engine
from app.enrichment.queue import EnrichmentQueue, Outcome
from app.models import Link
from app.services.links import capture_link, list_links, set_link_status


pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        os.getenv("LINKFLOW_TEST_POSTGRES") != "1",
        reason="Requer PostgreSQL de teste. Veja o README.",
    ),
]
links = Link.__table__


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def engine():
    settings = Settings()
    assert settings.postgres_db == "linkflow_test"
    engine = create_database_engine(settings)
    try:
        yield engine
    finally:
        await engine.dispose()


def unique_url():
    return f"https://github.com/{uuid4().hex}"


async def test_capture_enqueues_new_links_without_waiting_and_never_auto_enqueues_old_ones(engine):
    async with engine.begin() as connection:
        existing = unique_url()
        await connection.execute(insert(links).values(url=existing, domain="github.com"))
    old = await capture_link(engine, existing)
    assert not old.created and old.link.enrichment_status == "not_queued"

    result = await capture_link(engine, unique_url())
    assert result.created and result.link.enrichment_status == "pending"
    assert result.link.enrichment_attempts == 0 and result.link.title is None
    assert (await capture_link(engine, result.link.url)).link == result.link
    pending = await list_links(engine, limit=100, offset=0, enrichment_status="pending")
    assert pending[0].id == result.link.id
    assert all(link.enrichment_status == "pending" for link in pending)

    queue = EnrichmentQueue(engine)
    assert await queue.claim(old.link.id) is None
    assert await queue.enqueue(old.link.id)
    job = await queue.claim(old.link.id)
    assert job and job.attempt == 1
    assert not await queue.enqueue(old.link.id)


async def test_claim_skips_locked_rows_and_competing_workers_get_only_one_job(engine):
    link = (await capture_link(engine, unique_url())).link
    queue = EnrichmentQueue(engine)
    async with engine.begin() as connection:
        await connection.execute(select(links.c.id).where(links.c.id == link.id).with_for_update())
        async with asyncio.timeout(2):
            assert await queue.claim(link.id) is None
    claimed = await asyncio.gather(queue.claim(link.id), queue.claim(link.id))
    assert len([job for job in claimed if job is not None]) == 1


async def test_recovers_stale_items_and_blocks_late_completion_from_old_worker(engine):
    link = (await capture_link(engine, unique_url())).link
    queue = EnrichmentQueue(engine)
    old_job = await queue.claim(link.id)
    async with engine.begin() as connection:
        await connection.execute(
            update(links).where(links.c.id == link.id).values(
                enrichment_started_at=func.now() - literal(timedelta(minutes=9), Interval())
            )
        )
    assert await queue.recover_stale() >= 1
    restarted = EnrichmentQueue(engine)
    new_job = await restarted.claim(link.id)
    assert new_job and new_job.attempt == 2
    assert not await queue.complete(old_job, Outcome("Título antigo", None))
    assert await restarted.complete(new_job, Outcome("Título novo", "Descrição"))


async def test_retry_backoff_is_bounded_and_explicit_reprocess_resets_attempts(engine):
    link = (await capture_link(engine, unique_url())).link
    queue = EnrichmentQueue(engine)
    for attempt in (1, 2, 3):
        job = await queue.claim(link.id)
        assert job and job.attempt == attempt
        assert await queue.fail(job, code="http_503", retryable=True)
        assert await queue.claim(link.id) is None
        current = (await capture_link(engine, link.url)).link
        if attempt < 3:
            assert current.enrichment_status == "failed_retryable"
            assert current.enrichment_next_attempt_at is not None
            async with engine.begin() as connection:
                await connection.execute(
                    update(links).where(links.c.id == link.id).values(enrichment_next_attempt_at=func.now())
                )
        else:
            assert current.enrichment_status == "failed_permanent"
            assert current.enrichment_error == "retry_exhausted:http_503"
            assert current.enrichment_next_attempt_at is None
    assert await queue.enqueue(link.id)
    assert (await queue.claim(link.id)).attempt == 1


async def test_metadata_and_suggestion_do_not_change_triage_status_type_or_timestamp(engine):
    link = (await capture_link(engine, unique_url())).link
    read = (await set_link_status(engine, link.id, "lido")).link
    queue = EnrichmentQueue(engine)
    job = await queue.claim(link.id)
    assert await queue.complete(job, Outcome("Título", "Descrição", "livro", "Resumo", "gemini-test"))
    result = (await capture_link(engine, link.url)).link
    assert (result.status, result.link_type, result.updated_at) == ("lido", "tecnico", read.updated_at)
    assert (result.title, result.description, result.suggested_type) == ("Título", "Descrição", "livro")
    assert (result.ai_summary, result.ai_model, result.enrichment_status) == ("Resumo", "gemini-test", "completed")
    assert result.enriched_at is not None
