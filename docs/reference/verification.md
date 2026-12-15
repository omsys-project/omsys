# Verification benchmarks

A benchmark checks a backend against an exact solution. `omsys verify` runs its case at several refinement levels, measures each result and reports every rule as passed or failed ([ADR 0062](../adr/0062-verification-harness.md)).

```bash
omsys verify benchmarks/heat_transfer/manufactured_square.yaml --backend fenicsx
omsys verify benchmarks/heat_transfer/manufactured_square.yaml --backend mfem --json
```

The runs go into `runs/<benchmark name>-<n>` unless `--output` names a new directory: one run directory per level, `level-1`, `level-2` and so on, each with its `run.json` and report. Measuring results needs numpy and h5py, the `verify` extra (`pip install 'omsys[verify]'`).

## Benchmarks

| Benchmark | Checks |
|---|---|
| [`heat_transfer/manufactured_square.yaml`](https://github.com/omsys-project/omsys/blob/main/benchmarks/heat_transfer/manufactured_square.yaml) | Steady heat conduction with linear elements on the unit square: the L2 error converges at rate 2 ± 0.1 |

The square benchmark is also the acceptance case of milestone M1. [`tests/acceptance/test_first_solve.py`](https://github.com/omsys-project/omsys/blob/main/tests/acceptance/test_first_solve.py) runs it in CI as a person would, with `omsys check` and `omsys verify --json` as separate processes. It runs it again as an agent would, in a scripted MCP session with `omsys mcp` over stdio: `catalog`, `check`, `verify` and `report`.

## Benchmark files

A benchmark file follows the schema `omsys-benchmark/v1`, which `omsys schema benchmark` prints:

```yaml
benchmark: omsys-benchmark/v1
title: Steady heat conduction on the unit square, manufactured solution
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

- **`case`:** the case file, relative to the benchmark file. Relative paths inside the case resolve against the case's own folder, as in an ordinary run.
- **`exact`:** the exact solution of each result field, as an [expression](expressions.md) of x, y, z and t in SI units (m, s), giving the field's SI unit (K for temperature). It is compared with the last time step written, at that step's time.
- **`refinement`:** the JSON pointer of a value the case sets, and the values to run it with, one run each. Each value must give a mesh with more cells than the one before.
- **`rules`:** each with its tolerance and the reason for it. Changing a tolerance needs review ([ADR 0032](../adr/0032-benchmark-tolerances.md)).
- **`source`:** where the solution and the expected behaviour come from.

## Rules

`convergence_rate` takes the L2 norm of the difference between the result and the exact solution over the domain, at each level. Between each two consecutive levels, the rate is

```text
rate = log(e1 / e2) / log(h1 / h2),  with h = cells^(-1/dimension)
```

where the cells are those of the mesh made, not the value set at the pointer. Every rate must lie within `expected` ± `tolerance`.

The error is measured on the result as written: values at the nodes of linear triangles or tetrahedra, interpolated linearly in each cell. Other results are refused with `verify.unsupported_result`.

## Results

`omsys verify --json` returns, under `result`:

- **`status`:** `passed` when every rule passed and no error was found, otherwise `failed`, with exit code 1.
- **`levels`:** each level's value, run directory, run status, dimension, cells and nodes.
- **`rules`:** each rule's status, the error at every level (null where it could not be measured) and the rate between each two levels.

A rule that cannot be evaluated fails: a level whose run failed (`verify.level_failed`), levels that do not refine (`verify.not_refined`) or a result that cannot be measured (`verify.unsupported_result`) each fail the benchmark, with a `verify.rule_failed` issue for every rule they affect. See [error codes](errors.md).
