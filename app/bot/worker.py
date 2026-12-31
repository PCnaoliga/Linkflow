import asyncio
import logging

from asyncpg import PostgresError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.bot.messages import select_link_message
from app.bot.telegram import TelegramClient, TelegramError
from app.services.links import capture_link


logger = logging.getLogger(__name__)
RETRY_DELAY = 3


class TelegramWorker:
    def __init__(
        self, telegram: TelegramClient, engine: AsyncEngine, *, chat_id: int, topic_id: int
    ) -> None:
        self.telegram = telegram
        self.engine = engine
        self.chat_id = chat_id
        self.topic_id = topic_id
        self.offset: int | None = None

    async def poll_once(self) -> bool:
        updates = await self.telegram.get_updates(self.offset)
        for update in sorted(updates, key=lambda item: item["update_id"]):
            update_id = update["update_id"]
            if self.offset is not None and update_id < self.offset:
                continue
            message = select_link_message(update, chat_id=self.chat_id, topic_id=self.topic_id)
            if message is not None:
                statuses = []
                try:
                    for url in message.urls:
                        async with asyncio.timeout(10):
                            result = await capture_link(self.engine, url)
                        statuses.append("salvo" if result.created else "já cadastrado")
                except (SQLAlchemyError, PostgresError, OSError, TimeoutError) as error:
                    logger.warning(
                        "Gravação falhou no update %d (%s); update continua pendente.",
                        update_id,
                        type(error).__name__,
                    )
                    return False

                text = statuses[0]
                if len(statuses) > 1:
                    text = (
                        f"salvo: {statuses.count('salvo')}; "
                        f"já cadastrado: {statuses.count('já cadastrado')}"
                    )
                try:
                    await self.telegram.reply(
                        chat_id=self.chat_id,
                        message_id=message.message_id,
                        thread_id=message.thread_id,
                        text=text,
                    )
                except TelegramError as error:
                    logger.warning(
                        "Update %d gravado; confirmação não enviada: %s", update_id, error
                    )

            # O Telegram confirma os updates no próximo getUpdates com este offset.
            self.offset = update_id + 1
        return True

    async def run(self) -> None:
        while True:
            try:
                completed = await self.poll_once()
            except TelegramError as error:
                if error.code in {401, 404, 409}:
                    raise
                logger.warning("Leitura do Telegram falhou: %s", error)
                await asyncio.sleep(max(RETRY_DELAY, error.retry_after or 0))
            else:
                if not completed:
                    await asyncio.sleep(RETRY_DELAY)
