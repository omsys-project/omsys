# 0071. Every end-to-end check of computed numbers is a benchmark

- Status: Accepted
- Date: 2026-12-15
- Refines: [0010](0010-verification-suite-gates-adapters.md), [0062](0062-verification-harness.md)
- Refined by: [0072](0072-published-benchmark-values.md)
- Amended by: [0084](0084-openfoam-backend.md) (the L2 norm measures vectors)

## Context

[0062](0062-verification-harness.md) introduced benchmark files and one rule, `convergence_rate`, and ships one benchmark. Most of the checks that compare computed numbers with a known answer are still strings in pytest code: exact solutions on linear elements, transient decay, two-rank agreement and the elasticity patch tests. Readers of the documentation cannot see what omsys is verified against, and what runs in CI can drift from what a page says.

Issue #89 asks for every such check to be a benchmark file with a problem statement and a stated reference, with a generated page for each. This decision covers the benchmark format and the harness. The pages and the migration of the checks follow in their own changes under the same issue.

## Decision

### Benchmark files

`omsys-benchmark/v1` changes as follows. Nothing has been released, so the version stays at v1, and the one shipped benchmark is updated with it.

- **`problem`, required:** Markdown, with TeX math between `$` signs. It holds what cannot be generated:
  - the governing equation;
  - how the source and boundary values follow from the reference;
  - why each expected rate or tolerance holds.
- **One kind of reference, exactly:**
  - **`exact`, analytical:** an exact solution, closed-form or manufactured, as now. A field with several components (a displacement, a stress) takes a list of expressions, one per component as the result file holds them: 3 for vectors and 9 for tensors, in 2D as in 3D. For a manufactured solution, `problem` holds the derivation.
  - **`experimental`:** measured data in a file next to the benchmark. It must name:
    - the source: authors, title, publication, year, and a DOI or a URL;
    - where in the source the data comes from (a table or a figure);
    - the measurement uncertainty;
    - the data's licence, which must allow it to be redistributed in the repository.

    The schema refuses an experimental reference that lacks any of these, and the harness refuses one whose data file cannot be read. The rule that compares a field with data at measured points comes with the first benchmark that needs it, the NAFEMS benchmarks of milestone task M2-6. That task added a third kind, values published as the reference results of a standard benchmark ([ADR 0072](0072-published-benchmark-values.md)). A new kind is a new alternative in the schema, which leaves existing files valid.
- **`refinement`, now optional:** without it the case runs once, as written. With it, the values need not refine the mesh: the rule that needs a finer mesh or a shorter step checks that itself.

### Rules

- **`convergence_rate`** (unchanged): the L2 error must fall at `expected` ± `tolerance` between every two consecutive levels, against h = cells^(−1/dimension). The levels must each have more cells than the one before; `verify.not_refined` otherwise.
- **`temporal_rate`:** the same, against the time step. Each level's step is the SI value its run record shows for `/solver/time/step`. The steps must shrink from level to level; `verify.not_refined` otherwise. The error is measured at the last step.
- **`max_error`:** at every level, the error must be at most `tolerance`, in the field's SI unit:
  - **`norm: nodal`:** the largest difference over all nodes and components. It reads any cells, of any order, as it only evaluates the exact solution at the nodes the file holds.
  - **`norm: l2`:** the L2 norm of [0062](0062-verification-harness.md), for scalar fields on linear simplices (in the field's unit times m^(dimension/2)).
  - **`time`, optional:** the time of the step to measure, in seconds. Without it, the last step. A file without a step at that time cannot be measured.

**Agreement across rank counts** is a `refinement` over `/resources/ranks`, with a `max_error` rule that every level must meet. Each rank count is then checked against the same reference, which is stricter than checking that the counts agree with each other.

### Pages

`pixi run reference-docs` writes one page per benchmark under `docs/reference/benchmarks/`, with an index linked from the verification page. Each page has the problem statement, the case file as written with a table of every quantity in it as written and in SI (the values the validation records), the reference, the levels, each rule with its expected value, tolerance (with its unit) and reason, and the source. The case and the tables come from the files that run, so they cannot drift from them; the problem, description and source are the benchmark's own prose. A test fails when a page is missing, stale or left over, and when a page is not in the site's navigation, which `mkdocs.yml` lists by hand, by path, so each page keeps its own title. The site renders TeX with MathJax, a pinned version loaded on every page from a CDN by the reader's browser; the build itself needs no network.

### Running and enforcing them

- **Every benchmark on every engine:** `tests/adapters/test_benchmarks.py` runs each shipped benchmark through the harness on each engine. A pair an engine cannot run, such as a transient benchmark on MFEM, is listed in the test with the code its manifest refuses it with; each of its levels must then be refused with that code or run and succeed, and one at least refused. It is never skipped. Every other pair must pass.
- **No measuring outside the harness:** the tests that run real engines, in `tests/adapters/` and `tests/acceptance/`, must not read or measure result values. A test fails when one of them imports a module that reads them (`h5py`, `numpy`, `meshio`, VTK or the error measures) or reads result arrays, as its syntax tree shows. The one module that may import VTK is the script that opens result files with VTK's reader and reports their layout, never their values. Tests there may still check what is not a number compared with a reference: issues, refusals, records, file layout and solver behaviour such as an iteration count.
- **Checks dropped in the move:** a few assertions had no reference to state and were not kept: the maximum principle on a transient run with real conduction, and a bound on the nodal error of the manufactured square besides its rate. A benchmark with an exact solution would be needed for either.
- **Process:** `AGENTS.md` and the pull request template require a benchmark file, its problem statement, its reference and its regenerated page for every new end-to-end check.

### Results

A rule's result in `omsys verify --json` and in the MCP tool `verify` carries its kind's own keys:

- the rate rules carry `expected`, `tolerance`, `errors` and `rates`;
- `max_error` carries `tolerance`, `time` and `errors`, one per level.

The published output schema describes each kind.

## Consequences

- A benchmark states its problem and its reference, and the harness evaluates single-run and transient checks, so the checks now in pytest code can become benchmark files.
- The benchmark format changes incompatibly before its first release. Files written for [0062](0062-verification-harness.md) need a `problem`.
- The rule comparing experimental data is not part of this decision. Until it exists, an experimental benchmark is valid against the schema but cannot be verified: the harness refuses its rules, saying so.
