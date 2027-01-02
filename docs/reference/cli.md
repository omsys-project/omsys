# Command line

Every command prints text for people. With `--json`, it prints one JSON document following the output schema `omsys-output/v1` instead, which `omsys schema output` returns ([ADR 0060](../adr/0060-cli-commands.md)).

```text
omsys check CASE [--backend NAME [--wall-time TIME]] [--strict]
                                               validate a case; with --backend, check it against that backend and the limits
omsys run CASE [--backend NAME] [--output DIR] [--wall-time TIME] [--retry-alternatives] [--continue RUN]
                                               run a case into a new run directory
omsys dry-run CASE [--backend NAME] [--wall-time TIME]
                                               mesh a case and count the unknowns of each
                                               system, without solving
omsys picture DIR FIELD [--component NAME] [--time T] [--view VIEW] [--block NAME]
                                               draw a result field of a run as a PNG image
omsys report DIR                               write a run's report again from its run.json
omsys query DIR KIND [FIELD] [--block NAME] [--region NAME] [--point X Y [Z]] [--time T]
                                               query a run's results: contents, stats, probe,
                                               line, integral, history, convergence or checks
omsys verify BENCHMARK [--backend NAME] [--output DIR] [--wall-time TIME]
                                               run a verification benchmark and judge its rules
omsys compare BENCHMARK [--backend NAME]... [--output DIR] [--wall-time TIME]
                                               run a benchmark on several backends, side by side
omsys study CASE --quantity TEXT... [--levels N] [--ratio R] [--backend NAME] [--output DIR] [--wall-time TIME]
                                               solve a case on coarser meshes too and estimate
                                               the error of its own
omsys sweep CASE --vary NAME=VALUES... --quantity TEXT... [--backend NAME] [--output DIR] [--wall-time TIME]
omsys uncertainty CASE --vary NAME=DISTRIBUTION... --quantity TEXT... [--samples N] [--seed N] [--backend NAME] [--output DIR] [--wall-time TIME]
omsys optimise CASE --vary NAME=LOW,HIGH... (--minimise TEXT | --maximise TEXT) [--subject-to TEXT...] [--runs N] [--tolerance N] [--backend NAME] [--output DIR] [--wall-time TIME]
                                               solve a case for every combination of some of
                                               its parameters' values
omsys start COMMAND FILE [the options of COMMAND]
                                               start a command that solves as a job
omsys status [JOB] [--wait TIME]               tell a job's state, step and outcome, or list them
omsys logs JOB [--file NAME] [--lines N]       print the end of one of a job's logs
omsys cancel JOB                               stop a job and the engines it started
omsys schema [NAME] [--at POINTER]             print a published schema: case, dynamic_system,
                                               run, output, benchmark or manifest, or one part
                                               of it
omsys inspect FILE                             list the domains and boundaries of a geometry,
                                               with their tags, sizes and normals
omsys examples [NAME] [--output DIR]           list the complete cases that ship with omsys,
                                               print one, or write its files into a folder
omsys catalog [NAME]                           list the physics catalog, or show one entry
omsys backends                                 list the installed backends and their capabilities
omsys errors                                   list every error code, with how to fix it
omsys mcp                                      serve these commands as MCP tools over stdio
```

## Examples

```bash
omsys check case.yaml --backend fenicsx
omsys run case.yaml --backend fenicsx
omsys run case.yaml --backend mfem --json
omsys run case.yaml --backend fenicsx --wall-time "10 min"
```

To start a case, take one of the shipped examples, and look up a part of the schema by a JSON pointer into the case ([ADR 0100](../adr/0100-schema-parts-and-examples.md)):

```bash
omsys examples step_file --output my-part
omsys schema case --at /physics/body/boundary_conditions
```

Lengths in a `.geo` file are in metres. A STEP file states its own unit, and omsys converts it.

To name the faces of a geometry file, see what it holds first ([ADR 0103](../adr/0103-inspect-a-geometry.md)):

```bash
omsys inspect my-part/bar.step
```

It lists each domain and boundary with its tag, size, extent and, when it is flat, its normal. Given a case, it also shows which region holds each, so a selector can be checked before anything is meshed. The rest of the case may still be missing.

