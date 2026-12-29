"""OpenAPI 3.1 document."""

from http import HTTPStatus
from typing import Any

from specglean.generate.types import (
    Context,
    Model,
    Registry,
    build_registry,
    is_model,
    request_context,
    response_context,
)
from specglean.infer.model import Api, Endpoint, Parameter, Schema

Json = dict[str, Any]


def to_openapi(api: Api, version: str = "0.1.0") -> Json:
    registry = build_registry(api)
    single_origin = len(api.origins) == 1
    paths: dict[str, Json] = {}
    for endpoint in api.endpoints:
        operation = _operation(endpoint, registry)
        if not single_origin:
            operation["servers"] = [{"url": endpoint.origin}]
        methods = paths.setdefault(endpoint.template, {})
        # Two origins may share a path, which OpenAPI cannot express. The first one wins.
        methods.setdefault(endpoint.method.lower(), operation)
    document: Json = {
        "openapi": "3.1.0",
        "info": {
            "title": api.title,
            "version": version,
            "description": "Inferred from observed traffic. Not provided by the site's owner.",
        },
        "servers": [{"url": origin} for origin in api.origins[:1]],
        "paths": paths,
    }
    schemas = {model.name: _object(model, registry) for model in registry.models}
    if schemas:
        document["components"] = {"schemas": schemas}
    if not api.origins:
        del document["servers"]
    return document


def _operation(endpoint: Endpoint, registry: Registry) -> Json:
    operation: Json = {
        "operationId": endpoint.name,
        "x-specglean": {"executed": endpoint.executed, "samples": endpoint.samples},
    }
    if endpoint.description:
        operation["summary"] = endpoint.description
    parameters = [
        _parameter(part, "path", registry) for part in endpoint.path if isinstance(part, Parameter)
    ]
    parameters += [_parameter(item, "query", registry) for item in endpoint.query]
    if parameters:
        operation["parameters"] = parameters
    if endpoint.request_body:
        body = endpoint.request_body
        schema = _schema(body, request_context(endpoint), registry)
        operation["requestBody"] = {"content": {"application/json": {"schema": schema}}}
    responses: Json = {}
    for response in endpoint.responses:
        described: Json = {"description": _reason(response.status)}
        if response.body and response.media_type:
            schema = _schema(response.body, response_context(endpoint, response.status), registry)
            described["content"] = {response.media_type: {"schema": schema}}
        responses[str(response.status)] = described
    operation["responses"] = responses or {
        "default": {"description": "Unknown: the request was observed but never executed."}
    }
    return operation


def _reason(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return f"Status {status}"


def _parameter(parameter: Parameter, location: str, registry: Registry) -> Json:
    result: Json = {
        "name": parameter.name,
        "in": location,
        "required": parameter.required,
        "schema": _schema(parameter.schema_, Context(""), registry),
    }
    if parameter.always_sent:
        result["description"] = "Sent in every observed request, so it may be required."
    return result


def _schema(schema: Schema, context: Context, registry: Registry) -> Json:
    options = [_one_type(schema, kind, context, registry) for kind in schema.types]
    if not options:
        return {"type": "null"} if schema.nullable else {}
    if len(options) == 1 and not schema.nullable:
        return options[0]
    if len(options) == 1 and "type" in options[0]:
        return {**options[0], "type": [options[0]["type"], "null"]}
    if schema.nullable:
        options.append({"type": "null"})
    return {"anyOf": options}


def _one_type(schema: Schema, kind: str, context: Context, registry: Registry) -> Json:
    if kind == "string" and schema.format:
        return {"type": "string", "format": schema.format}
    if kind == "array":
        return {"type": "array", "items": _schema(schema.items or Schema(), context, registry)}
    if kind == "object":
        if is_model(schema):
            return {"$ref": f"#/components/schemas/{registry.find(schema, context).name}"}
        if schema.additional:
            values = _schema(schema.additional, context, registry)
            return {"type": "object", "additionalProperties": values}
    return {"type": kind}


def _object(model: Model, registry: Registry) -> Json:
    schema, context = model.schema, model.context
    result: Json = {
        "type": "object",
        "properties": {
            item.name: _schema(item.schema_, context.child(item.name), registry)
            for item in schema.properties
        },
    }
    if required := [item.name for item in schema.properties if item.required]:
        result["required"] = required
    if schema.additional:
        result["additionalProperties"] = _schema(schema.additional, context, registry)
    return result
