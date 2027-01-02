# 0009. MPI launching and resource hints from the first release

- Status: Accepted
- Date: 2026-12-13
- Amended by: [0128](0128-no-partitioning-preferences.md) (no partitioning preferences)

## Context

Real engineering problems run in parallel on clusters. Adding parallel resources to the schema later would be a breaking change.

## Decision

- From the first release, the orchestrator can launch backends under `mpirun` / `srun`.
- The schema carries **resource hints**: number of ranks, GPU use, partitioning preferences.
- Scheduler integrations (SLURM job templates and similar) come after the first release.

## Consequences

- Backend runners must accept a resources argument ([0016](0016-backend-adapter-contract.md)) and declare parallel support in their manifest.
- Coupled runs must launch several MPI jobs side by side, one per participant.
- CI must exercise at least a small multi-rank run.
- The schema and orchestrator support MPI from the first release, but not every backend must. A backend that runs single-process declares `parallel: false` (e.g. MFEM, [0026](0026-mfem-serial-via-pymfem.md)).
