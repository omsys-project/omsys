# 0051. Backend contract v1: stateless steps, typed messages, the case in SI

- Status: Accepted
- Date: 2026-12-13
- Amends: [0016](0016-backend-adapter-contract.md), [0049](0049-unit-conversion-rules.md)
- Amended by: [0056](0056-expression-parser-and-tree.md) (expression entries carry the formula and tree), [0057](0057-fenicsx-backend.md) (diagnostics carry coded issues), [0058](0058-run-directory-and-record.md) (`NativeCase.settings`), [0067](0067-capability-manifest-platforms-and-characters.md) (manifest platforms and characters)
- Refined by: [0065](0065-trusted-input-files-and-whole-run-limits.md)

## Context

[0016](0016-backend-adapter-contract.md) and [0039](0039-run-report-and-diagnostics.md) name the six steps of the backend contract, and [0012](0012-isolated-backend-runners.md) requires every input and output to cross a process boundary. Writing the interfaces (milestone task M1-6) needs decisions on:

- how a step gets the results of earlier steps;
- what the messages are made of;
- what form of the case backends receive;
- where the mesh comes in.

## Decision

### The contract

The contract is versioned as `omsys-backend/v1` and lives in `omsys.pipeline.interfaces`. A backend is any object with these six methods (a `typing.Protocol`, so adapters need not inherit from anything):

| Step | Signature |
|---|---|
| `capabilities` | `() -> Manifest` |
| `validate` | `(case: SICase) -> CheckReport` |
| `translate` | `(case: SICase, mesh: Mesh, directory: Path) -> NativeCase` |
| `run` | `(native: NativeCase, resources: Resources) -> RunOutcome` |
| `collect` | `(native: NativeCase, outcome: RunOutcome) -> Results` |
| `diagnostics` | `(native: NativeCase, outcome: RunOutcome) -> Diagnostics` |

- **Steps are stateless.** Each receives everything it needs as arguments; `collect()` and `diagnostics()` in [0016](0016-backend-adapter-contract.md) gain the native case and run outcome. Any step can then run in a fresh process, and a failed run can be collected or diagnosed later.
- **Meshing is its own step**, before `translate`, done by a **mesher** (`capabilities() -> MesherManifest`, `mesh(case, directory) -> MeshOutcome`). The mesh carries its named regions with their kind and physical-group tag. The mesher reports region names a geometry file does not define (`reference.unknown_region`), which validation cannot check ([0050](0050-validation-errors.md)).
- **Result writers** convert an engine's result file to a neutral format ([0014](0014-neutral-formats-and-run-record.md)), keeping only the fields mapped to catalog names. Adapters use them in `collect`.
- **The core checks the manifest** before `validate` ([0008](0008-capability-manifests-fail-fast.md)). It checks the contract version, the physics, the boundary condition types, steady or transient, MPI ranks or GPU, and the mesh format. Problems are reported as issues with `backend.*` codes and JSON pointers into the case. A backend's own `validate` reports only what the manifest cannot express.
- Backends are found through the `omsys.backends` entry point group ([0016](0016-backend-adapter-contract.md)). Meshers and writers are in-repo for now; they get entry point groups when a third-party one is needed.

### Messages

Every message is a **Pydantic model**: frozen, strict, unknown keys forbidden, with `to_json()` and `from_json()`.

- The receiving process validates what it reads, so a malformed message fails at the boundary, not deep inside an engine.
- The manifest's JSON Schema, which [0008](0008-capability-manifests-fail-fast.md) requires, comes from its model (`Manifest.model_json_schema()`).
- Issues in messages are written as in the `omsys-output/v1` JSON ([0050](0050-validation-errors.md)).
- Paths travel as strings. The only step argument that is not a message is the `directory` given to `translate`, a path.
- `NativeCase.data` holds adapter-specific data, never a command ([0028](0028-resource-limits-and-no-command-execution.md)).

### The case in SI

Backends receive an **`SICase`**:

- `case`: the generated `CaseFile` holding the SI form of the case. Every quantity is a plain SI number, which the schema already accepts, so the generated classes type it and no second schema is needed.
- `expressions`: for each expression, by JSON pointer, its dimension and the affine conversion `SI = scale × result + offset`.
- `case_hash`: the SHA-256 of the canonical JSON of the two, recorded in `run.json` ([0014](0014-neutral-formats-and-run-record.md)).

This amends [0049](0049-unit-conversion-rules.md): in the SI form an expression keeps only its formula. `si_scale` and `si_offset` move from the expression into `expressions`, because a case file cannot hold those keys.

## Alternatives rejected

- **A separate SI schema with its own generated classes.** Exact types (numbers only), but a second schema and code generation to keep in step with the first.
- **Stateful adapters**, with `collect()` and `diagnostics()` taking no arguments as in [0016](0016-backend-adapter-contract.md). The runner would have to keep one process alive across all steps.
- **Dataclasses with hand-written serialization.** No validation on reading, and a hand-written manifest schema.

## Consequences

- The SI form is a valid case file, but its expressions are not in SI until their conversion is applied. It must never be read back as a case file: converting it again would read a `degC` formula as kelvin. Only `SICase` carries it.
- The isolated runner (issue #15) serializes step arguments and results with `to_json`/`from_json`. Paths in messages are paths on the machine that wrote them; a runner using a container maps them.
- The manifest is deliberately small in v1: physics with boundary condition types and steady or transient, methods, mesh formats, parallel and GPU support. Mathematical characters ([0036](0036-mathematical-characterisation.md)), material models and element types are added when a check needs them.
- `case_hash` is computed from the SI form, so `50 mm` and `0.05` give the same hash.
- Contract changes that break adapters need a new contract version and an ADR. Adding an optional field to a message does not.
