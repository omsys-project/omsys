# Verification benchmarks

A benchmark checks a backend against a reference. `omsys verify` runs its case once, or at several refinement levels, measures each result and reports every rule as passed or failed ([ADR 0062](../adr/0062-verification-harness.md), [ADR 0071](../adr/0071-benchmarks-for-every-end-to-end-check.md)).

```bash
omsys verify benchmarks/heat_transfer/manufactured_square.yaml --backend fenicsx
omsys verify benchmarks/heat_transfer/manufactured_square.yaml --backend mfem --json
```

The runs go into `runs/<benchmark name>-<n>` unless `--output` names a new directory: one run directory per level, `level-1`, `level-2` and so on, each with its `run.json` and report. Measuring results needs numpy and h5py, the `verify` extra (`pip install 'omsys[verify]'`).

## Benchmarks

Each benchmark has a page, generated from its file, with its problem, inputs, reference, levels, rules and source: see [benchmarks](benchmarks/index.md). CI runs every benchmark on every engine that can run it, and a coupled one no engine solves alone on the two that do; an engine that cannot, such as MFEM for a transient case, must refuse it ([ADR 0071](../adr/0071-benchmarks-for-every-end-to-end-check.md)). Every check omsys makes of its computed numbers is one of these benchmarks.

The [square benchmark](benchmarks/heat_transfer/manufactured_square.md) is also the acceptance case of milestone M1. [`tests/acceptance/test_first_solve.py`](https://github.com/omsys-project/omsys/blob/main/tests/acceptance/test_first_solve.py) runs it in CI as a person would, with `omsys check` and `omsys verify --json` as separate processes. It runs it again as an agent would, in a scripted MCP session with `omsys mcp` over stdio: `catalog`, `check`, `verify` and `report`.

[NAFEMS LE1](benchmarks/linear_elasticity/nafems_le1.md) is the acceptance case of milestone M2. [`tests/acceptance/test_same_model_two_engines.py`](https://github.com/omsys-project/omsys/blob/main/tests/acceptance/test_same_model_two_engines.py) compares it on FEniCSx and MFEM with `omsys compare`, then asks MFEM to run the same case on 4 processes, which it must refuse, suggesting FEniCSx. It does both through the command line and through a scripted MCP session.

The [lid-driven cavity](benchmarks/incompressible_flow/ghia_cavity.md) is the acceptance case of milestone M4. [`tests/acceptance/test_lid_driven_cavity.py`](https://github.com/omsys-project/omsys/blob/main/tests/acceptance/test_lid_driven_cavity.py) asks FEniCSx and MFEM to check it, which they must refuse, suggesting OpenFOAM, then verifies it on OpenFOAM against Ghia et al. It also dry-runs, runs and queries the case with `--backend auto`, which must choose OpenFOAM. It does all of this through the command line and through a scripted MCP session.

[preCICE's flow over a heated plate](benchmarks/coupled/heated_plate.md) is the acceptance case of milestone M5. [`tests/acceptance/test_heated_plate.py`](https://github.com/omsys-project/omsys/blob/main/tests/acceptance/test_heated_plate.py) has OpenFOAM and FEniCSx each refuse to solve it alone, then starts its verification on both as a [job](cli.md#jobs), follows it while it runs, and compares the interface temperature with preCICE's. It does this through a scripted MCP session and through the command line.

## Benchmark files

A benchmark file follows the schema `omsys-benchmark/v1`, which `omsys schema benchmark` prints:

```yaml
benchmark: omsys-benchmark/v1
title: Steady heat conduction on the unit square, manufactured solution
problem: |
  Steady heat conduction with unit conductivity on the unit square ... (Markdown, with
  TeX math between $ signs)
source: >-
  P. J. Roache, "Code verification by the method of manufactured solutions",
  J. Fluids Eng. 124(1), 4-10, 2002.
case: manufactured_square.case.yaml
exact:
  temperature: "1 + sin(pi*x)*cos(pi*y)"
refinement:
  pointer: /mesh/size
  values: [0.0625, 0.03125, 0.015625]
rules:
  - rule: convergence_rate
    field: temperature
    norm: l2
    expected: 2
    tolerance: 0.1
    reason: linear Lagrange elements converge at second order in the L2 norm
```

- **`problem`:** the problem in Markdown, with TeX math between `$` signs: the governing equation, how the source and boundary values follow from the reference, and why each expected rate or tolerance holds.
- **`case`:** the case file, relative to the benchmark file. Relative paths inside the case resolve against the case's own folder, as in an ordinary run.
- **A reference, exactly one of:**
    - **`exact`:** the exact solution of each result field, closed-form or manufactured, as an [expression](expressions.md) of x, y, z and t in SI units (m, s), giving the field's SI unit (K for temperature). A field with several components takes a list, one expression per component as the result file holds them: 3 for a vector and 9 for a tensor, in 2D as in 3D. It is evaluated at the time of the step measured.
    - **`experimental`:** measured data in a file next to the benchmark (`data`), with its `source` (`authors`, `title`, `publication`, `year`, and a `doi` or a `url`), its `location` in the source (a table or a figure), its `uncertainty` and its `licence`, which must allow the data to be redistributed in the repository. The schema refuses an experimental reference without them. The rule comparing results with data at measured points does not exist yet, so an experimental benchmark is valid against the schema but cannot be verified.
    - **`published`:** the target values a standard benchmark publishes, such as NAFEMS LE1. It gives the `source` (`authors`, `title`, `publication`, `year`, and a `doi` or `url` when there is one) and the `values`: each with a `name`, its `field`, the `component` as the result file holds them (left out for a field of one component), the `point` in metres, which must be a node of the mesh, the `value` in the field's SI unit (not 0) and its `location` in the source ([ADR 0072](../adr/0072-published-benchmark-values.md)). It gives `profiles` as well, or instead: each with a `name`, `field`, `component` and `location`, its `points`, which need not be nodes, and one of the `values` per point, 0 allowed ([ADR 0085](../adr/0085-published-profiles.md)).
- **`refinement`, optional:** the JSON pointer of a value the case sets, and the values to run it with, one run each. Without it, the case runs once as written.
- **`command`, optional, in place of `refinement`:** a command that makes its result from many runs, with its settings. [`uncertainty`](cli.md#uncertainty) takes `vary`, `quantities`, `samples` and `seed` ([ADR 0132](../adr/0132-uncertainty.md)), and [`optimise`](cli.md#optimisation) `vary`, `minimise` or `maximise`, `subject_to`, `runs` and `tolerance` ([ADR 0133](../adr/0133-optimisation.md)). `continue` takes a time, `stop`: the case is run whole, and again in two runs with a stop at that time, and its result has the largest difference between the two at a node, `/fields/<field>/difference` ([ADR 0134](../adr/0134-continuing-a-run.md)).
- **`rules`:** each with its tolerance and the reason for it. Changing a tolerance needs review ([ADR 0032](../adr/0032-benchmark-tolerances.md)).
- **`source`:** where the reference and the expected behaviour come from.

## Rules

| Rule | Passes when |
|---|---|
| `convergence_rate` | The L2 error falls at `expected` ± `tolerance` between every two consecutive levels, against the mesh |
| `temporal_rate` | The L2 error at the last step falls at `expected` ± `tolerance` between every two consecutive levels, against the time step |
| `max_error` | At every level, the error is at most `tolerance`, in the field's SI unit |
| `point_value` | At every level, the field at a published value's point differs from it by at most `tolerance`, relative to it |
| `profile` | At every level, the field at every point of a published profile differs from the value there by at most `tolerance`, in the field's SI unit |
| `mesh_study` | A [mesh study](cli.md#mesh-studies) of `quantity` over the levels observes the order `expected` ± `tolerance`, and holds the exact `value` within its grid convergence index |
| `result` | The number at `pointer` in the result of the `command` is `expected` ± `tolerance`, in SI units |

The rate between two consecutive levels is

```text
rate = log(e1 / e2) / log(h1 / h2)
```

- **`convergence_rate`:** h = cells^(−1/dimension), with the cells of the mesh made, not the value set at the pointer. Each level must have more cells than the one before.
- **`temporal_rate`:** h is the level's time step, the SI value its run record shows for `/solver/time/step`. Each level must have a shorter step than the one before.

`mesh_study` needs three levels or more. Its `value` is in SI units and follows from `exact`.

A benchmark with a `command` has only `result` rules, and one without it none. The command runs once, as one level, into `level-1/`.

`max_error` takes a `norm`, and an optional `time` in seconds, the time of the step to measure; without it, the last step:

- **`nodal`:** the largest difference over all nodes and components. It reads cells of any order.
- **`l2`:** the L2 norm, in the field's unit times m^(dimension/2).
- **`in_time`:** for a state of a [dynamic system](dynamic-systems.md), the largest difference over all written times, or the one at `time`.

`point_value` names a published `value`, and takes an optional `time` like `max_error`. It reads the value written at the node at the point, without interpolating, and refuses a result with no node there. A benchmark with a `published` reference has only `point_value` and `profile` rules, and one with `exact` neither. Its tolerance cites where it comes from: the band the source allows, or, where the source states none, the errors measured on the engines at that mesh.

`profile` names a published `profile`, and takes an optional `time` too. It interpolates the result in the cell that holds each point, as `omsys query RUN probe` does, and refuses a point outside the mesh. Its tolerance is not relative, since a profile may cross 0; its reason cites where it comes from, as for `point_value`.

Every rule on a [case of several physics blocks](coupling.md) names the physics block it measures, as in `block: plate`. The cells of a level are those of all its meshes. A rule on any other case has no `block`. The results of `omsys verify` and `omsys compare` name it too.

To check that several rank counts give the right answer, refine over `/resources/ranks` and give a `max_error` rule: every rank count must meet it.

The L2 norm is the integral of the squared difference over the domain, on the result as written: values at the nodes of triangles, quadrilaterals, tetrahedra or hexahedra of order 1 or 2, interpolated in each cell by its own shape functions, over all components of the field. Other results are refused with `verify.unsupported_result`, as is a file without a step at the `time` asked for.

## Results

`omsys verify --json` returns, under `result`:

- **`status`:** `passed` when every rule passed and no error was found, otherwise `failed`, with exit code 1.
- **`levels`:** each level's value (null when the benchmark runs once), run directory, run status, dimension, cells and nodes.
- **`rules`:** each rule's status and the error at every level (null where it could not be measured). The rate rules add the rate between each two levels; `max_error` adds the `time` it measured at (null for the last step). `profile` adds the value at each point and, in `worst`, the point with the largest difference.

A rule that cannot be evaluated fails: a level whose run failed (`verify.level_failed`), levels that do not refine (`verify.not_refined`) or a result that cannot be measured (`verify.unsupported_result`) each fail the benchmark, with a `verify.rule_failed` issue for every rule they affect. See [error codes](errors.md).

## Comparing backends

`omsys compare` runs one benchmark on two backends or more, each into a folder of its own, and judges each by the benchmark's rules as `omsys verify` does ([ADR 0073](../adr/0073-comparing-backends.md)). It writes:

- **`comparison.json`:** the command's result. It holds each backend's name, its engine as its first run recorded it, its verification result and status. For each rule, it holds what each backend measured (the values, errors or rates of its rule result) and the spread: the largest value less the smallest over the backends, at each level or, for a rate, between each two levels.
- **`comparison.md` and `comparison.html`:** the report, generated from `comparison.json` alone.

The spread is reported, never judged. Each engine has its own discretisation error, so two engines that differ are not a failure ([ADR 0032](../adr/0032-benchmark-tolerances.md)). The comparison passes when every backend meets the benchmark's rules, and fails when one does not, or refuses the case: name the backends that can run it.

```bash
omsys compare benchmarks/linear_elasticity/nafems_le1.yaml --backend fenicsx --backend mfem
```
