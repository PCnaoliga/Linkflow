import json

import httpx
import pytest
from pydantic import SecretStr

from app.bot.telegram import TelegramClient, TelegramError


TOKEN = SecretStr("123456789:" + "x" * 35)
KEYBOARD = {"inline_keyboard": [[{"text": "📌 Para ler", "callback_data": "st:para_ler:id"}]]}
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_get_updates_sends_30_second_poll_and_explicit_offset():
    requests = []

    def respond(request):
        assert request.url.path.endswith("/getUpdates")
        assert request.extensions["timeout"]["read"] > 30
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": [{"update_id": 50}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = TelegramClient(http, TOKEN)
        assert await client.get_updates(None) == [{"update_id": 50}]
        assert await client.get_updates(51) == [{"update_id": 50}]

    assert requests == [
        {"timeout": 30, "allowed_updates": ["message", "callback_query"]},
        {"timeout": 30, "allowed_updates": ["message", "callback_query"], "offset": 51},
    ]


@pytest.mark.parametrize("thread_id", [None, 1, 23])
async def test_reply_targets_original_message_and_omits_general_thread(thread_id):
    def respond(request):
        assert request.url.path.endswith("/sendMessage")
        payload = json.loads(request.content)
        assert payload["reply_parameters"] == {"message_id": 10, "allow_sending_without_reply": True}
        assert payload["chat_id"] == -1001234567890
        assert payload["text"] == "salvo"
        assert payload["reply_markup"] == KEYBOARD
        assert payload["link_preview_options"] == {"is_disabled": True}
        if thread_id in (None, 1):
            assert "message_thread_id" not in payload
        else:
            assert payload["message_thread_id"] == thread_id
        return httpx.Response(200, json={"ok": True, "result": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = TelegramClient(http, TOKEN)
        await client.send_card(
            chat_id=-1001234567890, reply_to=10, thread_id=thread_id, text="salvo", keyboard=KEYBOARD
        )


async def test_answers_callback_and_edits_card_including_not_modified():
    requests = []

    def respond(request):
        method = request.url.path.rsplit("/", 1)[-1]
        requests.append((method, json.loads(request.content)))
        if method == "editMessageText":
            return httpx.Response(
                400,
                json={"ok": False, "error_code": 400, "description": "Bad Request: message is not modified"},
            )
        return httpx.Response(200, json={"ok": True, "result": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = TelegramClient(http, TOKEN)
        await client.answer_callback("query-id", "Para ler")
        await client.edit_card(chat_id=-1001234567890, message_id=10, text="Para ler", keyboard=KEYBOARD)

    assert requests == [
        ("answerCallbackQuery", {"callback_query_id": "query-id", "text": "Para ler"}),
        ("editMessageText", {
            "chat_id": -1001234567890,
            "message_id": 10,
            "text": "Para ler",
            "reply_markup": KEYBOARD,
            "link_preview_options": {"is_disabled": True},
        }),
    ]


@pytest.mark.parametrize("failure", ["network", "api"])
async def test_telegram_errors_hide_request_url_and_response_description(failure):
    def respond(request):
        if failure == "network":
            raise httpx.ConnectError(str(request.url), request=request)
        return httpx.Response(
            429,
            json={
                "ok": False,
                "error_code": 429,
                "description": str(request.url),
                "parameters": {"retry_after": 5},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        with pytest.raises(TelegramError) as captured:
            await TelegramClient(http, TOKEN).get_updates(None)
    assert TOKEN.get_secret_value() not in str(captured.value)
    assert captured.value.__suppress_context__ or captured.value.__context__ is None
    assert captured.value.retry_after == (5 if failure == "api" else None)
