# 0078. Dry runs: the size of a case without solving it

- Status: Accepted
- Date: 2026-12-18
- Refined by: [0082](0082-supports-checked-on-the-mesh.md)
- Amended by: [0104](0104-the-problem-in-words.md) (the problem in words)
- Refines: [0044](0044-simulator-for-agents.md), [0051](0051-backend-contract-v1.md), [0060](0060-cli-commands.md), [0076](0076-diagnostics-measured-alike.md)

## Context

Milestone task M3-4 asks for a dry run: the mesh size and the number of unknowns of a case, without solving it, matching what the real run would report. An agent that writes a case needs to know how large it is before it spends a solve on it, and to see whether a finer mesh or a second order is affordable.

The mesh alone does not give the unknowns. On NAFEMS LE1 the mesh has 10578 nodes, while both engines solve for 21154 displacement unknowns, not 2 × 10578. Each engine numbers its unknowns its own way, as elements, orders and projections require. Only the engine can count them, and only by setting up its systems.

## Decision

- **The backend counts.** `Resources` gains `count_only`. A backend asked for it translates and runs as usual, but its engine only sets up each system the case needs, reports its unknowns in `Diagnostics.dofs`, as a run does ([0076](0076-diagnostics-measured-alike.md)), and writes no results. Its diagnostics report no convergence and no reactions, and `converged` is null: nothing was solved. FEniCSx counts the function spaces of the solve, over all ranks, and those of the stress projections; MFEM counts its scalar space and the copies of it each field uses. Each engine's run and count use the same spaces.
- **Manifests say whether a backend can.** `Manifest` gains `dry_run`, false by default. Both fields are optional, so the contract stays `omsys-backend/v1`. A backend without it is refused with `run.dry_run_unsupported`, before meshing; omsys never estimates the count itself, and never sends `count_only` to a backend that would ignore it and solve.
- **A dry run takes a run's path.** The case is validated, checked against the backend's manifest and the limits, given a job slot, meshed and translated as for `omsys run`, with the same refusals and codes. The engine reads the mesh and makes the checks that need no values, as the run does: boundaries missing from the mesh, unsupported elements, and supports that leave an axis free. It cannot make the checks that need the values it would assemble or the solution: a value that is not finite or a temperature below absolute zero, a solver that fails, and the checks after the solve. A dry run that is counted can still be refused or fail when run. No results are collected, kept or checked.
- **It leaves nothing behind.** All of it happens in a temporary directory, removed afterwards; no run directory and no `run.json` are written. A dry run is not a run of the case, and a record with the status `succeeded` and no results would mislead. Issues do not point into the removed directory.
- **What it returns.** `omsys dry-run CASE [--backend NAME] [--wall-time TIME]` and the MCP tool `dry_run` return the status, `counted` or how a run would have ended (`invalid`, `refused`, `failed`), the backend, the mesh's dimension, nodes and cells, and the unknowns of each system, by the field it solves for. A backend that offers dry runs but counts nothing fails with `run.not_counted`.

## Alternatives rejected

- **omsys estimates the unknowns from the mesh.** Nodes times components is wrong on LE1 already, and wrong for every engine that numbers its unknowns differently; omsys reports only numbers an engine computed.
- **`omsys run --dry-run`.** A run's output is a run directory and its record; a dry run's is a count. One command with two outputs would make its output schema depend on a flag.
- **A `run.json` with a status of its own.** Every reader of run records, the report and `query` would have to handle a run without results.
- **A new contract method, `count(native, resources)`.** It would repeat `run` and its wall time, its process handling and its diagnostics; a field of `Resources` reuses them.

## Consequences

- A dry run costs meshing and setting up the engine, not solving: for LE1, `omsys dry-run` took 2.2 s on FEniCSx and 3.2 s on MFEM on one Apple-silicon laptop, start-up of both environments included.
- A third-party backend gains dry runs by setting `dry_run` and honouring `count_only`; until then, it refuses them with a coded error.
- The count is that of the run's systems; it does not foresee the solver's memory or time.
