# 0012. Isolated backend runners by default

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0058](0058-run-directory-and-record.md) (environments identified by their package lists)
- Refined by: [0052](0052-isolated-runner.md) (one worker process per step)

## Context

Engines often can't share one environment: dolfinx, PyMFEM and OpenFOAM pin different PETSc and MPI builds. This is the same dependency conflict that ruled out a single C++ binary ([0004](0004-python-core.md)), one level up.

## Decision

- **Default:** each backend runs in its own environment (conda environment or Docker/Apptainer container). The core starts a *runner* inside it and talks to it through a serializable protocol. Bulk data moves as files (neutral mesh in, neutral results out); live coupling goes through preCICE between processes.
- **Optimisation:** when a backend can be imported in the current environment, it may run in-process. This applies to every backend equally; no backend is in-process by design.
- Each run records the exact environment used for each backend (container image digest or lockfile) in the run record ([0014](0014-neutral-formats-and-run-record.md)).

## Alternatives rejected

- **Everything in one Python environment, in-process.** Simple, but breaks with two or three backends.

## Consequences

- The backend contract ([0016](0016-backend-adapter-contract.md)) must be serializable: every input and output can cross a process boundary.
- Reproducibility is concrete: a run can be repeated with the same environments.
- Process start-up adds overhead per run, acceptable for simulation workloads.
