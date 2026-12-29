"""Decide which exchanges belong to the same endpoint."""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence

from specglean.capture.model import Array, Exchange, Object, Scalar, Shape

MIN_SIBLINGS = 3
"""Different texts needed in one position before it counts as a parameter without other proof."""

PathKey = tuple[str | None, ...]
"""Literal segments as text, parameters as ``None``."""


def group_routes(exchanges: Sequence[Exchange]) -> dict[PathKey, list[Exchange]]:
    """Group exchanges with the same origin and executed state by route.

    A segment is a parameter when one of these holds, and stays literal otherwise:

    1. It has the format of an identifier. The redactor already decided this.
    2. A successful response from its parent path contains it: "desks" is data in
       ``/categories/desks`` because ``/categories`` listed it.
    3. At least ``MIN_SIBLINGS`` texts share that position and their responses have the same shape.
    """
    keys: dict[int, PathKey] = {
        index: tuple(segment.literal for segment in exchange.location.path)
        for index, exchange in enumerate(exchanges)
    }
    _apply_listed_values(exchanges, keys)
    _apply_siblings(exchanges, keys)
    groups: dict[PathKey, list[Exchange]] = defaultdict(list)
    for index, exchange in enumerate(exchanges):
        groups[keys[index]].append(exchange)
    return dict(groups)


def _apply_listed_values(exchanges: Sequence[Exchange], keys: dict[int, PathKey]) -> None:
    listed: dict[PathKey, set[str]] = defaultdict(set)
    for exchange in exchanges:
        if exchange.response_body is not None and exchange.status == 200:
            path = tuple(segment.value.digest for segment in exchange.location.path)
            listed[path].update(_text_digests(exchange.response_body))
    for index, exchange in enumerate(exchanges):
        key = list(keys[index])
        digests = tuple(segment.value.digest for segment in exchange.location.path)
        for position in range(1, len(key)):
            if digests[position] in listed.get(digests[:position], ()):
                key[position] = None
        keys[index] = tuple(key)


def _text_digests(shape: Shape) -> Iterator[str]:
    if isinstance(shape, Scalar):
        if shape.type == "string" and shape.digest:
            yield shape.digest
    elif isinstance(shape, Array):
        for item in shape.items:
            yield from _text_digests(item)
    else:
        for item in shape.fields.values():
            yield from _text_digests(item)


def _apply_siblings(exchanges: Sequence[Exchange], keys: dict[int, PathKey]) -> None:
    longest = max((len(key) for key in keys.values()), default=0)
    for position in range(1, longest):
        families: dict[tuple[PathKey, PathKey, frozenset[str]], list[int]] = defaultdict(list)
        for index, key in keys.items():
            signature = _signature(exchanges[index].response_body)
            if position < len(key) and key[position] is not None and signature:
                families[key[:position], key[position + 1 :], signature].append(index)
        for members in families.values():
            if len({keys[index][position] for index in members}) >= MIN_SIBLINGS:
                for index in members:
                    key = keys[index]
                    keys[index] = (*key[:position], None, *key[position + 1 :])


def _signature(shape: Shape | None) -> frozenset[str]:
    """Field names of an object, or of the objects in a list. Empty means no evidence."""
    if isinstance(shape, Object):
        return frozenset(shape.fields)
    if isinstance(shape, Array):
        return frozenset(f"[].{name}" for item in shape.items for name in _signature(item))
    return frozenset()


def split_origins(exchanges: Iterable[Exchange]) -> dict[str, list[Exchange]]:
    origins: dict[str, list[Exchange]] = defaultdict(list)
    for exchange in exchanges:
        origins[exchange.location.origin].append(exchange)
    return dict(origins)