`omsys run` writes into `runs/<case name>-<n>` under the current folder unless `--output` names a new directory. A run never overwrites another, even when two start at once. The [run directory](run-record.md) holds `run.json` and the report. Once the results are written, omsys checks that every linear solve converged and that energy or force balances; the result lists each check's verdict, and a failed check fails the run, with the results kept ([ADR 0077](../adr/0077-checks-after-the-solve.md)). `omsys query DIR checks` gives the reasons and the terms of each balance. The result also says whether the model's [assumptions](../adr/0105-checking-the-models-assumptions.md), such as small strains, hold in the results; one that may not is a warning, and the run still succeeds. Its `credibility` names every check by status, also [what was not checked](run-record.md#what-is-known-of-a-result).

`omsys dry-run` takes a case as `omsys run` does, through validation, the backend's checks, the limits and meshing, then has the backend set up each system it would solve and count its unknowns, without solving ([ADR 0078](../adr/0078-dry-run.md)). It prints the mesh's dimension, nodes and cells, the size and extent of each named region, and the unknowns of each system, the numbers the run records in its diagnostics, and leaves no run directory. It also says the problem in plain words, with the total force or heat of each load on the mesh ([ADR 0104](../adr/0104-the-problem-in-words.md)): a load on the wrong face, or a traction given where a force was meant, shows there before anything is solved. It is refused as the run would be, by validation, the backend's checks, the limits, the mesher and the engine's checks of the mesh and the supports; it cannot catch what only assembling or solving finds, such as a value that is not finite or a solver that fails. A backend whose manifest lacks `dry_run` is refused with `run.dry_run_unsupported`.

```bash
omsys dry-run benchmarks/linear_elasticity/nafems_le1.case.yaml --backend mfem
```

`--backend auto` has omsys choose the backend ([ADR 0079](../adr/0079-backend-auto.md)). It asks every installed backend about the case, as a run would, and ranks the answers by rules, in order: the backend's environment starts, the manifest accepts the case, the backend's own checks accept it, the fewest warnings, then the name. The name order only makes the choice stable. The limits are checked first, once: a case over a limit is refused with the limit's own code, as when a backend is named. `run`, `dry-run`, `check` and `verify` take it. The result names the backend and gives the choice in a sentence with each backend's status. The run's `run.json` has the rules and every backend's answer, under `selection`. When no backend accepts the case, the run is refused with `run.no_backend_accepts`.

```bash
omsys run case.yaml --backend auto
```

Where the case leaves the linear solver or the time scheme out, omsys chooses it from the mathematical character, and `run.json` records the choice and why, as `choices`: a direct solve, and implicit Euler for a parabolic, stiff problem ([ADR 0080](../adr/0080-solver-choices-and-retries.md)). `--retry-alternatives` tries again after a solve fails with `backend.solver_failed`. It first tries the other linear method, if the case did not set one. With `--backend auto`, it then tries the other backends that accepted the case. Every attempt is recorded in `run.json` as `attempts` and in the report, and the run warns with `run.retried`. A setting the case gives is never changed.

```bash
omsys run case.yaml --backend auto --retry-alternatives
```

### Continuing a run

`--continue` goes on from the latest checkpoint of an earlier run, which may have been stopped at its wall time or is to last longer ([ADR 0134](../adr/0134-continuing-a-run.md)). The case chooses when to keep one:

```yaml
solver:
  time: { end: 2 h, step: 1 s, checkpoints: { every: 10 min } }
```

```bash
omsys run case.yaml --output first --wall-time "1 h"
omsys run case.yaml --output second --continue first
```

The result is that of one run that was never stopped. So the case must be the same but for its `end`, `output` and `checkpoints`, how the equations are solved and the resources; the mesh is the earlier run's, and the backend must be the same. Otherwise the run is refused with `run.cannot_continue`. Its results start at the time of the checkpoint, those before are in the earlier run, and `continues` in `run.json` names every run before. FEniCSx keeps checkpoints for heat conduction and for elasticity in time, with fixed steps.

`--wall-time` gives the run less time than the [wall-time limit](configuration.md), such as `"10 min"`; a plain number is seconds. The time counts from the start of the run, over meshing and solving. More than the limit is refused before anything runs. For `verify` and `compare`, it bounds the run of each refinement level.

`omsys verify` runs a [verification benchmark](verification.md) once, or once per refinement level, into `runs/<benchmark name>-<n>` unless `--output` names a new directory, and reports each rule as passed or failed.

`omsys compare` runs a benchmark on each backend named with `--backend`, two or more, or on every installed backend when none is named. A backend that refuses the benchmark fails the comparison, and OpenFOAM solves only flow while FEniCSx and MFEM solve only solids, so name the backends. Each backend's runs go to a folder of its own in the output directory, and each is judged by the benchmark's rules, as `verify` judges it. The directory then holds `comparison.json`, the command's result, and its report, `comparison.md` and `comparison.html`: what each backend measured for each rule, side by side, and the spread between them. The spread is reported, never judged: the command fails only when a backend fails the benchmark's rules or refuses the case ([verification benchmarks](verification.md#comparing-backends)).

```bash
omsys compare benchmarks/linear_elasticity/nafems_le1.yaml --backend fenicsx --backend mfem
```

## Mesh studies

`omsys study` estimates how far a case's numbers are from those of an ever finer mesh ([ADR 0106](../adr/0106-mesh-studies.md)):

```bash
omsys study case.yaml --quantity "max von_mises_stress in hole" --quantity "probe displacement.x at 0.1, 20 mm"
```

It solves the case on its own mesh, the finest, and on coarser ones: three meshes, each with elements twice as large as the next, unless `--levels` and `--ratio` say otherwise. The sizes under `mesh.refine` are scaled too. A quantity is `KIND FIELD[.COMPONENT]`, then `in REGION` or `at X, Y[, Z]`; the kinds are `max`, `min`, `mean`, `integral` and `probe`, and for a state of a [dynamic system](dynamic-systems.md) `max`, `min`, `mean` and `final`. For a [coupled case](coupling.md), end with `of BLOCK`.

| Verdict | Meaning | Error estimate |
|---|---|---|
| `converging` | The values approach a limit at an order near the method's | `gci` and `extrapolated` |
| `resolved` | The values are the same on every mesh but for round-off | `gci` |
| `oscillating` | The values go up and down from mesh to mesh | none |
| `diverging` | The values change as much on finer meshes: there may be no limit, as for a stress at a sharp corner | none |
| `not_asymptotic` | The observed order is far from the method's | none |

`gci` is the grid convergence index of the case's own mesh: the value for an ever finer mesh is expected within that much of the last one. A quantity without an estimate gets the warning `study.no_estimate`. The estimate is about the mesh alone, not the time step, the model or the data.

The runs, `study.json` and its report, `study.md` and `study.html`, go into `runs/<case name>-<n>` or the `--output` directory. `--wall-time` bounds each run.

## Sweeps

`omsys sweep` solves a case for several values of its [parameters](parameters.md) ([ADR 0126](../adr/0126-parameter-sweeps.md)):

```bash
omsys sweep case.yaml --vary "size=5 mm, 10 mm" --vary "k=15 W/(m*K), 45 W/(m*K)" --quantity "max temperature"
```

Each `--vary` names a parameter of the case and its values. With more than one, every combination is solved, here four. A quantity is written as for a [mesh study](#mesh-studies).

Every point is checked before the first is solved. Each has a run directory of its own, `point-<n>`, and its case in `cases/`. A point that fails gives the error `sweep.point_failed` and no values, and the others are solved all the same. The table of parameters and quantities is in `sweep.csv`, `sweep.json` and the report, `sweep.md` and `sweep.html`.

## Uncertainty

`omsys uncertainty` gives the spread of a result when some [parameters](parameters.md) are uncertain ([ADR 0132](../adr/0132-uncertainty.md)):

```bash
omsys uncertainty case.yaml --vary "k=normal(45 W/(m*K), 3 W/(m*K))" --vary "size=uniform(9 mm, 11 mm)" --quantity "max temperature"
```

| Distribution | Its values |
|---|---|
| `normal(MEAN, DEVIATION)` | the mean and the standard deviation, in the same unit |
| `uniform(LOW, HIGH)` | the limits, in the same unit |
| `lognormal(MEDIAN, S)` | the median, and the standard deviation of the logarithm, without a unit: with 0.1, about two thirds lie within 10 % of the median |

The parameters are independent of each other. The case is solved for 50 samples unless `--samples` says otherwise, 10 to 1000, each in a run directory of its own. They are drawn as a Latin hypercube: each distribution is cut into as many equally likely parts as there are samples, and each part is drawn from once. The same `--seed` draws the same samples; it is 1 by default.

For each quantity the result, also in `uncertainty.json`, `uncertainty.csv` and the report, has:

- **`mean` and its `standard_error`:** the error that comes from having only so many samples. Four times the samples halve it.
- **`standard_deviation`, `minimum`, `maximum`** and the `percentiles` below which 5 %, 50 % and 95 % of the distribution lie.
- **`correlations`** with each parameter: near 1 or -1 when the quantity follows it along a line, near 0 when it does not. Null when the quantity does not change.

Every sample is checked before the first is solved: a normal distribution that reaches below 0 may give a conductivity that is not valid. A lognormal one never does. A sample that fails ends the command without statistics, since those of the others would leave out a part of the distribution.

The spread comes from the given parameters alone. A [mesh study](#mesh-studies) says how large the error of the mesh is.

## Optimisation

`omsys optimise` searches the values of a case's [parameters](parameters.md) that make a result best ([ADR 0133](../adr/0133-optimisation.md)):

```bash
omsys optimise case.yaml --vary "thickness=10 mm, 100 mm" --minimise thickness --subject-to "max temperature in outside <= 310 K"
```

- **`--vary`** gives a parameter its two limits, in the same unit. One to six parameters.
- **`--minimise` or `--maximise`** takes the objective: a quantity, written as for a [mesh study](#mesh-studies), or one of the parameters varied.
- **`--subject-to`** takes a constraint: a quantity, `<=` or `>=`, and a value with its unit. Give it once for each.
- **`--tolerance`** ends the search when its steps are below this share of each parameter's range, 0.01 by default. **`--runs`** is the most runs it makes, 100 by default; one parameter takes some 20, two some 50.

The search starts in the middle of the limits. Each point has a run directory of its own, `point-<n>`. The result, also in `optimisation.json`, `optimisation.csv` and the report, has every point and the `best` one, which meets every constraint as solved. Its `at_limit` names the parameters at one of their limits: past it there may be a better value.

| Code | When |
|---|---|
| `optimise.infeasible` | No point solved meets every constraint. There is no best point |
| `optimise.not_converged` | The search made its most runs first. `best` is the best so far |
| `optimise.point_avoided` | A warning: a point could not be solved, and the search went around it |

The best point is the best near where the search went, and there may be a better one elsewhere. A coarse [sweep](#sweeps) first shows whether there is more than one valley. The mesh changes with a size, and its error with it, so steps much smaller than that error find nothing: refine the mesh before lowering the tolerance, and check the best point with a [mesh study](#mesh-studies).

## Jobs

`omsys start` runs `omsys run`, `omsys verify`, `omsys study`, `omsys sweep`, `omsys uncertainty` or `omsys optimise` in the background, in a process that outlives the terminal, and returns the job's name ([ADR 0087](../adr/0087-asynchronous-jobs.md)):

```bash
omsys start run case.yaml --backend fenicsx
omsys status
omsys status case-1a2b3c4d --wait "5 min"
omsys logs case-1a2b3c4d
omsys cancel case-1a2b3c4d
```

| State | Meaning |
|---|---|
| `running` | The job is going; `step` names the step it is at, such as `backend.run` |
| `finished` | The command ended, well or not; `outcome` is the document it would have printed with `--json` |
| `cancelled` | `omsys cancel` stopped it; the run directory stays, and its `run.json` says the run was interrupted |
| `lost` | The process was killed, or the machine restarted, before it could leave an outcome |

`omsys status` exits with 0 for a job whose run failed, since it answered the question: read `ok` in the `outcome`. `--wait` returns as soon as the job ends, or after the time given, at most an hour.

A job takes one of the slots of the [`jobs` limit](configuration.md), 1 by default, until it ends. Another is refused with `limits.too_many_jobs`; jobs are not queued. `omsys logs` shows the log written to last: the job's own (`job`), a step's or an engine's. `--file` picks another from those the JSON result lists.

## Querying results

`omsys query` answers questions about a run's results, reading its result files and the mesh it was solved on ([ADR 0075](../adr/0075-querying-results.md)):

| Kind | Answers |
|---|---|
| `contents` | The result fields, with their units, components and written times, and the mesh's regions |
| `stats FIELD` | Per component, and a vector's magnitude: the minimum and maximum at the nodes, with where they are, and the mean |
| `probe FIELD --point X Y [Z]` | Each component at a point, interpolated in the cell that holds it; give `--point` once for each of several points |
| `line FIELD --start X Y [Z] --end X Y [Z]` | The same at evenly spaced places on a line, 101 unless `--samples` says otherwise, with the minimum and maximum over them and where they are |
| `integral FIELD` | The integral of each component, and the length, area or volume integrated over |
| `history STATE` | A state of a [dynamic system](dynamic-systems.md) over the time, at 101 of the written times unless `--samples` says otherwise, with its first, last, smallest and largest values and its mean |
| `convergence` | The unknowns of each system solved, one record per linear solve with its true relative residual, or per equation of a segregated solver with its nonlinear residual (`measure` says which), and the engine messages, also for a run that failed |
| `checks` | The checks after the solve: convergence, and the energy or force balance of each physics block with its terms, each passed, failed or not checked with its reason ([ADR 0077](../adr/0077-checks-after-the-solve.md)); the assumptions; and [what is known of the result](run-record.md#what-is-known-of-a-result) |

`--region` names a region or a boundary of the mesh; without it, a query covers the whole mesh. `--time` names a written step, in seconds; without it, the last. Components are named `value` for a scalar, `x` to `z` for a vector and `xx` to `zz`, row by row, for a tensor. In 2D an integral is per metre of thickness.

`--plot` also draws the answer to a `line` or a `history` as an SVG file in the run's `pictures/` ([ADR 0131](../adr/0131-plots-and-no-pdf.md)).

```bash
omsys query runs/nafems_le1-1 contents
omsys query runs/nafems_le1-1 stats von_mises_stress --region membrane
omsys query runs/nafems_le1-1 probe stress --point 2 0
omsys query runs/nafems_le1-1 line stress --start 2 0 --end "3250 mm" 0 --samples 51
omsys query runs/nafems_le1-1 integral displacement --region outer --json
```

A coordinate is a number in metres or a length with its unit, such as `"10 mm"`. A line may leave the mesh, for example across a hole: a sample there has no value (`null` in JSON), and `outside` counts them. The field can exceed the line's minimum and maximum between two samples ([ADR 0099](../adr/0099-values-along-a-line.md)).

The field is evaluated with the shape functions of its own cells, curved quadratic ones included, and integrated exactly for quadratic fields on straight cells. A query reads Lagrange lines, triangles, quadrilaterals, tetrahedra and hexahedra of order 1 or 2 ([ADR 0098](../adr/0098-quadrilaterals-and-hexahedra.md)); anything else is refused with `query.unsupported_result` rather than read approximately. It needs numpy and h5py, the `verify` extra, except for `convergence` and `checks`.

`check` never meshes or solves. It reads the case's [material files](materials.md) from beside the case file. With `--backend`, it also applies the [limits](configuration.md) and the backend's own checks.

When the backend's capability manifest refuses the case, `check` and `run` add a `backend.cannot_run` issue whose `alternatives` lists the installed backends that can run it, for example a parallel backend for a case asking for several MPI ranks. Its `fix` names the first one. A backend whose environment does not start is not listed.

When `--backend` is left out and only one backend is installed, that backend is used. When several are registered, as FEniCSx, MFEM and OpenFOAM are, name one, even if only one of them is installed: otherwise the command stops with `cli.backend_required`, listing them.

For a [case of several physics blocks](coupling.md), `--backend` names one backend for all physics blocks, or one for each: `--backend plate=fenicsx,block=auto`. A query of its run needs `--block`, except `contents`, which lists the blocks.

## Pictures

A run draws its result fields at the last time into `pictures/`, and its report shows them ([ADR 0127](../adr/0127-pictures-of-results.md)). `omsys picture` draws another component, step or view:

```bash
omsys picture runs/case-1 stress --component xx
omsys picture runs/case-1 temperature --time 5 --view inside
```

Colours run evenly from dark, the lowest value drawn, to light, the highest. The image holds no numbers: the command prints both values, and the report has them in the caption. Values are linear between the nodes of a cell, on the mesh as it was solved. A mesh in three dimensions is seen from one corner, from `outside` or `inside`, with the cells of the nearer half taken away.

## Trusted input

A case file never runs commands, but the files it names are opened by the tools that read them ([ADR 0065](../adr/0065-trusted-input-files-and-whole-run-limits.md)):

- a `.geo` geometry, or a `mesh.file`, is opened by Gmsh, which runs any Gmsh script in it, including its `SystemCall` commands, with your rights;
- a [material file](materials.md) may be anywhere you can read, and its values are written to the run record.

Run only cases whose Gmsh files you trust, or run omsys inside a container.

## JSON output

```json
{
  "output": "omsys-output/v1",
  "omsys": "0.1.0",
  "command": "run",
  "ok": true,
  "result": {
    "status": "succeeded",
    "directory": "/home/me/work/runs/case-1",
    "record": "run.json",
    "report": {"markdown": "report.md", "html": "report.html"}
  },
  "issues": []
}
```

- **`ok`** is false when any issue is an error.
- **`result`** has one form per command, and is null when the command could not produce one, such as for a missing case file.
- **`issues`** each carry a stable [error code](errors.md), a JSON pointer into the case file, and, where possible, the accepted alternatives and a fix.
- **Command-line errors:** a command line that does not parse gives command `omsys` and the code `cli.usage`.
- **Unexpected errors:** an error omsys did not expect gives `cli.unexpected_error`, never a traceback.
- **Paths:** `directory` is absolute, and the files in `result` are relative to it.

Under `--json`, standard output holds only that document.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | No issue is an error |
| 1 | An issue is an error, including a run that did not succeed and a benchmark that failed |
| 2 | The command line is not valid |
| 130 | Interrupted, by Ctrl-C or SIGTERM: the engine was stopped and `run.json` says so ([ADR 0097](../adr/0097-engines-end-with-omsys.md)) |
