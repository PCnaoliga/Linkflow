from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from asyncpg import PostgresError
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import ObsidianSettings
from app.schemas import EnrichmentStatus, LinkCreate, LinkRead, ObsidianExportResult
from app.services.links import capture_link, get_link, list_links
from app.services.obsidian import ObsidianUnavailable, ObsidianWriteError, export_link_to_obsidian
from app.services.urls import InvalidLinkURL


router = APIRouter(prefix="/links", tags=["links"])


async def get_engine(request: Request) -> AsyncEngine:
    return request.app.state.engine


DatabaseEngine = Annotated[AsyncEngine, Depends(get_engine)]


@contextmanager
def handle_unavailable_database() -> Iterator[None]:
    try:
        yield
    except (DBAPIError, PostgresError, OSError, PoolTimeout) as error:
        if isinstance(error, DBAPIError) and not (
            error.connection_invalidated or isinstance(error, OperationalError)
        ):
            raise
        raise HTTPException(status_code=503, detail="Banco indisponível.") from error


@router.post(
    "",
    status_code=201,
    responses={
        200: {"model": LinkRead, "description": "Link já cadastrado."},
        503: {"description": "Banco indisponível."},
    },
)
async def post_link(payload: LinkCreate, response: Response, engine: DatabaseEngine) -> LinkRead:
    try:
        with handle_unavailable_database():
            result = await capture_link(engine, payload.url)
    except InvalidLinkURL as error:
        raise HTTPException(
            status_code=422,
            detail=[{"loc": ["body", "url"], "msg": str(error), "type": "value_error"}],
        ) from error

    if not result.created:
        response.status_code = 200
    return result.link


@router.get("", responses={503: {"description": "Banco indisponível."}})
async def get_links(
    engine: DatabaseEngine,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    enrichment_status: Annotated[EnrichmentStatus | None, Query()] = None,
) -> list[LinkRead]:
    with handle_unavailable_database():
        return await list_links(engine, limit=limit, offset=offset, enrichment_status=enrichment_status)


@router.post(
    "/{link_id}/export-obsidian",
    status_code=201,
    responses={
        200: {"model": ObsidianExportResult, "description": "Nota já existente, preservada."},
        404: {"description": "Link não encontrado."},
        500: {"description": "Não foi possível gravar a nota com segurança."},
        503: {"description": "Banco ou cofre indisponível."},
    },
)
async def post_export_obsidian(
    link_id: UUID, response: Response, engine: DatabaseEngine
) -> ObsidianExportResult:
    with handle_unavailable_database():
        link = await get_link(engine, link_id)
    if link is None:
        raise HTTPException(status_code=404, detail="Link não encontrado.")

    try:
        result = await run_in_threadpool(
            export_link_to_obsidian, link, ObsidianSettings().obsidian_vault_path
        )
    except ObsidianUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ObsidianWriteError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
    if not result.exported:
        response.status_code = 200
    return result
