# 0068. A refusal names the backends that can run the case

- Status: Accepted
- Date: 2026-12-14
- Refines: [0008](0008-capability-manifests-fail-fast.md)

## Context

[0008](0008-capability-manifests-fail-fast.md) says an unsupported model is rejected with an error that names the unsupported items and lists the installed backends that *can* run it. Today the capability check reports what is unsupported (`backend.unsupported_*`, each with the values that backend does accept in `alternatives`) but not which other backend would take the case.

An agent asking MFEM for four MPI ranks, the acceptance case of milestone M2, should learn from the error alone that FEniCSx can run it. That is milestone task M2-3, part of the agent interface ([0044](0044-simulator-for-agents.md)).

## Decision

- When the chosen backend's manifest refuses a case, the refusal gets one more issue, `backend.cannot_run`:
  - at the root pointer;
  - `found` is the chosen backend;
  - `alternatives` lists, sorted, the installed backends whose manifest accepts the case;
  - `fix` says to choose the first.
  `found` and `alternatives` are names as `--backend` (and the MCP `backend` argument) takes them, the names backends are installed under.
  With none, its message says that no other installed backend can, and `alternatives` is empty.
- "Accepts" means the same manifest check the chosen backend failed ([0067](0067-capability-manifest-platforms-and-characters.md)): physics, boundary conditions, analysis, character, platform, ranks and GPU.
  - The other backends' own `validate` and the limits are not run, so a listed backend can still refuse later for a reason only it knows.
  - The limits apply to every backend alike.
- The other manifests are read only after a refusal, from each backend's own environment. Any refusal by the manifest counts, a contract mismatch included.
  - A backend that cannot describe itself is left out, since it could not run the case: its environment does not start, its step fails, or its manifest is not one this omsys reads.
  - In a run, the queries share what is left of the run's wall time ([0065](0065-trusted-input-files-and-whole-run-limits.md)); outside a run, each may take the usual query time of two minutes. They are not recorded as steps of the run.
- `omsys check --backend`, `omsys run` and their MCP tools give the issue. A refused run records it in `run.json` with the others.

## Alternatives rejected

- **List capable backends on every `check`.** Starting each backend's environment costs seconds; doing it only on refusal keeps the common path fast.
- **Put the alternatives on each `backend.unsupported_*` issue.** Their `alternatives` already hold the values the backend accepts, such as the boundary condition types; mixing in backend names would make the field mean two things.

## Consequences

- `verify` does not yet name alternatives; a refused level is reported with the run's issues.
- `--backend auto` ([0037](0037-automatic-backend-and-solver-selection.md), M3) can choose among the same capable backends.
