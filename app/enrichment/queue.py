from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import Interval, case, func, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.models import Link
from app.schemas import LinkType


MAX_ATTEMPTS = 3
STALE_AFTER = timedelta(minutes=8)
FIRST_RETRY_SECONDS = 30
MAX_RETRY_SECONDS = 900
links = Link.__table__


@dataclass(frozen=True)
class Job:
    id: UUID
    url: str
    attempt: int
    started_at: datetime


@dataclass(frozen=True)
class Outcome:
    title: str | None
    description: str | None
    suggested_type: LinkType | None = None
    ai_summary: str | None = None
    ai_model: str | None = None
    ai_error: str | None = None


class EnrichmentQueue:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def recover_stale(self) -> int:
        attempts_left = links.c.enrichment_attempts < MAX_ATTEMPTS
        statement = (
            update(links)
            .where(
                links.c.enrichment_status == "processing",
                or_(
                    links.c.enrichment_started_at.is_(None),
                    links.c.enrichment_started_at <= func.now() - literal(STALE_AFTER, Interval()),
                ),
            )
            .values(
                enrichment_status=case((attempts_left, "failed_retryable"), else_="failed_permanent"),
                enrichment_error=case(
                    (attempts_left, "processing_expired"), else_="retry_exhausted:processing_expired"
                ),
                enrichment_started_at=None,
                enrichment_next_attempt_at=case((attempts_left, func.now()), else_=None),
            )
        )
        async with self.engine.begin() as connection:
            return (await connection.execute(statement)).rowcount

    async def claim(self, link_id: UUID | None = None) -> Job | None:
        eligible = (
            (links.c.enrichment_status == "pending")
            | (
                (links.c.enrichment_status == "failed_retryable")
                & (links.c.enrichment_next_attempt_at <= func.now())
            )
        )
        pick = (
            select(links.c.id)
            .where(eligible, links.c.enrichment_attempts < MAX_ATTEMPTS)
            .order_by(
                func.coalesce(links.c.enrichment_next_attempt_at, links.c.created_at), links.c.id
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if link_id is not None:
            pick = pick.where(links.c.id == link_id)
        statement = (
            update(links)
            .where(links.c.id == pick.scalar_subquery())
            .values(
                enrichment_status="processing",
                enrichment_attempts=links.c.enrichment_attempts + 1,
                enrichment_started_at=func.clock_timestamp(),
                enrichment_next_attempt_at=None,
                enrichment_error=None,
            )
            .returning(
                links.c.id, links.c.url, links.c.enrichment_attempts, links.c.enrichment_started_at
            )
        )
        async with self.engine.begin() as connection:
            row = (await connection.execute(statement)).one_or_none()
            if row is None:
                return None
            return Job(row.id, row.url, row.enrichment_attempts, row.enrichment_started_at)

    async def enqueue(self, link_id: UUID) -> bool:
        statement = (
            update(links)
            .where(links.c.id == link_id, links.c.enrichment_status != "processing")
            .values(
                enrichment_status="pending",
                enrichment_attempts=0,
                enrichment_started_at=None,
                enrichment_next_attempt_at=None,
                enrichment_error=None,
            )
        )
        async with self.engine.begin() as connection:
            return (await connection.execute(statement)).rowcount == 1

    def _job_update(self, job: Job):
        # Um processo atrasado não pode sobrescrever uma reserva recuperada por outro worker.
        return update(links).where(
            links.c.id == job.id,
            links.c.enrichment_status == "processing",
            links.c.enrichment_started_at == job.started_at,
            links.c.enrichment_attempts == job.attempt,
        )

    async def complete(self, job: Job, outcome: Outcome) -> bool:
        statement = self._job_update(job).values(
            title=outcome.title,
            description=outcome.description,
            suggested_type=outcome.suggested_type,
            ai_summary=outcome.ai_summary,
            ai_model=outcome.ai_model,
            ai_error=outcome.ai_error,
            enriched_at=func.now(),
            enrichment_status="completed",
            enrichment_started_at=None,
            enrichment_next_attempt_at=None,
            enrichment_error=None,
        )
        async with self.engine.begin() as connection:
            return (await connection.execute(statement)).rowcount == 1

    async def fail(
        self, job: Job, *, code: str, retryable: bool, retry_after: int | None = None
    ) -> bool:
        will_retry = retryable and job.attempt < MAX_ATTEMPTS
        next_attempt = None
        if will_retry:
            backoff = FIRST_RETRY_SECONDS * 2 ** (job.attempt - 1)
            delay = min(MAX_RETRY_SECONDS, max(backoff, retry_after or 0))
            next_attempt = func.now() + literal(timedelta(seconds=delay), Interval())
        elif retryable:
            code = f"retry_exhausted:{code}"

        statement = self._job_update(job).values(
            enrichment_status="failed_retryable" if will_retry else "failed_permanent",
            enrichment_error=code,
            enrichment_started_at=None,
            enrichment_next_attempt_at=next_attempt,
        )
        async with self.engine.begin() as connection:
            return (await connection.execute(statement)).rowcount == 1
