import argparse
import asyncio
import logging
from uuid import UUID

import httpx
from pydantic import ValidationError

from app.config import EnrichmentSettings
from app.database import create_database_engine
from app.enrichment.gemini import GeminiClient
from app.enrichment.queue import EnrichmentQueue
from app.enrichment.scraper import Scraper
from app.enrichment.worker import DATABASE_ERRORS, EnrichmentWorker


logger = logging.getLogger(__name__)


async def execute(settings: EnrichmentSettings, mode: argparse.Namespace) -> int:
    engine = create_database_engine(settings)
    try:
        async with httpx.AsyncClient(trust_env=False) as http:
            gemini = None
            if settings.gemini_enabled and settings.gemini_api_key and settings.gemini_model:
                gemini = GeminiClient(http, settings.gemini_api_key, settings.gemini_model)
            queue = EnrichmentQueue(engine)
            worker = EnrichmentWorker(queue, Scraper(), gemini=gemini, gemini_requested=settings.gemini_enabled)
            if mode.run:
                await worker.run()
                return 0
            await worker.recover()
            if mode.link is not None and not await queue.enqueue(mode.link):
                logger.error("Link não encontrado ou já em processamento.")
                return 1
            if not await worker.process_one(mode.link):
                logger.info("Nenhum item disponível para processamento.")
            return 0
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Enriquecimento opcional de links do LinkFlow.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--link", type=UUID, help="Enfileira explicitamente um link e tenta processá-lo.")
    mode.add_argument("--once", action="store_true", help="Processa no máximo um item que já está na fila.")
    mode.add_argument("--run", action="store_true", help="Processa a fila continuamente.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for library in ("httpcore", "httpx"):
        logging.getLogger(library).setLevel(logging.CRITICAL + 1)
    try:
        settings = EnrichmentSettings()
    except ValidationError as error:
        fields = ", ".join(str(issue["loc"][0]) for issue in error.errors(include_input=False))
        logger.error("Configuração incompleta ou inválida: %s.", fields)
        return 2
    try:
        return asyncio.run(execute(settings, args))
    except DATABASE_ERRORS as error:
        logger.error("event=enrichment_database_error error=%s", type(error).__name__)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
