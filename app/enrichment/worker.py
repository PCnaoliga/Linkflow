import asyncio
import logging
from time import monotonic
from uuid import UUID

from asyncpg import PostgresError
from sqlalchemy.exc import SQLAlchemyError

from app.enrichment.gemini import GeminiClient, GeminiError
from app.enrichment.queue import EnrichmentQueue, Job, Outcome
from app.enrichment.scraper import Page, ScrapeError, Scraper


logger = logging.getLogger(__name__)
DATABASE_ERRORS = (SQLAlchemyError, PostgresError, OSError, TimeoutError)


class EnrichmentWorker:
    def __init__(
        self, queue: EnrichmentQueue, scraper: Scraper, *, gemini: GeminiClient | None = None,
        gemini_requested: bool = False,
    ) -> None:
        self.queue = queue
        self.scraper = scraper
        self.gemini = gemini
        self.gemini_requested = gemini_requested

    async def recover(self) -> None:
        recovered = await self.queue.recover_stale()
        if recovered:
            logger.info("event=enrichment_recovered count=%d", recovered)

    async def process_one(self, link_id: UUID | None = None) -> bool:
        job = await self.queue.claim(link_id)
        if job is None:
            return False
        await self._process(job)
        return True

    async def _outcome(self, page: Page) -> Outcome:
        metadata = page.metadata
        values = (metadata.title, metadata.description)
        if self.gemini is None:
            return Outcome(*values, ai_error="not_configured" if self.gemini_requested else None)
        if not page.ai_eligible:
            return Outcome(*values, ai_error="url_has_query")
        try:
            suggestion = await self.gemini.suggest(metadata)
        except GeminiError as error:
            return Outcome(*values, ai_model=self.gemini.model, ai_error=str(error))
        return Outcome(
            *values, suggested_type=suggestion.suggested_type, ai_summary=suggestion.ai_summary,
            ai_model=self.gemini.model,
        )

    async def _process(self, job: Job) -> None:
        try:
            page = await self.scraper.fetch(job.url)
        except ScrapeError as error:
            if await self.queue.fail(
                job, code=error.code, retryable=error.retryable, retry_after=error.retry_after
            ):
                logger.info(
                    "event=enrichment_failed link_id=%s attempt=%d error=%s",
                    job.id, job.attempt, error.code,
                )
        else:
            outcome = await self._outcome(page)
            if await self.queue.complete(job, outcome):
                logger.info(
                    "event=enrichment_completed link_id=%s ai_error=%s",
                    job.id, outcome.ai_error or "none",
                )

    async def run(self) -> None:
        recover_at = 0.0
        while True:
            try:
                if monotonic() >= recover_at:
                    await self.recover()
                    recover_at = monotonic() + 60
                if not await self.process_one():
                    await asyncio.sleep(3)
            except DATABASE_ERRORS as error:
                logger.warning("event=enrichment_database_error error=%s", type(error).__name__)
                await asyncio.sleep(3)
