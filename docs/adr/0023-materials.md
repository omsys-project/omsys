# 0023. Materials inline or by reference

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0064](0064-material-files.md) (material files by `$ref`)

## Decision

- Materials are defined inline in the model or reused from separate files with JSON Schema `$ref`, e.g. `materials: {steel: {$ref: lib/steel.yaml}}`.
- A property can be a constant, a table (e.g. conductivity against temperature), or an expression.
- Materials are assigned to named regions ([0014](0014-neutral-formats-and-run-record.md)).
- Hyperelastic and plastic material models are out of scope for the first release.
- **No bundled material database** in the first release: its values would need someone accountable for keeping them correct.

## Consequences

- Backends declare which property forms (constant, table, expression) they support.
