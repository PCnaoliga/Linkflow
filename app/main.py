import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from asyncpg import PostgresError
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.links import router as links_router
from app.config import Settings
from app.database import create_database_engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    engine = create_database_engine(Settings())
    app.state.engine = engine
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(title="LinkFlow", lifespan=lifespan)
app.include_router(links_router)


@app.get("/health", responses={503: {"description": "Banco indisponível"}})
async def health(request: Request) -> JSONResponse:
    try:
        async with asyncio.timeout(3):
            async with request.app.state.engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
    except (SQLAlchemyError, PostgresError, OSError, TimeoutError):
        return JSONResponse(
            {"status": "unavailable", "database": "unavailable"}, status_code=503
        )

    return JSONResponse({"status": "ok", "database": "available"})
