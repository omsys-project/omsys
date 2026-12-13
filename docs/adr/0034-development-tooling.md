# 0034. Development tooling

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0045](0045-docs-theme-and-hosting.md)

## Decision

- **Python ≥ 3.11.**
- **ruff** for linting and formatting.
- **mypy --strict** on `omsys.model` and `omsys.pipeline`.
- **pytest** for tests.
- **datamodel-code-generator** to generate Pydantic v2 classes from the JSON Schema ([0005](0005-yaml-and-json-schema.md)).
- **pre-commit** to run the checks before each commit.
- **MkDocs Material** for the documentation site; it renders the Markdown ADRs as they are.
- **pixi** for environments and lockfiles ([0017](0017-distribution.md)); **import-linter** for layer rules ([0021](0021-layered-architecture.md)).

## Consequences

- The same checks run locally (pre-commit) and in CI ([0031](0031-ci.md)).
