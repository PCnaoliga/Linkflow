import pytest

from app.bot.__main__ import WorkerAlreadyRunning, main, single_worker
from app.config import Settings, TelegramSettings


def test_worker_rejects_invalid_configuration_without_echoing_token(monkeypatch, caplog):
    invalid = "invalid-secret-for-testing"
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-password")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", invalid)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "")
    monkeypatch.setenv("TELEGRAM_INBOX_TOPIC_ID", "0")

    assert Settings().postgres_password.get_secret_value() == "test-password"
    assert main() == 2
    assert all(
        field in caplog.text
        for field in ("telegram_bot_token", "telegram_chat_id", "telegram_inbox_topic_id")
    )
    assert invalid not in caplog.text


def test_only_worker_loads_required_telegram_settings(monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-password")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:" + "x" * 35)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-1001234567890")
    monkeypatch.setenv("TELEGRAM_INBOX_TOPIC_ID", "1")
    monkeypatch.setenv("TELEGRAM_TOPIC_VAGAS_ID", "5")
    monkeypatch.setenv("TELEGRAM_TOPIC_TECNICO_ID", "")
    settings = TelegramSettings()
    assert settings.telegram_chat_id == -1001234567890
    assert settings.telegram_inbox_topic_id == 1
    assert settings.telegram_topic_vagas_id == 5
    assert settings.telegram_topic_tecnico_id is None
    assert settings.telegram_bot_token.get_secret_value() not in repr(settings)


def test_single_worker_rejects_second_lock_and_releases_on_exit(tmp_path):
    lock = tmp_path / "linkflow" / "telegram.lock"
    with single_worker(lock):
        with pytest.raises(WorkerAlreadyRunning), single_worker(lock):
            pytest.fail("Uma segunda instância adquiriu o lock.")
    with single_worker(lock):
        assert lock.is_file()
