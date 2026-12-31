import logging
import re
from dataclasses import dataclass
from typing import Any

from app.services.urls import InvalidLinkURL, normalize_url


_HTTP_URL = re.compile(r"""(?<![\w./@+-])https?://[^\s<>"'`]+""", re.IGNORECASE)
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LinkMessage:
    message_id: int
    thread_id: int | None
    urls: tuple[str, ...]


def _trim_plain_url(url: str) -> str:
    url = url.rstrip(".,;!")
    pairs = {")": "(", "]": "[", "}": "{"}
    while url and url[-1] in pairs and url.count(url[-1]) > url.count(pairs[url[-1]]):
        url = url[:-1].rstrip(".,;!")
    return url


def _extract_urls(text: str, entities: Any) -> list[str]:
    try:
        encoded = text.encode("utf-16-le")
    except UnicodeEncodeError:
        return []

    spans = []
    candidates = []
    for entity in entities if isinstance(entities, list) else []:
        if not isinstance(entity, dict) or entity.get("type") not in ("url", "text_link"):
            continue
        start, length = entity.get("offset"), entity.get("length")
        if type(start) is not int or type(length) is not int or start < 0 or length < 1:
            continue
        end = start + length
        if end * 2 > len(encoded):
            continue
        try:
            visible = encoded[start * 2 : end * 2].decode("utf-16-le")
        except UnicodeDecodeError:
            continue
        spans.append((start, end))
        value = visible if entity["type"] == "url" else entity.get("url")
        if isinstance(value, str):
            candidates.append((start, value))

    for match in _HTTP_URL.finditer(text):
        value = match.group()
        start = len(text[: match.start()].encode("utf-16-le")) // 2
        end = start + len(value.encode("utf-16-le")) // 2
        if not any(start < span_end and span_start < end for span_start, span_end in spans):
            candidates.append((start, _trim_plain_url(value)))

    urls = []
    for _, value in sorted(candidates, key=lambda candidate: candidate[0]):
        try:
            normalize_url(value)
        except InvalidLinkURL:
            continue
        urls.append(value)
    return urls


def select_link_message(
    update: dict[str, Any], *, chat_id: int, topic_id: int
) -> LinkMessage | None:
    message = update.get("message")
    if not isinstance(message, dict) or "forum_topic_reopened" in message:
        return None
    sender = message.get("from")
    if isinstance(sender, dict) and sender.get("is_bot") is True:
        return None
    chat = message.get("chat")
    if not isinstance(chat, dict) or chat.get("id") != chat_id:
        return None

    thread_id = message.get("message_thread_id")
    if thread_id is None:
        in_inbox = topic_id == 1 and message.get("is_topic_message") is not True
    else:
        in_inbox = type(thread_id) is int and thread_id == topic_id
    if not in_inbox:
        update_id = update.get("update_id")
        if type(update_id) is int:
            logger.info(
                "event=message_ignored reason=outside_inbox update_id=%s topic_id=%s",
                update_id, thread_id if type(thread_id) is int else None,
            )
        return None

    message_id = message.get("message_id")
    if type(message_id) is not int or message_id < 1:
        return None
    urls = []
    for text_key, entity_key in (("text", "entities"), ("caption", "caption_entities")):
        text = message.get(text_key)
        if isinstance(text, str):
            urls.extend(_extract_urls(text, message.get(entity_key)))
    if not urls:
        return None
    return LinkMessage(message_id=message_id, thread_id=thread_id, urls=tuple(urls))
