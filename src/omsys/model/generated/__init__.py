"""Python classes generated from the published JSON Schema (ADR 0005, ADR 0048).

The modules in this package are produced by datamodel-code-generator with
``pixi run codegen`` and are never edited by hand; a test fails when they differ
from a fresh generation. The JSON Schema stays the source of truth: these classes
parse and build case files in Python, while validation of case files uses the
schema itself.

The classes are stricter than Pydantic's defaults: strings are never coerced to
numbers or booleans, and unknown keys are errors. Known differences from the
schema, all in the accepting direction, are listed in ``tests/model/test_generated.py``:
``uniqueItems`` is not checked, and ``null`` for an optional key without a default
is read as "not given". Dump a case with ``exclude_unset=True`` (or
``exclude_none=True``) to write a file the schema accepts.

This ``__init__`` is written by hand: it holds :func:`plain`, for reading values
out of the generated root models.
"""

from typing import Any


def plain(value: Any) -> Any:
    """Return the value inside a generated root model, through any nesting of them.

    Names, tags and single quantities of a parsed case are root models; this gives the
    plain string or number they hold. Other values are returned unchanged.
    """
    while hasattr(value, "root"):
        value = value.root
    return value
