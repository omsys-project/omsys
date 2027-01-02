# 0062. The verification harness

- Status: Accepted
- Date: 2026-12-14
- Amended by: [0098](0098-quadrilaterals-and-hexahedra.md) (what the L2 norm reads)
- Refines: [0010](0010-verification-suite-gates-adapters.md), [0032](0032-benchmark-tolerances.md)
- Refined by: [0071](0071-benchmarks-for-every-end-to-end-check.md), [0074](0074-no-condition-is-dropped.md)

## Context

[0010](0010-verification-suite-gates-adapters.md) gates every adapter on shared benchmarks, written as case files plus expected results and tolerances. [0032](0032-benchmark-tolerances.md) stores the pass/fail rules with each benchmark. For a manufactured solution, the rule is a convergence rate within ±0.1 of the theoretical rate. Issue #23 asks for a harness that runs benchmarks in CI and reports pass or fail per rule.

The FEniCSx tests already checked convergence by hand, with nodal errors at two mesh sizes. On the unstructured meshes Gmsh makes, the rate between two sizes measured that way changed widely from one pair of sizes to the next. A rule with a ±0.1 band needs a measure that does not depend on where the nodes fall.

## Decision

### Benchmark files

A benchmark is a YAML or JSON file following the schema `omsys-benchmark/v1`, which `omsys schema benchmark` prints. It holds:

- **`case`:** an ordinary case file, relative to the benchmark.
- **`exact`:** the exact solution of each result field, as an omsys expression of x, y, z and t in SI units ([0056](0056-expression-parser-and-tree.md)). It is parsed into a tree, never evaluated as code.
- **`refinement`:** a JSON pointer into the case, and the values to set there, one run per value. The value replaces one the case already has, in the parsed case. The text is never edited.
- **`rules`:** the pass/fail rules, each with its tolerance and a reason.
- **`source`:** a citation for the exact solution and the expected behaviour.

One rule kind exists so far:

- **`convergence_rate`:** the L2 error of a field must fall at `expected` ± `tolerance` between every two consecutive levels.

Any other kind is a schema error, never skipped. Kinds for published reference values and regression ([0032](0032-benchmark-tolerances.md)) come with the first benchmarks that need them.

Benchmarks live in `benchmarks/`, by physics.

### Running a benchmark

- **`omsys verify BENCHMARK`** and the MCP tool `verify` run the case once per level, each into its own run directory with its `run.json` and report. The levels' case files are written beside them. Relative paths in the case still resolve against the original case's folder.
- **What it reports:**
  - each level's value, status, cells and nodes;
  - each rule's status, with the error at every level and the rate between each two consecutive levels.
- **Errors only from runs:** every error and rate is computed from the runs; nothing is estimated ([0038](0038-natural-language-outside-core.md)).
- **A rule that cannot be evaluated fails:**
  - **a level's run does not succeed:** `verify.level_failed`;
  - **a result cannot be measured:** `verify.unsupported_result`;
  - **a level is not finer than the one before:** `verify.not_refined`;
  - **a rule is not met:** `verify.rule_failed`.

  A benchmark passes only when every rule passes and no error was found. The exit code is then 0.

### The error measure

- **The L2 norm of the difference** between the result and the exact solution over the domain. It is integrated cell by cell with a Grundmann-Moeller rule that is exact for polynomials up to degree 7.
- **It measures the result as written:**
  - values at the mesh nodes of linear triangles or tetrahedra;
  - interpolated linearly in each cell;
  - at the last time step written, with t set to that step's time.

  A result with other cells, several pieces, a mesh that changes between steps, or 2D cells outside the plane z = 0 is refused with `verify.unsupported_result` rather than measured wrongly. Higher-order results need the measure extended first.
- **h is defined from the mesh made,** as cells^(-1/dimension): the rate between two levels is log(e₁/e₂) / log(h₁/h₂). It is not taken from the value set at the pointer. That value need not be a length, and the mesher may not honour it: before this work, Gmsh silently capped `mesh.size` for shapes and STEP files, so three sizes gave the same mesh.
- **numpy and h5py read the results.** They are an optional extra, `omsys[verify]`, and only `omsys.pipeline.internal.fields` imports them; an import-linter contract enforces this. Without them, `verify` fails with `verify.reader_unavailable` before running anything.

### The first benchmark

`benchmarks/heat_transfer/manufactured_square.yaml`:

- **Solution:** T = 1 + sin(πx) cos(πy) on the unit square.
- **Elements:** linear, at mesh sizes 0.0625, 0.03125 and 0.015625.
- **Rule:** an L2 rate of 2 ± 0.1.
- **Measured:** the harness gives 610, 2396 and 9514 cells, with rates 2.043 and 2.014. It runs in CI, through the same function as the command line.

A cube version was tried and is not shipped yet:

| Mesh sizes | Cells | Rates measured |
|---|---|---|
| 0.25, 0.125, 0.0625 | 392, 2700, 19468 | 2.186 and 2.090 |
| 0.125, 0.0625, 0.03125 | 2700, 19468, 149737 | 2.090 and 2.068 |

- **Coarse levels:** the first rate is outside the band, and the rule fails.
- **Fine levels:** the rule passes by 0.010 only, and needs a solve of 150,000 cells in every CI run.

A 3D benchmark is added once levels are found that pass with margin at a cost CI can carry. The reading of tetrahedral results is tested meanwhile, on a run whose exact solution linear elements hold exactly.

## Consequences

- **Wrong benchmarks fail in CI:** a wrong exact solution, a wrong expected rate, identical levels and a failed level are each tested, and each fails with its code.
- **New capabilities:** a new capability lands with a benchmark file, run by the same harness ([0010](0010-verification-suite-gates-adapters.md)).
- **Tolerances:** changing a tolerance is a change to a benchmark file, reviewed like any other ([0032](0032-benchmark-tolerances.md)).
- **Output schema:** `omsys-output/v1` gains the command `verify` and its result, closed like every other ([0060](0060-cli-commands.md)); `omsys schema` gains `benchmark`.
- **Other backends:** the measure reads VTKHDF results, so it serves any backend that writes them, MFEM included, without code of its own.
