# 0052. The isolated runner: one worker process per step, files in and out

- Status: Accepted
- Date: 2026-12-13
- Amended by: [0057](0057-fenicsx-backend.md) (the runner stops a step's process group), [0081](0081-stopping-engines-and-malformed-input.md) (it asks the step to stop first), [0097](0097-engines-end-with-omsys.md) (the worker's standard input)
- Refines: [0012](0012-isolated-backend-runners.md)

## Context

[0012](0012-isolated-backend-runners.md) runs each backend in its own environment, talking to the core through a serializable protocol. [0051](0051-backend-contract-v1.md) makes every step stateless with JSON messages. This ADR fixes how a step runs elsewhere (milestone task M1-7).

## Decision

- **One worker process per step.** The runner starts `python -m omsys.pipeline.internal.worker REQUEST RESPONSE` with the environment's command prefix: for example `pixi run -e fenicsx python`, `conda run -n NAME python`, or a container's `python` later. The backend's environment has omsys installed, since adapters depend on it.
- **Files in and out.** Each step gets its own directory, numbered in order (`01-capabilities`, `02-validate`, ...), holding:
  - `request.json`: the backend's factory as `module:attribute`, the step, and its arguments;
  - `response.json`: the step's result, or the exception it raised with its traceback;
  - `log.txt`: the worker's standard output and error.

  The directories stay after the run, so every step can be inspected and replayed.
- **The backend reference is checked** against `module:attribute` before the worker starts. It is passed as data, never through a shell ([0028](0028-resource-limits-and-no-command-execution.md)).
- **The exit status is recorded** for every step, with its duration.
- **Failures get stable codes:**
  - a step that raises: `runner.step_raised`;
  - a process that ends without a response, such as a broken environment or a crash: `runner.no_response`;
  - a step that runs past its time limit and is stopped: `runner.timeout`. `run` is limited by the run's wall time.
- **A failed engine run is not a runner failure.** The engine's non-zero exit comes back in `RunOutcome` and is reported as `backend.run_failed` ([0051](0051-backend-contract-v1.md)).
- **`RemoteBackend`** implements the backend contract by sending each step through the runner, so the rest of the pipeline is the same wherever a backend runs.

## Alternatives rejected

- **One long-lived worker per backend, talking over a pipe.** Saves a process start per step, but the steps are seconds to hours long, and a crash would lose the state of every later step.
- **Passing messages on standard input and output.** Engines and libraries print to standard output, which would corrupt the messages.

## Consequences

- Six process starts per run, a few seconds at most.
- Containers need path mapping between host and container (noted in [0051](0051-backend-contract-v1.md)); the first container runner adds it.
- Steps can be retried or resumed from the files of earlier steps. Nothing does that yet.
