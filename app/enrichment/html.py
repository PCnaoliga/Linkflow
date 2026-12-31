import re
from dataclasses import dataclass
from email.message import Message
from html.parser import HTMLParser


_CHARSET = re.compile(rb"""<meta\b[^>]{0,512}\bcharset\s*=\s*["']?([a-z0-9_-]+)""", re.I)


def _clean(value: str, limit: int) -> str:
    return "".join(char for char in " ".join(value.split()) if char.isprintable())[:limit].strip()


@dataclass(frozen=True)
class Metadata:
    title: str | None
    description: str | None
    og_title: str | None
    og_description: str | None
    excerpt: str


class _Parser(HTMLParser):
    _HIDDEN = {"head", "script", "style", "template", "noscript", "svg"}

    def __init__(self) -> None:
        super().__init__()
        self.hidden: list[str] = []
        self.in_title = False
        self.title = ""
        self.excerpt = ""
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "body" and self.hidden == ["head"]:
            self.hidden.clear()
        elif tag in self._HIDDEN:
            self.hidden.append(tag)
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            attributes = dict(attrs)
            name = (attributes.get("property") or attributes.get("name") or "").lower().strip()
            if name in {"description", "og:title", "og:description"}:
                value = _clean(attributes.get("content") or "", 300 if name == "og:title" else 1000)
                if value:
                    self.meta.setdefault(name, value)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        elif self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()

    def handle_data(self, data: str) -> None:
        if self.in_title and len(self.title) < 300:
            self.title = _clean(f"{self.title} {_clean(data, 300)}", 300)
        elif not self.hidden and not self.in_title and len(self.excerpt) < 1500:
            self.excerpt = _clean(f"{self.excerpt} {_clean(data, 1500)}", 1500)


def extract_metadata(body: bytes, content_type: str) -> Metadata:
    header = Message()
    header["content-type"] = content_type
    match = _CHARSET.search(body[:4096])
    encoding = header.get_content_charset() or (match[1].decode("ascii") if match else "utf-8")
    try:
        html = body.decode(encoding)
    except (LookupError, UnicodeError):
        html = body.decode("utf-8", errors="replace")

    parser = _Parser()
    parser.feed(html)
    parser.close()
    return Metadata(
        title=parser.title or parser.meta.get("og:title"),
        description=parser.meta.get("description") or parser.meta.get("og:description"),
        og_title=parser.meta.get("og:title"),
        og_description=parser.meta.get("og:description"),
        excerpt=parser.excerpt,
    )
