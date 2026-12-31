import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, call
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.bot.telegram import TelegramClient, TelegramError
from app.bot.worker import TelegramWorker
from app.config import Settings
from app.database import create_database_engine
from app.models import Link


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
    capture.side_effect = [SimpleNamespace(created=True), SimpleNamespace(created=False)]
    assert await worker.poll_once()
    assert worker.offset == 14
    assert await worker.poll_once()
    assert telegram.get_updates.await_args_list == [call(None), call(14)]
    assert telegram.reply.await_args_list == [
        call(chat_id=CHAT_ID, message_id=111, thread_id=None, text="salvo"),
        call(chat_id=CHAT_ID, message_id=113, thread_id=None, text="já cadastrado"),
    ]
    assert capture.await_count == 2


async def test_partial_failure_keeps_update_pending_until_every_url_succeeds(fake_worker):
    worker, telegram, capture = fake_worker
    second = f"{URL}/second"
    batch = [update(21, f"{URL} {second}"), update(22, f"{URL}/later")]
    telegram.get_updates.side_effect = [[update(20, "sem URL"), *batch], batch]
    capture.side_effect = [
        SimpleNamespace(created=True),
        ConnectionRefusedError(),
        SimpleNamespace(created=False),
        SimpleNamespace(created=True),
        SimpleNamespace(created=True),
    ]
    assert not await worker.poll_once()
    assert worker.offset == 21
    telegram.reply.assert_not_awaited()

    assert await worker.poll_once()
    assert worker.offset == 23
    assert telegram.get_updates.await_args_list == [call(None), call(21)]
    assert [args.args[1] for args in capture.await_args_list] == [
        URL, second, URL, second, f"{URL}/later"
    ]
    assert telegram.reply.await_args_list[0].kwargs["text"] == "salvo: 1; já cadastrado: 1"


async def test_reply_failure_does_not_replay_a_committed_update(fake_worker, caplog):
    worker, telegram, capture = fake_worker
    telegram.get_updates.side_effect = [[update(30, URL)], []]
    telegram.reply.side_effect = TelegramError("sendMessage", 403)
    capture.return_value = SimpleNamespace(created=True)
    assert await worker.poll_once()
    assert worker.offset == 31
    assert await worker.poll_once()
    capture.assert_awaited_once()
    assert telegram.get_updates.await_args_list == [call(None), call(31)]
    assert "confirmação não enviada" in caplog.text
    assert URL not in caplog.text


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
            assert telegram.reply.await_args.kwargs["text"] == expected

        async with engine.connect() as connection:
            rows = await connection.execute(select(Link.id).where(Link.url == url))
            assert len(rows.all()) == 1
    finally:
        await engine.dispose()
