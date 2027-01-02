# 0132. Uncertainty from uncertain parameters

- Status: Accepted
- Date: 2027-01-02
- Amends: [0025](0025-deferred-features.md), [0040](0040-out-of-scope-platform-services.md) (OpenTURNS), [0060](0060-cli-commands.md) (the command `uncertainty`), [0062](0062-verification-harness.md) (`command` and the rule `result`), [0087](0087-asynchronous-jobs.md) (it can be a job)

## Context

A conductivity known to 5 % gives a temperature known to some other share, and omsys did not say which ([#196](https://github.com/omsys-project/omsys/issues/196)). [0126](0126-parameter-sweeps.md) solves a case for given values of its parameters and measures quantities. What is missing is the choice of the values and the statistics. [0040](0040-out-of-scope-platform-services.md) planned OpenTURNS for both.

## Decision

- **`omsys uncertainty CASE --vary NAME=DISTRIBUTION --quantity TEXT`**, the MCP tool `uncertainty` and `omsys start uncertainty`. The distributions stand in the command, not in the case: the case is one problem with one answer.
- **Three distributions:** `normal(MEAN, DEVIATION)`, `uniform(LOW, HIGH)` and `lognormal(MEDIAN, DEVIATION OF THE LOGARITHM)`. Both values of the first two have the same unit. The parameters are independent of each other.
- **The samples are a Latin hypercube** (McKay, Beckman and Conover, 1979): each distribution is cut into as many equally likely parts as there are samples, and each part is drawn from once. The mean of as many samples is nearer than with plain random ones. 50 samples by default, 10 to 1000.
- **The seed is part of the record,** 1 by default, and the same seed draws the same samples.
- **Each sample is a point of [0126](0126-parameter-sweeps.md):** validated before the first is solved, with a case and a run directory of its own.
- **A sample that fails ends the command without statistics.** Those of the others would leave out the part of the distribution that fails, which is often the one that matters.
- **Given for each quantity:** the mean with its standard error, the standard deviation, the smallest and largest value, the 5 %, 50 % and 95 % percentiles, and the correlation with each parameter.
- **The standard error is the standard deviation over the square root of the number of samples.** That is the error of plain random samples; a Latin hypercube's is at most about that large.
- **No new dependency.** Python's standard library has the normal distribution, its inverse and the correlation.
- **A benchmark can name a `command`** in place of a `refinement`, and its `result` rules compare a number of that command's result with its exact value. [heat_transfer/uncertain_wall](../reference/benchmarks/heat_transfer/uncertain_wall.md) checks the statistics this way.

## Alternatives rejected

- **OpenTURNS,** as [0040](0040-out-of-scope-platform-services.md) planned. It is a large dependency, under the LGPL, for what takes a few lines here. It stays the choice for what this leaves out: dependent parameters, rare events, and surrogate models.
- **Distributions in the case file.** Every backend and every check would have to say what a distribution means in one run.
- **Statistics without the samples that failed.** See above.
- **A default distribution from a percentage.** The user knows the distribution or does not; omsys does not make one up.

## Consequences

- The spread comes from the given parameters alone. The error of the mesh, of the model and of parameters not named is not in it.
- The correlation says how well a line describes the dependence. It misses one that rises and falls.
- Percentiles beyond 5 % and 95 % are not given: 50 samples say little of them.
