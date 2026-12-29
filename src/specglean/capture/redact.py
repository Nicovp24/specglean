"""Turns raw traffic into shapes before anything is stored, logged or sent to an LLM.

Detecting personal data with patterns always misses something, so the default is the opposite:
drop every value, and keep only its type, its format and a keyed hash.
"""

import hashlib
import hmac
import json
import re
import secrets
from datetime import date, datetime
from urllib.parse import parse_qsl, unquote, urlsplit

from specglean.capture.model import (
    Array,
    Location,
    Object,
    QueryParameter,
    Scalar,
    ScalarType,
    Segment,
    Shape,
)

MAX_ITEMS = 50
MAX_DEPTH = 40

_PATTERNS = {
    "integer": re.compile(r"0|-?[1-9]\d{0,17}"),
    # Codes such as "007" would lose their zeros as numbers.
    "digits": re.compile(r"\d+"),
    "number": re.compile(r"-?\d{1,18}\.\d{1,18}"),
    "uuid": re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE),
    "email": re.compile(r"[^@\s/]+@[^@\s/]+\.[^@\s/]+"),
    "uri": re.compile(r"https?://\S+", re.IGNORECASE),
    "jwt": re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]*"),
    "phone": re.compile(r"\+\d[\d\s().-]{6,20}"),
    # Long and mixed enough to be a credential or an opaque identifier rather than a word.
    "token": re.compile(r"(?=\S*\d)(?=\S*[A-Za-z])[\w.~+/=-]{20,}"),
}
_SENSITIVE_FORMATS = frozenset({"email", "jwt", "phone", "token"})
_SENSITIVE_NAMES = re.compile(
    r"address|auth|birth|card|cookie|credential|csrf|cvv|dni|email|iban|jwt|mail|passw|phone|"
    r"secret|session|signature|ssn|surname|tel$|token|user_?name|api_?key",
    re.IGNORECASE,
)
_PLAIN_NAME = re.compile(r"[A-Za-z_$@][\w$@.:\[\]-]{0,63}")
_PLAIN_SEGMENT = re.compile(r"[\w.~!$&'()*+,;=:@-]{0,64}")
_STANDARD_HEADERS = re.compile(
    r"accept.*|access-control-.*|cache-control|connection|content-.*|cookie|dnt|host|if-.*|origin|"
    r"pragma|priority|purpose|range|referer|sec-.*|te|upgrade-insecure-requests|user-agent|:.*",
    re.IGNORECASE,
)


def classify(text: str) -> str | None:
    """Name the format of a string, or ``None`` for free text."""
    if len(text) > 4096:
        return None
    for name in ("integer", "digits", "number", "uuid", "email", "uri", "jwt", "phone"):
        if _PATTERNS[name].fullmatch(text):
            return name
    if text in ("true", "false"):
        return "boolean"
    if re.match(r"\d{4}-\d\d-\d\d", text):
        try:
            if len(text) == 10:
                date.fromisoformat(text)
                return "date"
            datetime.fromisoformat(text)
        except ValueError:
            pass
        else:
            return "date-time"
    return "token" if _PATTERNS["token"].fullmatch(text) else None


