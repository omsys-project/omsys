# 0050. Validation errors and the JSON output envelope

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0074](0074-no-condition-is-dropped.md), [0081](0081-stopping-engines-and-malformed-input.md)

## Context

[0044](0044-simulator-for-agents.md) requires every error to carry a stable code, a JSON pointer into the case file and, where possible, a suggested fix or the alternatives, and the error-code list to be retrievable (`omsys errors`). Error codes and JSON output are versioned public interfaces. This ADR fixes their form and the order of checks (milestone task M1-5).

## Decision

### Error codes

- A code is a **dotted name**, `area.name`, lower case with underscores: `schema.unknown_key`, `units.wrong_dimension`, `reference.unknown_region`. Areas in v0.1: `file`, `schema`, `model`, `reference`, `material`, `units`.
- Every code is **registered** with its default severity, a one-line summary and a general fix. An issue with an unregistered code cannot be created. Outer layers register their own codes, so `omsys errors` lists the codes of everything installed. The reference page `docs/reference/errors.md` is generated from the registry.
- Removing or renaming a code is a breaking change ([0042](0042-versioning-and-releases.md)). Adding one is not.

### Issues

Each problem is an issue with: `code`, `severity` (`error` or `warning`), `pointer` (RFC 6901, `""` for the whole file), `message`, and when known `expected`, `found`, `alternatives`, `fix` and `line`. Programs act on the code and the structured fields; the message is for people and may change. Issues are reported in a fixed order: errors first, then by pointer and code.

- **Pointers go as deep as possible.** An unknown key points at the key itself (`/mesh/sizee`), with close matches in `alternatives`. A missing key points at the mapping that lacks it, with the key in `expected`.
- **Alternatives in the schema** (`oneOf`) are reported against the alternative that was meant: chosen by a discriminating value (`type`, `shape`, `generator`), else by the JSON type, else by the keys used; an alternative that is itself a choice is expanded first. A value the discriminator does not know gives `schema.invalid_value` with the allowed values; a missing discriminator gives `schema.missing_key` for it, with the allowed values; keys from different alternatives give `schema.conflicting_keys`. `schema.no_matching_form` is the fallback; no test case may produce it.

### Order of checks

1. **Reading the file:** YAML or JSON syntax (with the line); **duplicate keys**, which YAML would silently drop; **keys that are not text** (`on:` reads as the boolean True); **aliases** (`*name`), refused before expansion because a few lines of aliases can expand without bound ([0028](0028-resource-limits-and-no-command-execution.md)); and a mapping at the top level.
2. **The schema version**, with the readable versions as alternatives.
3. **The JSON Schema**, with every violation reported.
4. On schema-valid data: **finite numbers** (`NaN` and infinities are errors) and **rules relating parts of the file**: geometry with a generated mesh and not with a mesh file; referenced regions and materials exist; physics on a domain region and boundary conditions on boundary regions; materials have the properties their physics needs.
5. If those pass: **units** ([0049](0049-unit-conversion-rules.md)), which also report unknown material properties and unused materials.

Later checks run only on data that passed the earlier ones, so each issue is reported once and from the check that understands it.

- **Region names from files.** Physical groups in a `.geo` or mesh file are only known once Gmsh reads the file, which the model layer does not do. With such a file, an unknown region name is not an error here; it is checked when meshing (issue #17). Names from built-in shapes, STEP geometry and the `regions` section are checked here.
- **Required material properties.** Until the `solver` section exists (issue #63) a run is steady, so only properties needed by steady runs are required here.

### JSON output

Every command run with `--json` writes one document following the published schema `omsys-output/v1` (`omsys/cli/schemas/output-v1.schema.json`):

```json
{"output": "omsys-output/v1", "omsys": "0.1.0", "command": "check", "ok": false,
 "result": ..., "issues": [{"code": "schema.unknown_key", "severity": "error", "pointer": "/mesh/sizee", ...}]}
```

`ok` is false when any issue is an error. `result` depends on the command; its shape is part of the output schema. `omsys errors` is the first command to use it.

## Alternatives rejected

- **Numbered codes** (`OMS1001`). Stable, but an agent needs a lookup to act on one.
- **Reporting the first error only.** Agents fix files in fewer rounds when they see every problem.
- **Reporting `oneOf` failures at the alternative** ("matches none of the forms"). True, but it does not say what to change.

## Consequences

- New checks add their codes to the registry and a test case producing each; a test fails if a registered code is never produced.
- `omsys check` (issue #21) and the MCP server (issue #22) return these issues in this envelope.
