from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.models import Link
from app.schemas import EnrichmentStatus, LinkRead, TriageStatus
from app.services.classifier import classify_link
from app.services.urls import normalize_url


links = Link.__table__


@dataclass(frozen=True)
class CaptureResult:
    link: LinkRead
    created: bool


@dataclass(frozen=True)
class StatusResult:
    link: LinkRead
    changed: bool


async def capture_link(engine: AsyncEngine, url: str) -> CaptureResult:
    normalized = normalize_url(url)
    statement = (
        insert(links)
        .values(
            url=normalized.url,
            domain=normalized.domain,
            link_type=classify_link(normalized.url),
            enrichment_status="pending",
        )
        .on_conflict_do_nothing(index_elements=[links.c.url])
        .returning(links)
    )

    async with engine.begin() as connection:
        row = (await connection.execute(statement)).mappings().one_or_none()
        created = row is not None
        if row is None:
            # Em READ COMMITTED, esta nova consulta já enxerga o INSERT concorrente.
            existing = await connection.execute(select(links).where(links.c.url == normalized.url))
            row = existing.mappings().one()
        link = LinkRead.model_validate(row)

    return CaptureResult(link=link, created=created)


async def set_link_status(
    engine: AsyncEngine, link_id: UUID, status: TriageStatus
) -> StatusResult | None:
    statement = (
        update(links)
        .where(links.c.id == link_id, links.c.status != status)
        .values(status=status, updated_at=func.now())
        .returning(links)
    )
    async with engine.begin() as connection:
        row = (await connection.execute(statement)).mappings().one_or_none()
        changed = row is not None
        if row is None:
            existing = await connection.execute(select(links).where(links.c.id == link_id))
            row = existing.mappings().one_or_none()
        if row is None:
            return None
        return StatusResult(link=LinkRead.model_validate(row), changed=changed)


async def get_link(engine: AsyncEngine, link_id: UUID) -> LinkRead | None:
    async with engine.connect() as connection:
        result = await connection.execute(select(links).where(links.c.id == link_id))
        row = result.mappings().one_or_none()
        return LinkRead.model_validate(row) if row is not None else None


async def list_links(
    engine: AsyncEngine, *, limit: int, offset: int, enrichment_status: EnrichmentStatus | None = None
) -> list[LinkRead]:
    statement = (
        select(links)
        .order_by(links.c.created_at.desc(), links.c.id.desc())
        .limit(limit)
        .offset(offset)
    )
    if enrichment_status is not None:
        statement = statement.where(links.c.enrichment_status == enrichment_status)
    async with engine.connect() as connection:
        result = await connection.execute(statement)
        return [LinkRead.model_validate(row) for row in result.mappings()]
