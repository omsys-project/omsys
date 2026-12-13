# 0048. Python classes generated from the schema

- Status: Accepted
- Date: 2026-12-13

## Context

[0005](0005-yaml-and-json-schema.md) makes the JSON Schema the single source of truth and generates typed Python classes from it, never edited by hand; [0034](0034-development-tooling.md) names datamodel-code-generator and Pydantic v2 for it. The conventions for that generation are part of the public Python API and need to be fixed (milestone task M1-3).

## Decision

- **One committed module per schema version:** `omsys.model.generated.omsys_v0_1`, with the root class `CaseFile`. Generated code is committed so the package needs no generator at install or import time.
- **Schema titles are class names.** Every schema definition that becomes a class has a `title` in PascalCase (`CaseFile`, `QuantityString`, `SelectionBox`, ...). Titles are therefore public API: renaming one breaks Python users and follows the rules for schema changes. Human-readable text goes in `description`.
- **The generator settings live in `[tool.datamodel-codegen]` in `pyproject.toml`**, and the generator is pinned to an exact version in `pixi.toml`, because its output changes between versions.
- **The classes are strict:** unknown keys are errors, and strings are never coerced to numbers or booleans (`"45"` is not a number, `"yes"` not a boolean), as in the schema.
- **The schema still validates case files.** The classes parse and build case files in Python. Where they accept something the schema rejects, the difference is listed in a test that fails when the list changes. In v0.1 the differences are `uniqueItems`, and `null` for an optional key without a default, which the classes read as "not given".
- **CI fails when the generated module is out of date** (`pixi run codegen-check`, which runs the generator's own `--check`). It is part of `pixi run check`.
- `x-omsys-dimension` annotations are copied onto the generated fields (`json_schema_extra`), so code working with the classes can read the expected dimension of each quantity.

## Alternatives rejected

- **Generating at build or import time.** Adds the generator as a runtime dependency and hides the classes from review and from type checkers.
- **Pydantic's default lax mode.** It would accept `"45"` as a number where the schema rejects it, so a case could behave differently in Python and in YAML.

## Consequences

- A schema change is followed by `pixi run codegen`, and the regenerated module is part of the same pull request.
- Upgrading datamodel-code-generator is a deliberate change: bump the pin, regenerate, review the diff.
