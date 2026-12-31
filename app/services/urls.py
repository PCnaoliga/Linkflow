import re
from dataclasses import dataclass
from ipaddress import IPv6Address
from urllib.parse import unquote_plus, urlsplit

import idna

from app.schemas import MAX_URL_LENGTH


_INVALID_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")
_IPV6_AUTHORITY = re.compile(r"\[[^\[\]]+\](?::[0-9]+)?")
_TRACKING_KEYS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id"}
_SIGNING_KEYS = {"sig", "signature", "token"}


class InvalidLinkURL(ValueError):
    """A URL não pode ser capturada."""


@dataclass(frozen=True)
class NormalizedURL:
    url: str
    domain: str


def _without_tracking(query: str) -> str:
    params = query.split("&")
    keys = [unquote_plus(param.partition("=")[0]).lower() for param in params]
    if any(key in _SIGNING_KEYS or key.startswith(("x-amz-", "x-goog-")) for key in keys):
        return query
    return "&".join(
        param for param, key in zip(params, keys, strict=True) if key not in _TRACKING_KEYS
    )


def normalize_url(value: str) -> NormalizedURL:
    url = value.strip()
    if (
        not url
        or len(url) > MAX_URL_LENGTH
        or any(not char.isprintable() or char.isspace() or char in '\\<>"^`{|}' for char in url)
        or _INVALID_ESCAPE.search(url)
    ):
        raise InvalidLinkURL("Informe uma URL HTTP(S) válida.")

    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
        if (
            parts.scheme not in {"http", "https"}
            or not host
            or "@" in parts.netloc
            or parts.netloc.endswith(":")
            or port == 0
        ):
            raise ValueError

        if "[" in parts.netloc or "]" in parts.netloc:
            if not _IPV6_AUTHORITY.fullmatch(parts.netloc) or "%" in host:
                raise ValueError
            domain = IPv6Address(host).compressed
            authority = f"[{domain}]"
        else:
            domain = idna.encode(host, uts46=True).decode("ascii")
            authority = domain
    except (ValueError, idna.IDNAError):
        raise InvalidLinkURL("Informe uma URL HTTP(S) válida, sem usuário ou senha.") from None

    default_port = 443 if parts.scheme == "https" else 80
    if port is not None and port != default_port:
        authority += f":{port}"

    query = _without_tracking(parts.query)
    normalized = f"{parts.scheme}://{authority}{parts.path or '/'}"
    if query or (not parts.query and "?" in url.partition("#")[0]):
        normalized += f"?{query}"
    if "#" in url:
        normalized += f"#{parts.fragment}"

    # A URL é indexada no PostgreSQL; limite também a representação em bytes.
    if len(normalized.encode("utf-8")) > MAX_URL_LENGTH:
        raise InvalidLinkURL(f"A URL normalizada deve ter até {MAX_URL_LENGTH} bytes.")
    return NormalizedURL(url=normalized, domain=domain)
