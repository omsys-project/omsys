# 0130. Dynamic systems: ordinary differential equations as a problem kind

- Status: Accepted
- Date: 2027-01-02
- Amends: [0035](0035-problem-kinds.md), [0051](0051-backend-contract-v1.md), [0075](0075-querying-results.md)

## Context

[0035](0035-problem-kinds.md) reserved kinds of problem besides `field` ([#149](https://github.com/omsys-project/omsys/issues/149)). Many engineering questions have no geometry: a mass on a spring, a tank that fills, a reaction, a controller. They are ordinary differential equations, and a wrong unit or a solver setting that is too loose spoils them as easily as a field problem.

## Decision

- **`problem.kind: dynamic_system`**, explicit ordinary differential equations of first order. The case gives `system.states`, each with its `initial` value and its `rate`, `system.constants` with units, and `solver` with the time and a tolerance. An equation of second order is written as two.
- **Each kind has a JSON Schema of its own**, chosen by `problem.kind`, in the same schema version `omsys/v0.1`. Nothing changes for cases of the kind `field`. `omsys schema dynamic_system` prints the new one.
- **Rates are data**, in the grammar of expressions ([0056](0056-expression-parser-and-tree.md)) with the states, the constants and `t`. Nothing in them is run as code.
- **The dimension of every rate is checked** against its state over time, and so is what is added up in it. Temperatures are given in K.
- **A state that starts from 0 needs a `scale`.** The tolerance is relative to the size of each state, and 0 says nothing about it.
- **The contract gains a field and a step.** A manifest lists the `kinds` a backend solves, `field` when it says nothing, and a backend that lists `dynamic_system` has the step `integrate`. Every other backend refuses the kind with `backend.unsupported_kind`.
- **The `fenicsx` backend solves them**, with PETSc's adaptive, implicit Runge-Kutta method of order 5 and exact derivatives of the rates. PETSc is in its environment already. An implicit method solves stiff and other systems alike, so there is no method to choose.
- **Every system is solved twice**, the second time with a tolerance ten times tighter and twice as many output times, so that the two runs cannot take the same steps. The results are those of the second. The largest change of each state, over its largest size, is the check `tolerance`; above 1e-3 the run ends with `check.depends_on_tolerance`.
- **The result is `results/states.csv`**, in SI, and the run record gives its fields the location `time`. The query `history` reads a state with its extremes and mean; queries in space refuse it. A sweep measures `final`, `max`, `min` and `mean`. A benchmark compares with the norm `in_time`.

## Alternatives considered

- **SUNDIALS**, which [0035](0035-problem-kinds.md) named. It would be a further environment to build, install and test, and PETSc's methods solve these systems well.
- **SciPy in the core.** It would put a solver into the core, which has none ([0021](0021-layered-architecture.md)).
- **One schema with a choice at the top.** Messages about a wrong key would have to say which of two forms was meant, and the generated classes of every field problem would change.
- **Differential-algebraic systems.** They need consistent initial values and an index that omsys would have to check. They can be added later.
- **A default scale of 1.** It would be right for some units and wrong for others, without a word.

## Consequences

- omsys checks units and how much the result depends on the tolerance. It does not check that the equations describe the real object.
- A chaotic system fails the check once the two runs have drifted apart, which is the truth about its states at that time. Averages of such a system cannot be had from omsys yet.
- A pulse in `t` that is much shorter than the time between two results can be stepped over by both runs, and the check `tolerance` then passes on a wrong result. No finite number of looks at a rate excludes this. The record of a system whose rates use `t` lists it among the assumptions, and the reference page says how to choose `every`.
- There is no balance check, no mesh, no report pictures, and `omsys study` refuses a dynamic system.
- Three benchmarks with exact solutions: a damped oscillator, growth up to a limit, which is not linear, and a stiff relaxation.
