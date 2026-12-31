import os
from datetime import datetime, timezone
from unittest.mock import AsyncMock, call
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.bot.telegram import TelegramClient, TelegramError
from app.bot.worker import TelegramWorker
from app.config import Settings
from app.database import create_database_engine
from app.models import Link
from app.schemas import LinkRead
from app.services.links import CaptureResult, StatusResult, capture_link


CHAT_ID = -1001234567890
URL = "https://example.com/link"
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def update(update_id, text, **fields):
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id + 100,
            "chat": {"id": CHAT_ID},
            "text": text,
            **fields,
        },
    }


def callback(update_id, data, *, chat_id=CHAT_ID, is_bot=False, include_message=True):
    payload = {"id": f"callback-{update_id}", "from": {"id": 10, "is_bot": is_bot}, "data": data}
    if include_message:
        payload["message"] = {"message_id": 70, "chat": {"id": chat_id}}
    return {"update_id": update_id, "callback_query": payload}


def link_record(*, link_type="outro", status="inbox"):
    now = datetime.now(timezone.utc)
    return LinkRead(
        id=uuid4(), url=URL, domain="example.com", link_type=link_type,
        status=status, created_at=now, updated_at=now,
    )


@pytest.fixture
def fake_worker(monkeypatch):
    telegram = AsyncMock(spec=TelegramClient)
    capture = AsyncMock()
    monkeypatch.setattr("app.bot.worker.capture_link", capture)
    worker = TelegramWorker(telegram, object(), chat_id=CHAT_ID, topic_id=1)
    return worker, telegram, capture


async def test_processes_in_order_and_advances_past_ignored_updates(fake_worker):
    worker, telegram, capture = fake_worker
    telegram.get_updates.side_effect = [
        [update(13, URL), update(12, URL, message_thread_id=2), update(11, URL)],
        [],
    ]
    link = link_record()
    capture.side_effect = [CaptureResult(link, True), CaptureResult(link, False)]
    assert await worker.poll_once()
    assert worker.offset == 14
    assert await worker.poll_once()
    assert telegram.get_updates.await_args_list == [call(None), call(14)]
    cards = [args.kwargs for args in telegram.send_card.await_args_list]
    assert [card["reply_to"] for card in cards] == [111, 113]
    assert [card["text"].splitlines()[0] for card in cards] == ["salvo", "já cadastrado"]
    assert all(card["thread_id"] is None and card["chat_id"] == CHAT_ID for card in cards)
    assert cards[0]["keyboard"]["inline_keyboard"][0][0]["callback_data"] == f"st:para_ler:{link.id}"
    assert capture.await_count == 2


async def test_partial_failure_keeps_update_pending_until_every_url_succeeds(fake_worker):
    worker, telegram, capture = fake_worker
    second = f"{URL}/second"
    link = link_record()
    batch = [update(21, f"{URL} {second}"), update(22, f"{URL}/later")]
    telegram.get_updates.side_effect = [[update(20, "sem URL"), *batch], batch]
    capture.side_effect = [
        CaptureResult(link, True),
        ConnectionRefusedError(),
        CaptureResult(link, False),
        CaptureResult(link, True),
        CaptureResult(link, True),
    ]
    assert not await worker.poll_once()
    assert worker.offset == 21
    telegram.send_card.assert_not_awaited()

    assert await worker.poll_once()
    assert worker.offset == 23
    assert telegram.get_updates.await_args_list == [call(None), call(21)]
    assert [args.args[1] for args in capture.await_args_list] == [
        URL, second, URL, second, f"{URL}/later"
    ]
    cards = [args.kwargs for args in telegram.send_card.await_args_list]
    assert [card["reply_to"] for card in cards] == [121, 121, 122]
    assert [card["text"].splitlines()[0] for card in cards] == ["já cadastrado", "salvo", "salvo"]


async def test_reply_failure_does_not_replay_a_committed_update(fake_worker, caplog):
    worker, telegram, capture = fake_worker
    telegram.get_updates.side_effect = [[update(30, URL)], []]
    telegram.send_card.side_effect = TelegramError("sendMessage", 403)
    capture.return_value = CaptureResult(link_record(), True)
    assert await worker.poll_once()
    assert worker.offset == 31
    assert await worker.poll_once()
    capture.assert_awaited_once()
    assert telegram.get_updates.await_args_list == [call(None), call(31)]
    assert "confirmação não enviada" in caplog.text
    assert URL not in caplog.text


@pytest.mark.parametrize(
    ("link_type", "configured", "thread_id", "reply_to"),
    [("vaga", {"vaga": 20}, 20, None), ("tecnico", {"vaga": 20}, None, 130),
     ("vaga", {"vaga": 1}, None, 130), ("outro", {"outro": 40}, 40, None)],
)
async def test_selects_configured_topic_or_falls_back_to_inbox(
    fake_worker, link_type, configured, thread_id, reply_to
):
    worker, telegram, capture = fake_worker
    worker.routes = configured
    telegram.get_updates.return_value = [update(30, URL)]
    capture.return_value = CaptureResult(link_record(link_type=link_type), True)
    assert await worker.poll_once()
    telegram.send_card.assert_awaited_once()
    args = telegram.send_card.await_args.kwargs
    assert args["thread_id"] == thread_id
    assert args["reply_to"] == reply_to
    assert "Tipo:" in args["text"]