class Redactor:
    """One per session. The key lives in memory only, so stored hashes cannot be brute-forced."""

    def __init__(self, *, keep_values: bool = False, key: bytes | None = None) -> None:
        self._keep_values = keep_values
        self._key = key or secrets.token_bytes(32)

    def _digest(self, text: str) -> str:
        return hmac.new(self._key, text.encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:16]

    def scalar(
        self, value: str | float | bool | None, name: str = "", *, sensitive: bool = False
    ) -> Scalar:
        if value is None:
            return Scalar(type="null")
        kind: ScalarType
        found = None
        if isinstance(value, bool):
            kind = "boolean"
        elif isinstance(value, int):
            kind = "integer"
        elif isinstance(value, float):
            kind = "number"
        else:
            kind, found = "string", classify(value)
        sensitive = sensitive or found in _SENSITIVE_FORMATS or bool(_SENSITIVE_NAMES.search(name))
        return Scalar(
            type=kind,
            format=found,
            digest=None if kind == "boolean" else self._digest(str(value)),
            sample=value if self._keep_values and not sensitive else None,
        )

    def name(self, text: str) -> str:
        """Keep names written by a developer; hide keys that are data, like an email."""
        found = classify(text)
        if _PLAIN_NAME.fullmatch(text) and found is None:
            return text
        return f"<{found or 'text'}:{self._digest(text)}>"

    def shape(
        self, value: object, name: str = "", *, sensitive: bool = False, depth: int = 0
    ) -> Shape:
        """Describe a JSON value. Everything below a sensitive key is sensitive too."""
        if depth >= MAX_DEPTH:
            return Scalar(type="null", format="truncated")
        sensitive = sensitive or bool(_SENSITIVE_NAMES.search(name))
        if isinstance(value, dict):
            return Object(
                fields={
                    self.name(str(key)): self.shape(
                        item, str(key), sensitive=sensitive, depth=depth + 1
                    )
                    for key, item in value.items()
                }
            )
        if isinstance(value, list):
            items = [
                self.shape(item, name, sensitive=sensitive, depth=depth + 1)
                for item in value[:MAX_ITEMS]
            ]
            return Array(items=items, length=len(value))
        if value is None or isinstance(value, str | int | float):
            return self.scalar(value, name, sensitive=sensitive)
        raise TypeError(f"not a JSON value: {type(value).__name__}")

    def body(self, raw: bytes, media_type: str | None) -> Shape | None:
        """Shape of a JSON or form body; ``None`` when it is neither or does not parse."""
        if not raw or media_type is None:
            return None
        try:
            if is_json(media_type):
                return self.shape(json.loads(raw))
            if media_type == "application/x-www-form-urlencoded":
                return self.shape(dict(parse_qsl(raw.decode(), keep_blank_values=True)))
        except (ValueError, RecursionError):
            return None
        return None

    def label(self, text: str) -> str:
        """Hide recognisable data inside a visible text. Names of people cannot be recognised."""
        text = re.sub(r"\S+@\S+", "<email>", " ".join(text.split()))
        text = re.sub(r"\+?\d[\d\s().-]{6,}\d", "<number>", text)
        words = [
            f"<{found}>" if (found := classify(word)) in ("uuid", "jwt", "token", "uri") else word
            for word in text.split()
        ]
        return " ".join(words)[:60]

    def location(self, url: str) -> Location:
        """Describe a URL. Credentials and fragments are dropped."""
        parts = urlsplit(url)
        host = parts.netloc.rpartition("@")[2].lower()
        return Location(
            origin=f"{parts.scheme}://{host}",
            path=[self._segment(segment) for segment in parts.path.removeprefix("/").split("/")],
            query=[
                QueryParameter(name=self.name(name), value=self.scalar(value, name))
                for name, value in parse_qsl(parts.query, keep_blank_values=True)
            ],
        )

    def route(self, url: str) -> str:
        """Kind of page behind a URL, such as ``/product/{integer}``.

        Fragments like ``#/orders/7`` are the route in some single-page sites, so they count.
        """
        _, _, path = str(self.location(url)).partition("://")[2].partition("/")
        fragment = urlsplit(url).fragment.removeprefix("!")
        if not fragment.startswith("/"):
            return f"/{path}"
        inner = self.location(f"http://fragment{fragment}")
        return f"/{path}#{str(inner).removeprefix('http://fragment')}"

    def _segment(self, segment: str) -> Segment:
        text = unquote(segment)
        plain = _PLAIN_SEGMENT.fullmatch(text) and classify(text) is None
        return Segment(literal=text if plain else None, value=self.scalar(text))


def is_json(media_type: str) -> bool:
    return media_type == "application/json" or media_type.endswith("+json")


def media_type_of(content_type: str | None) -> str | None:
    if not content_type:
        return None
    text = content_type.partition(";")[0].strip().lower()
    return text if re.fullmatch(r"[\w.+-]+/[\w.+-]+", text) else None


def custom_header_names(headers: dict[str, str]) -> list[str]:
    """Names of headers a generated client may need, never their values."""
    return sorted(name.lower() for name in headers if not _STANDARD_HEADERS.fullmatch(name))
