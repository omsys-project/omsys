# 0133. Optimisation over a case's parameters

- Status: Accepted
- Date: 2027-01-02
- Amends: [0025](0025-deferred-features.md), [0040](0040-out-of-scope-platform-services.md) (OpenMDAO), [0060](0060-cli-commands.md) (the command `optimise`), [0062](0062-verification-harness.md) (`command: optimise`), [0087](0087-asynchronous-jobs.md) (it can be a job)

## Context

Finding the value that makes a quantity smallest took a script around `omsys run` ([#195](https://github.com/omsys-project/omsys/issues/195)). [0126](0126-parameter-sweeps.md) solves a case for given values of its parameters and measures quantities. What is missing is the choice of the next point. [0040](0040-out-of-scope-platform-services.md) planned OpenMDAO.

Each point is a mesh and a solve, so the search must need few of them. The mesh changes with a size, so the values have small errors that change from point to point, and there are no derivatives.

## Decision

- **`omsys optimise CASE --vary NAME=LOW, HIGH --minimise TEXT --subject-to TEXT`**, the MCP tool `optimise` and `omsys start optimise`. The case stays one problem with one answer; `problem.kind: optimisation` stays reserved ([0035](0035-problem-kinds.md)).
- **One objective,** `--minimise` or `--maximise`: a quantity, or a parameter varied, such as a thickness.
- **Constraints** are a quantity, `<=` or `>=`, and a value with its unit. The best point meets every one as solved, without a tolerance.
- **One to six parameters, each between two limits.**
- **The search is omsys's own,** some hundred lines. It starts in the middle of the limits. Around the best point it fits a quadratic to the nearest points solved, for the objective and for each constraint, and tries the best place of that. When that is no better it tries one step along directions at right angles, both ways. The step doubles after an improvement and halves without one.
- **It ends when the step is below `--tolerance`,** 0.01 of each range by default. When it makes its `--runs` first, 100 by default, that is the error `optimise.not_converged`, with the best point so far.
- **Each point is one of [0126](0126-parameter-sweeps.md),** with a case and a run directory of its own. The case is checked in the middle and at each limit before the first run.
- **A point that fails is gone around, with the warning `optimise.point_avoided`.** When the first one fails the command ends.
- **No point that meets the constraints is an error,** `optimise.infeasible`, and there is no best point.
- **A parameter at one of its limits is named** in `at_limit`, since a better value may lie past it.
- **The same case gives the same search.** Nothing in it depends on time or on a seed.

## Alternatives rejected

- **OpenMDAO,** as [0040](0040-out-of-scope-platform-services.md) planned. Its strength is derivatives through coupled models, which omsys does not have. Without them it hands the work to SciPy's searches, for a large dependency.
- **SciPy's COBYLA or Nelder-Mead.** SciPy is not a dependency of the core, which has NumPy only to read results. Neither can go around a point that fails, and Nelder-Mead takes no constraints.
- **A search of the whole range,** such as an evolutionary one. It takes thousands of runs.
- **Penalties for constraints.** The size of a penalty is one more choice, and the best point may pass the constraint a little.

## Consequences

- The result is the best point near where the search went. It does not show that there is none better elsewhere. Narrower limits, or a sweep first, say more.
- Values that need whole numbers, such as a number of fins, cannot be varied.
- The best point is only as good as its mesh. `omsys study` on that point says how good.
- [heat_transfer/critical_radius](../reference/benchmarks/heat_transfer/critical_radius.md) has its optimum between the limits, and [heat_transfer/insulation_thickness](../reference/benchmarks/heat_transfer/insulation_thickness.md) on a constraint.
