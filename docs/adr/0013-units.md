# 0013. Units in the schema, converted centrally to SI

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0049](0049-unit-conversion-rules.md)

## Context

Unit mistakes are the classic simulation bug.

## Decision

- Any quantity may be written with a unit: `"210 GPa"`, `"20 degC"`, or `{value: 210e9, unit: Pa}`.
- The core checks the dimension against the schema and converts to SI using **pint** before anything reaches a backend.
- Plain numbers are allowed and mean SI; in strict mode the core warns about them.
- **Backends only ever receive SI values.**

## Consequences

- The schema annotates every physical quantity with its expected dimension.
- Temperature offsets (degC vs K) need careful handling for differences vs absolute values; the schema distinguishes them.
