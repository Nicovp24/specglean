"""Merge the shapes seen at one position into a schema."""

from collections import Counter, defaultdict
from collections.abc import Sequence

from specglean.capture.model import Array, Object, Scalar, Shape
from specglean.infer.model import JsonType, Property, Schema

_ORDER: tuple[JsonType, ...] = ("string", "integer", "number", "boolean", "array", "object")
STRING_FORMATS = frozenset({"uuid", "email", "date", "date-time", "uri"})
MIN_SAMPLES_FOR_REQUIRED = 2


def infer_schema(shapes: Sequence[Shape]) -> Schema:
    """Describe every shape in ``shapes``. The result never depends on their order."""
    scalars = [shape for shape in shapes if isinstance(shape, Scalar)]
    objects = [shape for shape in shapes if isinstance(shape, Object)]
    arrays = [shape for shape in shapes if isinstance(shape, Array)]

    found: set[JsonType] = {scalar.type for scalar in scalars if scalar.type != "null"}
    if "number" in found:
        found.discard("integer")  # 25 and 25.5 are one number, not a union.
    if objects:
        found.add("object")
    if arrays:
        found.add("array")

    properties, additional = _properties(objects)
    items = [item for array in arrays for item in array.items]
    return Schema(
        types=tuple(name for name in _ORDER if name in found),
        nullable=any(scalar.type == "null" for scalar in scalars),
        format=_common_format([s for s in scalars if s.type == "string"]),
        properties=properties,
        additional=additional,
        items=infer_schema(items) if arrays else None,
        samples=len(shapes),
    )


def _common_format(strings: Sequence[Scalar]) -> str | None:
    formats = {scalar.format for scalar in strings}
    if len(formats) == 1:
        (only,) = formats
        return only if only in STRING_FORMATS else None
    return None


def _properties(objects: Sequence[Object]) -> tuple[tuple[Property, ...], Schema | None]:
    values: dict[str, list[Shape]] = defaultdict(list)
    dynamic: list[Shape] = []
    for item in objects:
        for name, shape in item.fields.items():
            # The redactor writes keys that are data as "<format:digest>".
            (dynamic if name.startswith("<") else values[name]).append(shape)
    enough = len(objects) >= MIN_SAMPLES_FOR_REQUIRED
    return (
        tuple(
            Property(
                name=name,
                schema_=infer_schema(shapes),
                required=enough and len(shapes) == len(objects),
            )
            for name, shapes in values.items()
        ),
        infer_schema(dynamic) if dynamic else None,
    )


def merge_schemas(first: Schema, second: Schema) -> Schema:
    """Combine two descriptions of the same thing found in different places."""
    types = set(first.types) | set(second.types)
    if "number" in types:
        types.discard("integer")
    texts = [schema for schema in (first, second) if "string" in schema.types]
    formats = {schema.format for schema in texts}
    left = {item.name: item for item in first.properties}
    right = {item.name: item for item in second.properties}
    properties = []
    for name in dict.fromkeys([*left, *right]):
        one, other = left.get(name), right.get(name)
        if one and other:
            schema = merge_schemas(one.schema_, other.schema_)
            required = one.required and other.required
            properties.append(Property(name=name, schema_=schema, required=required))
        elif found := one or other:
            properties.append(found.model_copy(update={"required": False}))
    return Schema(
        types=tuple(name for name in _ORDER if name in types),
        nullable=first.nullable or second.nullable,
        format=formats.pop() if len(formats) == 1 else None,
        properties=tuple(properties),
        additional=_merge_optional(first.additional, second.additional),
        items=_merge_optional(first.items, second.items),
        samples=first.samples + second.samples,
    )


def _merge_optional(first: Schema | None, second: Schema | None) -> Schema | None:
    if first and second:
        return merge_schemas(first, second)
    return first or second


def infer_parameter(values: Sequence[Scalar]) -> Schema:
    """Type a value that travels as text, such as a path segment or a query parameter."""
    formats = Counter(value.format for value in values)
    kinds: tuple[JsonType, ...] = ("string",)
    known = set(formats)
    if known == {"integer"}:
        kinds = ("integer",)
    elif known <= {"integer", "number"}:
        kinds = ("number",)
    elif known == {"boolean"}:
        kinds = ("boolean",)
    text_format = _common_format(values) if kinds == ("string",) else None
    return Schema(types=kinds, format=text_format, samples=len(values))
