"""One part of a published schema, by a pointer into the document it describes (ADR 0100)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

Schema = dict[str, Any]


class NoSuchPart(Exception):
    """The schema describes nothing at the pointer."""

    def __init__(self, reached: str, accepted: list[str]) -> None:
        """Say how far the pointer could be followed, and what is there."""
        super().__init__(reached)
        self.reached = reached
        self.accepted = accepted


def schema_part(document: Schema, pointer: str) -> Schema:
    """Return the schema of the value at ``pointer``, a JSON pointer such as ``/geometry/file``.

    Where the value may take several forms, they are all returned, under ``anyOf``. The
    definitions the part refers to come with it, in ``$defs``.
    """
    here: list[Schema] = [document]
    reached = ""
    for token in _tokens(pointer):
        forms = [form for schema in here for form in _forms(document, schema)]
        found = [s for form in forms for s in _inside(form, token)]
        if not found:
            names = sorted({name for form in forms for name in form.get("properties", {})})
            raise NoSuchPart(reached, names)
        here = [s for i, s in enumerate(found) if s not in found[:i]]
        reached += "/" + token.replace("~", "~0").replace("/", "~1")
    if here == [document]:
        return document
    resolved = [_resolved(document, schema) for schema in here]
    result = resolved[0] if len(resolved) == 1 else {"anyOf": resolved}
    used = _definitions(document, result)
    return {**result, **({"$defs": used} if used else {})}


def _tokens(pointer: str) -> list[str]:
    parts = pointer.strip("/").split("/") if pointer.strip("/") else []
    return [t.replace("~1", "/").replace("~0", "~") for t in parts]


def _resolved(document: Schema, schema: Schema) -> Schema:
    """Put a definition in the place of a reference to it; what stands beside it wins."""
    while (reference := schema.get("$ref")) is not None:
        beside = {k: v for k, v in schema.items() if k != "$ref"}
        schema = {**document["$defs"][reference.removeprefix("#/$defs/")], **beside}
    return schema


def _forms(document: Schema, schema: Schema) -> Iterator[Schema]:
    """Yield every form the value may take."""
    schema = _resolved(document, schema)
    yield schema
    for keyword in ("oneOf", "anyOf", "allOf"):
        for form in schema.get(keyword, []):
            yield from _forms(document, form)


def _inside(schema: Schema, token: str) -> list[Schema]:
    """Return the schemas of the member or item ``token`` of a value."""
    properties = schema.get("properties", {})
    if token in properties:
        return [properties[token]]
    found = [s for p, s in schema.get("patternProperties", {}).items() if re.search(p, token)]
    extra = schema.get("additionalProperties")
    if not found and isinstance(extra, dict):
        found = [extra]
    if token.isdigit() and isinstance(schema.get("items"), dict):
        found.append(schema["items"])
    return [s for s in found if isinstance(s, dict)]


def _definitions(document: Schema, schema: Schema) -> Schema:
    """Return the definitions a schema refers to, and those they refer to."""
    found: Schema = {}
    waiting: list[Any] = [schema]
    while waiting:
        value = waiting.pop()
        if isinstance(value, list):
            waiting += value
        elif isinstance(value, dict):
            reference = value.get("$ref")
            if isinstance(reference, str) and reference.startswith("#/$defs/"):
                name = reference.removeprefix("#/$defs/")
                if name not in found:
                    found[name] = document["$defs"][name]
                    waiting.append(found[name])
            waiting += value.values()
    return {name: found[name] for name in document.get("$defs", {}) if name in found}
