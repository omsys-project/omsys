"""The published JSON Schema for case files (ADR 0005, ADR 0046).

The schema files are package data under ``omsys/model/schemas``. They are the
single source of truth for the problem model; nothing here changes them.
"""

import json
from functools import cache
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_VERSIONS: tuple[str, ...] = ("omsys/v0.1",)
"""Schema versions this release reads, oldest first."""

CURRENT_SCHEMA_VERSION = SCHEMA_VERSIONS[-1]

PROBLEM_KINDS: tuple[str, ...] = ("field", "dynamic_system")
"""The kinds of problem a case may state (ADR 0035); each has a schema of its own."""


def schema_filename(version: str, kind: str = "field") -> str:
    """Return the package-data file name of a schema version, e.g. ``omsys-v0.1.schema.json``."""
    if version not in SCHEMA_VERSIONS:
        known = ", ".join(SCHEMA_VERSIONS)
        raise ValueError(f"unknown schema version {version!r}; known versions: {known}")
    if kind not in PROBLEM_KINDS:
        raise ValueError(f"unknown problem kind {kind!r}; known kinds: {', '.join(PROBLEM_KINDS)}")
    if kind != "field":  # omsys-dynamic-system-v0.1.schema.json
        version = version.replace("/", f"-{kind.replace('_', '-')}-")
    return version.replace("/", "-") + ".schema.json"


def load_schema(version: str = CURRENT_SCHEMA_VERSION, kind: str = "field") -> dict[str, Any]:
    """Return the JSON Schema of a case-file schema version and problem kind as a dictionary."""
    name = schema_filename(version, kind)
    text = files("omsys.model").joinpath("schemas", name).read_text("utf-8")
    schema: dict[str, Any] = json.loads(text)
    return schema


@cache
def case_validator(kind: str = "field") -> Draft202012Validator:
    """Return the JSON Schema validator of the current case-file schema for a problem kind."""
    return Draft202012Validator(load_schema(kind=kind))
