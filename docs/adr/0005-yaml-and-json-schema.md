# 0005. YAML case files validated by a published JSON Schema

- Status: Accepted
- Date: 2026-12-13
- Amended by: [0035](0035-problem-kinds.md)

## Context

The CLI needs a file it can run (`omsys run case.yaml --backend <name>`), and power users want Python. The problem model is the project's central data model: it is what makes backends swappable and runs reproducible. YAML is a syntax, not a schema; the rules need a standard of their own.

## Decision

- Case files are **YAML** (JSON is accepted, since valid JSON is valid YAML).
- The rules are a published **JSON Schema**. **The JSON Schema is the single source of truth.**
- Typed Python classes are **generated from the schema**, so a YAML file and a Python script are two ways of writing the same model.
- The schema is versioned and every case file declares it, e.g. `schema: omsys/v0.1`, so old files keep working as the schema evolves.

## Alternatives rejected

- **Python API only.** No runnable, reviewable, language-neutral case file.
- **YAML only, no public Python API.** Loses scripting and notebook use.
- **Python models as the source, with the JSON Schema exported from them.** Ties the contract to one language's library.

## Consequences

- Editors that understand JSON Schema (e.g. VS Code with the YAML extension) give autocompletion and validation for free.
- Any language can validate a case file, which keeps the door open for non-Python runtimes ([0004](0004-python-core.md)).
- Schema changes go through a design proposal and a version bump ([0015](0015-name-hosting-governance.md)).
- A code-generation step is part of the build; generated code is never edited by hand.
