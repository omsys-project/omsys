# 0126. Parameter sweeps

- Status: Accepted
- Date: 2027-01-02
- Amends: [0025](0025-deferred-features.md), [0060](0060-cli-commands.md) (the command `sweep`), [0063](0063-parameters-and-placeholders.md) (values from outside), [0087](0087-asynchronous-jobs.md) (a sweep can be a job)

## Context

How a result depends on a value had to be found with a script around `omsys run` ([#148](https://github.com/omsys-project/omsys/issues/148)). Cases have had `${name}` placeholders since [0063](0063-parameters-and-placeholders.md), which left setting one from outside to the first feature that needs it.

## Decision

- **`omsys sweep CASE --vary NAME=VALUES --quantity TEXT`**, the MCP tool `sweep` and `omsys start sweep` solve the case for the values given.
- **Only what the case names under `parameters` can be varied.** A name the case does not have, or has and does not use, is an error: every run would be the same.
- **Several parameters give every combination,** 1000 runs at most.
- **A quantity is written as for [`omsys study`](0106-mesh-studies.md).**
- **Every point is validated before the first is solved,** so a wrong unit in the last value costs no run.
- **Each point is a case and a run directory of its own.** The case written for it holds its values, so the record of a run says what was solved, and the run can be made again alone.
- **A point that fails does not stop the others.** Its values are null, and the sweep fails with `sweep.point_failed`. A quantity is never filled in from its neighbours.
- **The result is one table,** in `sweep.json`, `sweep.csv` and a report, written again after every point, so a sweep that is stopped keeps what it found.
- **The points run one after the other.** Each may use all the processors its `resources` ask for.

## Alternatives rejected

- **`omsys run --set NAME=VALUE`.** The case file is the record of what was asked. A sweep of one value does the same and writes the case it solved.
- **Varying any place of the case by its pointer,** as a benchmark's `refinement` does. It would change values the author did not mean to vary, and the names are easier to read.
- **Fitting a curve through the points.** omsys reports what was solved.

## Consequences

- Restart, optimisation and uncertainty quantification each have an issue of their own.
- Ranks, element orders and expressions cannot be varied, since no placeholder can stand there.
