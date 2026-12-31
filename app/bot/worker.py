import asyncio
import logging
from collections.abc import Mapping

from asyncpg import PostgresError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.bot.cards import TriageCallback, format_card, select_callback, status_label, triage_keyboard
from app.bot.messages import LinkMessage, select_link_message
from app.bot.telegram import TelegramClient, TelegramError
from app.schemas import LinkType
from app.services.links import CaptureResult, capture_link, set_link_status


logger = logging.getLogger(__name__)
RETRY_DELAY = 3
_DATABASE_ERRORS = (SQLAlchemyError, PostgresError, OSError, TimeoutError)


class TelegramWorker:
    def __init__(
        self,
        telegram: TelegramClient,
        engine: AsyncEngine,
        *,
        chat_id: int,
        topic_id: int,
        routes: Mapping[LinkType, int] | None = None,
    ) -> None:
        self.telegram = telegram
        self.engine = engine
        self.chat_id = chat_id
        self.topic_id = topic_id
        self.routes = dict(routes or {})
        self.offset: int | None = None

    async def _send_capture(self, message: LinkMessage, result: CaptureResult) -> None:
        link = result.link
        destination = self.routes.get(link.link_type, self.topic_id)
        in_inbox = destination == self.topic_id
        text = format_card(link, "salvo" if result.created else "já cadastrado")
        keyboard = triage_keyboard(link)
        try:
            await self.telegram.send_card(
                chat_id=self.chat_id,
                thread_id=message.thread_id if in_inbox else destination,
                text=text,
                keyboard=keyboard,
                reply_to=message.message_id if in_inbox else None,
            )
        except TelegramError as error:
            logger.warning(
                "event=telegram_error action=send_card link_id=%s topic_id=%s "
                "confirmação não enviada: %s",
                link.id, destination, error,
            )
        else:
            logger.info("event=card_sent link_id=%s topic_id=%s", link.id, destination)

    async def _handle_message(self, update_id: int, message: LinkMessage) -> bool:
        results = []
        try:
            for url in message.urls:
                async with asyncio.timeout(10):
                    result = await capture_link(self.engine, url)
                results.append(result)
                logger.info(
                    "event=link_capture update_id=%s link_id=%s link_type=%s created=%s",
                    update_id, result.link.id, result.link.link_type, result.created,
                )
        except _DATABASE_ERRORS as error:
            logger.warning(
                "event=database_error action=capture update_id=%s error=%s update=pending",
                update_id, type(error).__name__,
            )
            return False

        for result in results:
            await self._send_capture(message, result)
        return True

    async def _answer_callback(self, callback: TriageCallback, text: str, update_id: int) -> None:
        try:
            await self.telegram.answer_callback(callback.query_id, text)
        except TelegramError as error:
            logger.warning(
                "event=telegram_error action=answer_callback update_id=%s error=%s",
                update_id, error,
            )

    async def _handle_callback(self, update_id: int, callback: TriageCallback) -> bool:
        if callback.action is None:
            await self._answer_callback(callback, "Ação inválida.", update_id)
            return True

        status, link_id = callback.action
        try:
            async with asyncio.timeout(10):
                result = await set_link_status(self.engine, link_id, status)
        except _DATABASE_ERRORS as error:
            logger.warning(
                "event=database_error action=set_status update_id=%s error=%s update=pending",
                update_id, type(error).__name__,
            )
            return False
        if result is None:
            await self._answer_callback(callback, "Link não encontrado.", update_id)
            return True

        link = result.link
        logger.info(
            "event=link_status update_id=%s link_id=%s status=%s changed=%s",
            update_id, link.id, link.status, result.changed,
        )
        await self._answer_callback(callback, status_label(link.status), update_id)
        try:
            await self.telegram.edit_card(
                chat_id=self.chat_id,
                message_id=callback.message_id,
                text=format_card(link),
                keyboard=triage_keyboard(link),
            )
        except TelegramError as error:
            logger.warning(
                "event=telegram_error action=edit_card update_id=%s link_id=%s error=%s",
                update_id, link.id, error,
            )
        return True

    async def poll_once(self) -> bool:
        updates = await self.telegram.get_updates(self.offset)
        for update in sorted(updates, key=lambda item: item["update_id"]):
            update_id = update["update_id"]
            if self.offset is not None and update_id < self.offset:
                continue
            if "callback_query" in update:
                callback = select_callback(update, chat_id=self.chat_id)
                if callback is not None and not await self._handle_callback(update_id, callback):
                    return False
            else:
                message = select_link_message(update, chat_id=self.chat_id, topic_id=self.topic_id)
                if message is not None and not await self._handle_message(update_id, message):
                    return False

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
                logger.warning("event=telegram_error action=poll error=%s", error)
                await asyncio.sleep(max(RETRY_DELAY, error.retry_after or 0))
            else:
                if not completed:
                    await asyncio.sleep(RETRY_DELAY)