async def test_triage_callback_updates_and_refreshes_card(fake_worker, monkeypatch):
    worker, telegram, capture = fake_worker
    link = link_record(status="para_ler")
    set_status = AsyncMock(return_value=StatusResult(link, changed=True))
    monkeypatch.setattr("app.bot.worker.set_link_status", set_status)
    telegram.get_updates.return_value = [callback(41, f"st:para_ler:{link.id}")]
    assert await worker.poll_once()
    assert worker.offset == 42
    capture.assert_not_awaited()
    set_status.assert_awaited_once_with(worker.engine, link.id, "para_ler")
    telegram.answer_callback.assert_awaited_once_with("callback-41", "Para ler")
    telegram.edit_card.assert_awaited_once()
    edited = telegram.edit_card.await_args.kwargs
    assert edited["message_id"] == 70
    assert "Status: Para ler" in edited["text"]
    assert edited["keyboard"]["inline_keyboard"][0][0]["text"] == "📌 Para ler ✓"


@pytest.mark.parametrize("fields", [{"chat_id": -1002}, {"is_bot": True}, {"include_message": False}])
async def test_ignores_callbacks_outside_authorized_group_or_from_bots(fake_worker, monkeypatch, fields):
    worker, telegram, _ = fake_worker
    set_status = AsyncMock()
    monkeypatch.setattr("app.bot.worker.set_link_status", set_status)
    telegram.get_updates.return_value = [callback(41, f"st:lido:{uuid4()}", **fields)]
    assert await worker.poll_once()
    assert worker.offset == 42
    set_status.assert_not_awaited()
    telegram.answer_callback.assert_not_awaited()
    telegram.edit_card.assert_not_awaited()


@pytest.mark.parametrize(
    ("data", "answer"),
    [("st:lido:invalid-uuid", "Ação inválida."), (f"st:lido:{uuid4()}", "Link não encontrado.")],
)
async def test_invalid_or_missing_link_callback_is_answered(fake_worker, monkeypatch, data, answer):
    worker, telegram, _ = fake_worker
    set_status = AsyncMock(return_value=None)
    monkeypatch.setattr("app.bot.worker.set_link_status", set_status)
    telegram.get_updates.return_value = [callback(41, data)]
    assert await worker.poll_once()
    assert set_status.await_count == (1 if answer.startswith("Link") else 0)
    telegram.answer_callback.assert_awaited_once_with("callback-41", answer)
    telegram.edit_card.assert_not_awaited()


async def test_callback_database_failure_stays_pending_and_late_answer_does_not_block_edit(
    fake_worker, monkeypatch
):
    worker, telegram, _ = fake_worker
    link = link_record(status="lido")
    set_status = AsyncMock(side_effect=[ConnectionRefusedError(), StatusResult(link, True)])
    monkeypatch.setattr("app.bot.worker.set_link_status", set_status)
    telegram.get_updates.return_value = [callback(41, f"st:lido:{link.id}")]
    telegram.answer_callback.side_effect = TelegramError("answerCallbackQuery", 400)
    assert not await worker.poll_once()
    assert worker.offset is None
    telegram.answer_callback.assert_not_awaited()

    assert await worker.poll_once()
    assert worker.offset == 42
    telegram.edit_card.assert_awaited_once()
    assert "Status: Lido" in telegram.edit_card.await_args.kwargs["text"]


@pytest.mark.skipif(
    os.getenv("LINKFLOW_TEST_POSTGRES") != "1",
    reason="Requer PostgreSQL de teste. Veja o README.",
)
async def test_replayed_telegram_update_does_not_duplicate_links_in_postgres():
    settings = Settings()
    assert settings.postgres_db == "linkflow_test"
    engine = create_database_engine(settings)
    url = f"https://example.com/{uuid4().hex}"
    telegram = AsyncMock(spec=TelegramClient)
    telegram.get_updates.return_value = [update(40, url)]
    try:
        for expected in ("salvo", "já cadastrado"):
            worker = TelegramWorker(telegram, engine, chat_id=CHAT_ID, topic_id=1)
            assert await worker.poll_once()
            assert worker.offset == 41
            assert telegram.send_card.await_args.kwargs["text"].splitlines()[0] == expected

        async with engine.connect() as connection:
            rows = await connection.execute(select(Link.id).where(Link.url == url))
            assert len(rows.all()) == 1
    finally:
        await engine.dispose()


@pytest.mark.skipif(
    os.getenv("LINKFLOW_TEST_POSTGRES") != "1",
    reason="Requer PostgreSQL de teste. Veja o README.",
)
async def test_triage_persists_through_restart_and_repeated_click_in_postgres():
    settings = Settings()
    assert settings.postgres_db == "linkflow_test"
    url = f"https://github.com/{uuid4().hex}"
    engine = create_database_engine(settings)
    telegram = AsyncMock(spec=TelegramClient)
    try:
        original = (await capture_link(engine, url)).link
        assert original.link_type == "tecnico"
        telegram.get_updates.return_value = [callback(41, f"st:para_ler:{original.id}")]
        assert await TelegramWorker(telegram, engine, chat_id=CHAT_ID, topic_id=1).poll_once()
        saved = (await capture_link(engine, url)).link
        assert saved.status == "para_ler"
        assert saved.updated_at > original.updated_at
    finally:
        await engine.dispose()

    engine = create_database_engine(settings)
    try:
        worker = TelegramWorker(telegram, engine, chat_id=CHAT_ID, topic_id=1)
        telegram.get_updates.return_value = [callback(42, f"st:para_ler:{original.id}")]
        assert await worker.poll_once()
        assert (await capture_link(engine, url)).link == saved
        telegram.get_updates.return_value = [callback(43, f"st:lido:{original.id}")]
        assert await worker.poll_once()
        read = (await capture_link(engine, url)).link
        assert read.status == "lido"
        assert read.updated_at > saved.updated_at
    finally:
        await engine.dispose()
