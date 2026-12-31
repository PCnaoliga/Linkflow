from dataclasses import dataclass
from typing import Any, TypedDict
from uuid import UUID

from app.schemas import LinkRead, TriageStatus


_TYPE_LABELS = {"tecnico": "técnico"}
_STATUS_LABELS = {
    "inbox": "Inbox",
    "para_ler": "Para ler",
    "lendo": "Lendo",
    "lido": "Lido",
    "arquivado": "Arquivado",
    "descartado": "Descartado",
}


class Button(TypedDict):
    text: str
    callback_data: str


class Keyboard(TypedDict):
    inline_keyboard: list[list[Button]]


@dataclass(frozen=True)
class TriageCallback:
    query_id: str
    message_id: int
    action: tuple[TriageStatus, UUID] | None


def format_card(link: LinkRead, heading: str = "Link salvo") -> str:
    return (
        f"{heading}\n{link.url}\n"
        f"Tipo: {_TYPE_LABELS.get(link.link_type, link.link_type)}\n"
        f"Status: {status_label(link.status)}"
    )


def status_label(status: str) -> str:
    return _STATUS_LABELS.get(status, status)


def triage_keyboard(link: LinkRead) -> Keyboard:
    labels = [("para_ler", "📌 Para ler"), ("lido", "✅ Lido")]
    return {
        "inline_keyboard": [[
            {
                "text": f"{label} ✓" if link.status == status else label,
                "callback_data": f"st:{status}:{link.id}",
            }
            for status, label in labels
        ]]
    }


def _parse_action(data: Any) -> tuple[TriageStatus, UUID] | None:
    if not isinstance(data, str) or len(data) > 64 or data.count(":") != 2:
        return None
    prefix, status, value = data.split(":", 2)
    if prefix != "st" or status not in ("para_ler", "lido"):
        return None
    try:
        link_id = UUID(value)
    except ValueError:
        return None
    if str(link_id) != value.lower():
        return None
    return status, link_id


def select_callback(update: dict[str, Any], *, chat_id: int) -> TriageCallback | None:
    query = update.get("callback_query")
    if not isinstance(query, dict):
        return None
    sender = query.get("from")
    if not isinstance(sender, dict) or sender.get("is_bot") is not False:
        return None
    message = query.get("message")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat")
    if not isinstance(chat, dict) or chat.get("id") != chat_id:
        return None
    query_id, message_id = query.get("id"), message.get("message_id")
    if not isinstance(query_id, str) or not query_id or type(message_id) is not int or message_id < 1:
        return None
    return TriageCallback(query_id, message_id, _parse_action(query.get("data")))
