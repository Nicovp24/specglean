"""Readable names without a model."""

import keyword
import re
from collections.abc import Iterable, Sequence

_PREFIXES = re.compile(r"api|rest|ajax|v\d+(\.\d+)?", re.IGNORECASE)
_IRREGULAR = {
    "people": "person",
    "children": "child",
    "series": "series",
    "news": "news",
    "movies": "movie",
    "cookies": "cookie",
}


def snake(text: str) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def pascal(text: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in snake(text).split("_"))


def singular(word: str) -> str:
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("lves"):
        return word[:-3] + "f"
    if re.search(r"(ss|sh|ch|x|z)es$", word):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def singular_phrase(text: str) -> str:
    head, _, last = snake(text).rpartition("_")
    return f"{head}_{singular(last)}" if head else singular(last)


def identifier(text: str, fallback: str) -> str:
    """A valid Python identifier that is neither a keyword nor private."""
    name = snake(text) or fallback
    if name[0].isdigit():
        name = f"{fallback}_{name}"
    return f"{name}_" if keyword.iskeyword(name) or keyword.issoftkeyword(name) else name


def unique(name: str, taken: Iterable[str]) -> str:
    used = set(taken)
    if name not in used:
        return name
    number = 2
    while f"{name}_{number}" in used:
        number += 1
    return f"{name}_{number}"


def parameter_name(previous: str | None, is_identifier: bool, taken: Iterable[str]) -> str:
    noun = singular_phrase(previous or "")
    base = f"{noun}_id" if noun and is_identifier else noun or "id"
    return unique(identifier(base, "param"), taken)


def operation_name(method: str, key: Sequence[str | None], returns_list: bool) -> str:
    words = [part for part in key if part]
    while len(words) > 1 and _PREFIXES.fullmatch(words[0]):
        words.pop(0)
    ends_in_item = bool(key) and key[-1] is None
    if method == "GET":
        verb = "list" if returns_list and not ends_in_item else "get"
    else:
        verb = {"POST": "create", "PUT": "replace", "PATCH": "update"}.get(method, method.lower())
    # Containers read better in singular: /products/{id}/reviews -> list_product_reviews.
    nouns = [singular_phrase(word) for word in words[:-1]]
    if words:
        last = words[-1]
        nouns.append(
            snake(last) if verb in ("list", "get") and not ends_in_item else singular_phrase(last)
        )
    return identifier("_".join([verb, *filter(None, nouns)]), "operation")
