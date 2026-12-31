import logging
from typing import Any

import httpx
from pydantic import SecretStr

from app.bot.cards import Keyboard


POLL_TIMEOUT = 30


def silence_http_logging() -> None:
    # A Bot API inclui o token no caminho da requisição.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)


class TelegramError(RuntimeError):
    def __init__(
        self, method: str, code: int | None = None, retry_after: int | None = None
    ) -> None:
        self.code = code
        self.retry_after = retry_after
        super().__init__(f"{method} falhou (código {code if code is not None else 'indisponível'}).")


class TelegramClient:
    def __init__(self, http: httpx.AsyncClient, token: SecretStr) -> None:
        self._http = http
        self._token = token

    async def _request(self, method: str, payload: dict[str, Any], timeout: float) -> Any:
        try:
            response = await self._http.post(
                f"https://api.telegram.org/bot{self._token.get_secret_value()}/{method}",
                json=payload,
                timeout=timeout,
                follow_redirects=False,
            )
        except httpx.HTTPError:
            raise TelegramError(method) from None

        try:
            data = response.json()
        except ValueError:
            raise TelegramError(method, response.status_code) from None

        if not isinstance(data, dict):
            raise TelegramError(method, response.status_code)
        if response.is_success and data.get("ok") is True and "result" in data:
            return data["result"]

        code = data.get("error_code")
        parameters = data.get("parameters")
        retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
        description = data.get("description")
        if (
            method == "editMessageText"
            and (code == 400 or response.status_code == 400)
            and isinstance(description, str)
            and "message is not modified" in description.lower()
        ):
            return None
        raise TelegramError(
            method,
            code if type(code) is int else response.status_code,
            retry_after if type(retry_after) is int and retry_after > 0 else None,
        )

    async def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": POLL_TIMEOUT,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset
        updates = await self._request("getUpdates", payload, timeout=POLL_TIMEOUT + 10)
        if not isinstance(updates, list) or any(
            not isinstance(update, dict)
            or type(update.get("update_id")) is not int
            or update["update_id"] < 0
            for update in updates
        ):
            raise TelegramError("getUpdates")
        return updates

    async def send_card(
        self,
        *,
        chat_id: int,
        thread_id: int | None,
        text: str,
        keyboard: Keyboard,
        reply_to: int | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "reply_markup": keyboard,
            "link_preview_options": {"is_disabled": True},
        }
        if reply_to is not None:
            payload["reply_parameters"] = {
                "message_id": reply_to,
                "allow_sending_without_reply": True,
            }
        # O General é o destino padrão; não envie 1 como thread de destino.
        if thread_id not in (None, 1):
            payload["message_thread_id"] = thread_id
        await self._request("sendMessage", payload, timeout=10)

    async def answer_callback(self, query_id: str, text: str) -> None:
        await self._request(
            "answerCallbackQuery", {"callback_query_id": query_id, "text": text}, timeout=10
        )

    async def edit_card(
        self, *, chat_id: int, message_id: int, text: str, keyboard: Keyboard
    ) -> None:
        await self._request(
            "editMessageText",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "reply_markup": keyboard,
                "link_preview_options": {"is_disabled": True},
            },
            timeout=10,
        )
