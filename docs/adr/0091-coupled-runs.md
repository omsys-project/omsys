# 0091. How a coupled case is run

- Status: Accepted
- Date: 2027-01-01
- Refines: [0018](0018-generated-precice-config.md), [0052](0052-isolated-runner.md), [0053](0053-limits-configuration.md), [0058](0058-run-directory-and-record.md), [0067](0067-capability-manifest-platforms-and-characters.md), [0089](0089-coupling-section.md), [0090](0090-precice-configuration.md)

## Context

A coupled case needs two engines at the same time, each in its own environment and possibly on several MPI ranks. Each waits for the other in every time step, so when one dies the other waits without end. Milestone task M5-3 runs them.

So far a run has one mesh, one backend and one set of diagnostics, and the queries, the report and the checks after the solve read them from its record.

## Decision

### Each physics block is a run of its own

- **A block's run has a whole run directory,** `RUN/blocks/<block>/`, with its `run.json`, mesh, native case, steps, results and report. Everything that reads a run reads a block's without a change.
- **`RUN/run.json` joins them.** It has two new keys: `blocks`, with each block's folder, status, backend and mesh size, and `coupling`, with the settings applied, who chose each, and the iterations preCICE counted. Its `issues` and `results` are those of both blocks. `mesh`, `backend` and `diagnostics` are null. The keys are additions, so the record stays `omsys-run/v1`.
- **`omsys query RUN KIND --block NAME`** asks about one block. Without a block, only `contents` is answered.

### The backend contract

- **A backend gets one physics block,** as before, in a case without a `coupling` section. JSON pointers and the case's hash stay those of the whole case.
- **`SICase.coupling` tells it its part:** the interface, the fields it takes and gives with preCICE's names for them, the number of time steps, and the configuration file. It is absent for any other case.
- **The manifest says what part it can play,** for each physics: the fields it takes, the fields it gives, and whether the other solver must connect to it. A manifest without it means the backend cannot be coupled (`backend.unsupported_coupling`). The addition is optional, so the contract stays `omsys-backend/v1`.
- **The same backend can solve both blocks,** or each its own: `--backend plate=fenicsx,block=mfem`. With `auto`, omsys chooses for each block by the rules of [0079](0079-backend-auto.md).

### Running

- **All checks come before any mesh, and both meshes before any solver.** When one block is refused, nothing of the other runs.
- **Both solvers run at once,** each step a worker process as before. When one fails, omsys stops the other within about a second, with every process it started. The stopped block records `run.other_block_stopped`; the coupled run reports the cause.
- **The limits hold for the run as a whole:** one job slot, one wall time and one disk limit. Each solver runs on `resources.ranks` ranks, and their sum is held to the limit.
- **A solver that cannot connect out listens.** OpenFOAM's container has no network. omsys gives the configuration a free port, and that solver waits there. Two such solvers cannot be coupled.
- **A strong coupling whose solvers do not agree** in some time step fails the run with `run.coupling_not_converged`.
- **`--retry-alternatives` is refused** for a coupled case (`run.no_coupled_retry`). Which of two solvers to change after a failure is not a question [0080](0080-solver-choices-and-retries.md) answers.

## Alternatives rejected

- **One record with two of everything.** Every reader of a record would have to change, and a block could not be looked at alone.
- **A backend that gets both blocks.** Each backend would then have to take the other's block out again.
- **Starting both solvers under one `mpiexec`.** They live in different environments, with different MPI libraries.
- **Leaving it to preCICE to notice a dead solver.** It does not while it waits for a connection.

## Consequences

- No installed backend takes part yet. The launch is tested with stand-ins that wait for each other, so a launch one after the other would never end. The first real participant, FEniCSx, comes next, with its benchmark ([0092](0092-fenicsx-in-a-coupled-run.md)).
- Two blocks with the same file as their geometry are meshed separately, so their points on the interface need not match. preCICE maps between them.
