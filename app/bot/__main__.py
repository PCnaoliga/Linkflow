import asyncio
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import fcntl
import httpx
from pydantic import ValidationError

from app.bot.telegram import TelegramClient, TelegramError, silence_http_logging
from app.bot.worker import TelegramWorker
from app.config import TelegramSettings
from app.database import create_database_engine


logger = logging.getLogger(__name__)


class WorkerAlreadyRunning(RuntimeError):
    pass


@contextmanager
def single_worker(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock_path.open("a") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WorkerAlreadyRunning from None
        yield


async def run_worker(settings: TelegramSettings) -> None:
    engine = create_database_engine(settings)
    try:
        async with httpx.AsyncClient() as http:
            telegram = TelegramClient(http, settings.telegram_bot_token)
            worker = TelegramWorker(
                telegram,
                engine,
                chat_id=settings.telegram_chat_id,
                topic_id=settings.telegram_inbox_topic_id,
            )
            logger.info("Worker do Telegram iniciado.")
            await worker.run()
    finally:
        await engine.dispose()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    silence_http_logging()
    try:
        settings = TelegramSettings()
    except ValidationError as error:
        fields = ", ".join(
            str(issue["loc"][0])
            for issue in error.errors(include_input=False, include_context=False)
        )
        logger.error("Configuração ausente ou inválida no .env: %s.", fields)
        return 2

    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".cache")
    try:
        with single_worker(runtime / "linkflow" / "telegram.lock"):
            asyncio.run(run_worker(settings))
    except WorkerAlreadyRunning:
        logger.error("Já há um worker do LinkFlow em execução para este usuário.")
        return 1
    except TelegramError as error:
        if error.code == 409:
            logger.error("O bot já está em polling em outro processo ou tem um webhook ativo.")
        else:
            logger.error("O Telegram rejeitou o polling. Confira o token e a configuração.")
        return 1
    except OSError as error:
        logger.error("Não foi possível iniciar o worker (%s).", type(error).__name__)
        return 1
    except KeyboardInterrupt:
        logger.info("Worker do Telegram encerrado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
