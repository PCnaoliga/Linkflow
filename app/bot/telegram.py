import logging
from typing import Any

import httpx
from pydantic import SecretStr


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
        raise TelegramError(
            method,
            code if type(code) is int else response.status_code,
            retry_after if type(retry_after) is int and retry_after > 0 else None,
        )

    async def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        payload = {"timeout": POLL_TIMEOUT, "allowed_updates": ["message"]}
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

    async def reply(
        self, *, chat_id: int, message_id: int, thread_id: int | None, text: str
    ) -> None:
        payload = {
            "chat_id": chat_id,
            "text": text,
            "reply_parameters": {"message_id": message_id},
        }
        # O General é o destino padrão; não envie 1 como thread de destino.
        if thread_id not in (None, 1):
            payload["message_thread_id"] = thread_id
        await self._request("sendMessage", payload, timeout=10)
