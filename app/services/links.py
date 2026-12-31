from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.models import Link
from app.schemas import LinkRead
from app.services.urls import normalize_url


links = Link.__table__


@dataclass(frozen=True)
class CaptureResult:
    link: LinkRead
    created: bool


async def capture_link(engine: AsyncEngine, url: str) -> CaptureResult:
    normalized = normalize_url(url)
    statement = (
        insert(links)
        .values(url=normalized.url, domain=normalized.domain)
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


async def list_links(engine: AsyncEngine, *, limit: int, offset: int) -> list[LinkRead]:
    statement = (
        select(links)
        .order_by(links.c.created_at.desc(), links.c.id.desc())
        .limit(limit)
        .offset(offset)
    )
    async with engine.connect() as connection:
        result = await connection.execute(statement)
        return [LinkRead.model_validate(row) for row in result.mappings()]
