import pytest

from app.bot.messages import select_link_message


CHAT_ID = -1001234567890


def select(message, *, topic_id=1):
    return select_link_message({"message": message}, chat_id=CHAT_ID, topic_id=topic_id)


@pytest.fixture
def message():
    return {
        "chat": {"id": CHAT_ID},
        "from": {"is_bot": False},
        "message_id": 40,
        "text": "https://example.com/one",
    }


@pytest.mark.parametrize("thread_id", [None, 1])
def test_accepts_general_with_or_without_thread(message, thread_id):
    if thread_id is not None:
        message["message_thread_id"] = thread_id
    result = select(message)
    assert result.urls == ("https://example.com/one",)
    assert result.thread_id == thread_id
    assert result.message_id == 40


@pytest.mark.parametrize(
    "override",
    [
        {"chat": {"id": -1000000000000}},
        {"message_thread_id": 22},
        {"message_thread_id": True},
        {"is_topic_message": True},
        {"from": {"is_bot": True}},
        {"forum_topic_reopened": {}},
        {"text": "Bom dia!"},
        {"text": "ftp://example.com"},
        {"text": "https://user:secret@example.com https://example.com:99999"},
    ],
)
def test_ignores_disallowed_messages(message, override):
    assert select(message | override) is None


@pytest.mark.parametrize("key", ["edited_message", "channel_post"])
def test_accepts_only_new_messages(message, key):
    assert select_link_message({key: message}, chat_id=CHAT_ID, topic_id=1) is None


def test_general_is_not_accepted_for_a_different_configured_topic(message):
    assert select(message, topic_id=22) is None
    assert select(message | {"message_thread_id": 22}, topic_id=22) is not None


def test_extracts_text_and_caption_urls_in_order(message):
    message["text"] = "Leia (https://example.com/plain), depois HTTP://example.com/second."
    prefix = "🧪 Acesse "
    visible_url = "https://example.com/caption?id=1#parte"
    label = "e doc"
    message["caption"] = f"{prefix}{visible_url} {label}"
    message["caption_entities"] = [
        {
            "type": "text_link",
            "offset": len(f"{prefix}{visible_url} ".encode("utf-16-le")) // 2,
            "length": len(label),
            "url": "https://example.com/hidden",
        },
        {
            "type": "url",
            "offset": len(prefix.encode("utf-16-le")) // 2,
            "length": len(visible_url),
        },
    ]
    assert select(message).urls == (
        "https://example.com/plain",
        "HTTP://example.com/second",
        visible_url,
        "https://example.com/hidden",
    )


def test_text_link_uses_its_target_not_the_visible_label(message):
    message["entities"] = [
        {
            "type": "text_link",
            "offset": 0,
            "length": len(message["text"]),
            "url": "https://example.com/target",
        }
    ]
    assert select(message).urls == ("https://example.com/target",)
