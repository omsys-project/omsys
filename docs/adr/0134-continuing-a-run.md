# 0134. Going on from a run that was stopped

- Status: Accepted
- Date: 2027-01-02
- Amends: [0014](0014-neutral-formats-and-run-record.md) (what a run directory keeps), [0055](0055-solver-section.md) (`solver.time`), [0132](0132-uncertainty.md) (what a benchmark's `command` can be)

## Context

A long run that passes its wall time, or that turns out to need a later end, had to start again from nothing ([#194](https://github.com/omsys-project/omsys/issues/194)). Two questions are hard. A result that comes from two runs must show it. And a scheme such as BDF2 needs more than the last result: started from that alone it gives other numbers, without a word.

## Decision

- **`solver.time.checkpoints` chooses when a run keeps what a later one needs,** with `every` or `times`, as `output` does. The end is always one of them. Each is at the end of a step. Without it a run keeps nothing.
- **Only the latest is kept.** It is written whole before it replaces the one before, so a run that is killed while writing still has a good one.
- **`omsys run CASE --continue RUN` goes on from it:** the same argument, `continues`, of the MCP tool `run` and of a job. It makes a new run directory. The earlier run is not touched, and may have succeeded, failed, passed its wall time or been cancelled: the engine names its latest checkpoint in a file of the native case, which omsys reads however the run ended.
- **The case must state the same problem.** Only the end, the output, the checkpoints, how the equations are solved and the resources may differ, and the files it refers to must be the same. Anything else is `run.cannot_continue`, at the first value that differs.
- **The mesh is the earlier run's own,** copied, not made again. The backend must be the one that kept the checkpoint, since a checkpoint is in the backend's own form.
- **The steps are those of one run.** They are counted from the case's start, and the checkpoint holds every field the scheme needs, two steps of them for BDF2.
- **The record says so.** `continues` in `run.json` lists the runs before, the first one first, each with its directory, the digests of its record, case and checkpoint, its engine and the time it reached. The report shows them. Results start at the time of the checkpoint, and the checks judge the new run alone.
- **A backend says in its manifest that it can,** with `checkpoints` in `time_stepping`. FEniCSx can for heat conduction and for elasticity in time, on any number of MPI ranks, also another number than before.

## Alternatives rejected

- **Starting from the result files.** They hold what the user asked for, which is not what a scheme needs, and a restart from them looks right and is not.
- **Joining the results of both runs into one file.** One file would hide that two runs made it, and each run directory would no longer stand for itself.
- **Letting the case change,** such as another load from a time on. That is a new problem with an initial state from a run, and belongs in the case, where a reader sees it.
- **Keeping a checkpoint always.** It costs time and disk space at every step for most runs, which end well. The documentation of long runs recommends it.

## Consequences

- Plasticity, steps that adapt and coupled runs keep no checkpoints yet, and are refused with `backend.unsupported_time_stepping`. So are OpenFOAM and MFEM.
- A run whose omsys process was killed has no `run.json` and cannot be continued, whatever its engine kept.
- A later version of the engine may round differently. The record names the engine of each run.
- A benchmark's `command` can be `continue`: the case is run whole, and again in two runs, and the results compared at every node. [heat_transfer/continued_run](../reference/benchmarks/heat_transfer/continued_run.md) and [linear_elasticity/continued_motion](../reference/benchmarks/linear_elasticity/continued_motion.md) do so with BDF2.
