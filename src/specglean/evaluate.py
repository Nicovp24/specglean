"""Compare an inferred OpenAPI document with a reference one."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

Json = dict[str, Any]
Operation = tuple[str, str]
_METHODS = frozenset({"get", "head", "options", "post", "put", "patch", "delete"})


@dataclass(frozen=True, slots=True)
class Score:
    expected: int
    """Reference operations that an explorer is allowed to call."""
    found: int
    missing: tuple[Operation, ...]
    false_positives: tuple[Operation, ...]
    """Operations reported as executed that the reference does not have."""
    fields_expected: int
    fields_correct: int
    """Response fields of the found operations with exactly the reference types."""
    wrong_fields: tuple[str, ...] = field(default=())

    @property
    def recall(self) -> float:
        return self.found / self.expected if self.expected else 1.0

    @property
    def schema_accuracy(self) -> float | None:
        """Share of correct fields, or ``None`` when nothing was found to compare."""
        return self.fields_correct / self.fields_expected if self.fields_expected else None


def evaluate(inferred: Json, reference: Json, reach_key: str = "x-shop-reach") -> Score:
    actual = dict(_operations(inferred))
    known = dict(_operations(reference))
    safe = {key for key, operation in known.items() if operation.get(reach_key) == "safe"}
    executed = {
        key
        for key, operation in actual.items()
        if operation.get("x-specglean", {}).get("executed", True)
    }
    found = safe & executed
    expected_fields = correct = 0
    wrong: list[str] = []
    for key in sorted(found):
        expected = _response_fields(reference, known[key])
        got = _response_fields(inferred, actual[key])
        for path in sorted(expected.keys() | got.keys()):
            expected_fields += 1
            if expected.get(path) == got.get(path):
                correct += 1
            else:
                wrong.append(
                    f"{key[0]} {key[1]} {path or '(body)'}: "
                    f"expected {_show(expected.get(path))}, got {_show(got.get(path))}"
                )
    return Score(
        expected=len(safe),
        found=len(found),
        missing=tuple(sorted(safe - executed)),
        false_positives=tuple(sorted(executed - known.keys())),
        fields_expected=expected_fields,
        fields_correct=correct,
        wrong_fields=tuple(wrong),
    )


def _show(types: frozenset[str] | None) -> str:
    return "nothing" if types is None else " | ".join(sorted(types)) or "unknown"


def _operations(document: Json) -> Iterator[tuple[Operation, Json]]:
    for path, methods in document.get("paths", {}).items():
        for method, operation in methods.items():
            if method in _METHODS:
                yield (method.upper(), re.sub(r"\{[^}]*\}", "{}", path)), operation


def _response_fields(document: Json, operation: Json) -> dict[str, frozenset[str]]:
    content = operation.get("responses", {}).get("200", {}).get("content", {})
    fields: dict[str, set[str]] = {}
    for media in content.values():
        _collect(document, media.get("schema", {}), "", fields, 0)
    return {path: frozenset(types) for path, types in fields.items()}


def _collect(
    document: Json, schema: Json, path: str, fields: dict[str, set[str]], depth: int
) -> None:
    if depth > 12:
        return
    if reference := schema.get("$ref"):
        target: Any = document
        for part in reference.removeprefix("#/").split("/"):
            target = target[part]
        _collect(document, target, path, fields, depth + 1)
        return
    for option in schema.get("anyOf", []):
        _collect(document, option, path, fields, depth + 1)
    declared = schema.get("type", [])
    types = [declared] if isinstance(declared, str) else declared
    found = fields.setdefault(path, set())
    for kind in types:
        # An observed null cannot tell "optional" from "nullable", but the type must still match.
        suffix = f":{schema['format']}" if kind == "string" and "format" in schema else ""
        found.add(kind + suffix)
    for name, child in schema.get("properties", {}).items():
        _collect(document, child, f"{path}.{name}", fields, depth + 1)
    if "items" in schema:
        _collect(document, schema["items"], f"{path}[]", fields, depth + 1)
