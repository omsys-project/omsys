# Run directory and `run.json`

Every run gets a directory of its own, and omsys writes a record of it, `run.json`, whatever the outcome ([ADR 0058](../adr/0058-run-directory-and-record.md)).

## The run directory

```text
RUN/
  run.json             the run record
  report.md            the run report
  report.html          the same report as one self-contained page
  pictures/            the result fields drawn, and the plots, as the report shows them
  case/<file>          the case file as given
  environments/*.txt   what each environment held
  steps/<role>/NN-*/   each step's request, response and log
  mesh/                the mesh
  native/              the backend's native case: inspect or rerun it there
  results/             result files, with catalog field names
```

A run never writes into a directory that already holds files (`run.directory_not_empty`). A run that the limits or the backend's checks refuse is never meshed.

## Coupled runs

A [coupled case](coupling.md) has two physics blocks, each solved by its own engine ([ADR 0091](../adr/0091-coupled-runs.md)). Each block's run is a whole run directory, and the run's own holds what joins them:

```text
RUN/
  run.json, report.*, case/   as above, for the coupled run
  coupling/                   preCICE's configuration
  blocks/<block>/             the run directory of each physics block
```

A case whose blocks are [solved one after the other](coupling.md#one-block-after-the-other) has the same folders, without `coupling/`. One whose blocks are [solved as one system](coupling.md#both-blocks-as-one-system) has the run directory of a case of one block.

## Results

Results are VTKHDF files that ParaView opens directly. Fields carry the names of the [physics catalog](catalog/index.md), such as `temperature`, in SI units, and transient runs hold every time step, or the output times the case chooses with `solver.time.output` ([ADR 0120](../adr/0120-output-times-and-adaptive-steps.md)).

## `run.json`

The record follows the JSON Schema `src/omsys/pipeline/schemas/run-v1.schema.json` (`record: omsys-run/v1`). Paths are relative to the run directory.

| Key | Holds |
|---|---|
| `status` | `invalid` (the case file did not validate), `refused` (checks before the run stopped it), `failed` (any error during the run, an interrupt included) or `succeeded` |
| `omsys` | omsys version |
| `case` | the case file and its SHA-256, the schema version, `hash` (the case in SI with its expressions), digests of the geometry, mesh or [material files](materials.md) it names, and every value as written, a [placeholder](parameters.md) shown as its parameter's value, with its SI value or conversion |
| `analysis`, `formulation`, `character` | steady or transient; each physics block's summary, equation and assumptions as the catalog stated them at the run; and its mathematical character |
| `problem` | the problem in plain words (`statement`) and each load with its `resultant`, the force or heat it adds up to on the mesh ([ADR 0104](../adr/0104-the-problem-in-words.md)); null before there is a mesh |
| `checkpoint`, `continues` | the latest checkpoint the engine kept, however the run ended, with its time and digest; for a run that [went on from another](cli.md#continuing-a-run), every run before it, with its directory, digests, engine and the time it reached; null otherwise ([ADR 0134](../adr/0134-continuing-a-run.md)) |
| `mesh` | mesher and version, the mesh file, its size and named regions |
| `backend` | backend, adapter and engine versions, methods, the settings it applied (defaults it chose included) and the native case files |
| `selection` | how `--backend auto` chose: the rules in order, the backend chosen, the rule that decided, the choice in a sentence, and every installed backend with its status, the rule that ruled it out and what it answered ([ADR 0079](../adr/0079-backend-auto.md)); null when the backend was named |
| `choices` | the solver settings omsys chose for what the case leaves out, from the mathematical character or as a retry's alternative, with the reason ([ADR 0080](../adr/0080-solver-choices-and-retries.md)); the backend's `settings` say which it applied, with `chosen_by`; null when the backend takes none |
| `attempts` | with `--retry-alternatives`, every attempt to solve: its backend, the choices given to it, its native directory, `solved` or `failed`, and what it reported; null without the flag |
| `environments` | for each environment: Python version, platform, number of packages and the SHA-256 of its package list in `environments/` |
| `results` | result files, each field with its physics, location, dimension and unit; for a [dynamic system](dynamic-systems.md) a CSV file, whose fields have the location `time` |
| `diagnostics` | whether the solver converged; the unknowns of each system solved (`dofs`); one record per linear solve with its system, iterations and true relative residual ‖b − A x‖ / ‖b‖ ([ADR 0076](../adr/0076-diagnostics-measured-alike.md)), or, from a segregated solver, one per equation with its nonlinear residual, as `measure` says ([ADR 0084](../adr/0084-openfoam-backend.md)); what each fixed boundary condition supplies to the body (`reactions`); the time steps of a run that adapts them (`steps`), and where the last ones are when the results leave some out (`last_steps`); and engine messages |
| `checks` | the checks omsys made, in order: `case`, `before_run`, `mesh`, `results`, `post_solve` |
| `post_solve` | the checks after the solve, each `passed`, `failed` or `not_checked` with its reason: convergence, and the balance of each physics block with every term: energy, force, or for a flow mass, momentum and energy ([ADR 0077](../adr/0077-checks-after-the-solve.md), [ADR 0114](../adr/0114-balance-of-flows.md)); null when the run did not get that far |
| `assumptions` | whether the assumptions of each physics that can be seen in the results hold, with the value, the limit and its source ([ADR 0105](../adr/0105-checking-the-models-assumptions.md)) |
| `credibility` | what is known of the result: each check with its status and reason, those that were not done too ([below](#what-is-known-of-a-result)) |
| `coupling` | for a coupled case: the strategy, the settings applied and who chose each, the time steps, and how often they were repeated; null otherwise, also when the blocks are solved one after the other |
| `pictures` | the fields drawn, each with its file, the values of its darkest and lightest colour and how it is seen, and the fields left out with the reason ([ADR 0127](../adr/0127-pictures-of-results.md)) |
| `blocks` | for a case of several physics blocks: each physics block's run directory, status, backend and mesh size; `mesh`, `backend`, `diagnostics` and `post_solve` are then null here and in the block's own `run.json`; null otherwise |
| `issues` | everything found, with [error codes](errors.md) |
| `steps` | each step, the environment it ran in, its exit status and its log |
| `volatile` | start and end times, timings, and result-file sizes and digests |

The same case file and environments give the same `run.json`, apart from `volatile`.

## What is known of a result

`credibility` lists every check omsys can make, with its status: `passed`, `warning`, `failed` or `not_evaluated` ([ADR 0107](../adr/0107-credibility-summary.md)). What was not done is listed like the rest.

| Check | Says |
|---|---|
| `convergence`, `balance` | whether the equations were solved, and what the physics conserves adds up |
| `tolerance` | for a [dynamic system](dynamic-systems.md), how much its states change when it is solved with a looser tolerance |
| `small_strain` and other assumptions | whether the results stay where the model is valid |
| `mesh_quality` | whether a domain has badly shaped elements |
| `mesh_study` | how far a quantity is from that of an ever finer mesh, once [`omsys study`](cli.md#mesh-studies) made the run |
| `other_engine` | whether another engine agreed, once [`omsys compare`](verification.md#comparing-backends) made the run |
| `benchmarks` | which [shipped benchmarks](verification.md) of the same physics must pass on this backend |
| `validation` | always `not_evaluated` |

**Verification and validation differ.** Verification asks whether the equations were solved well; the first six rows are evidence of that. Validation asks whether those equations, with this geometry, these loads and these materials, describe the real object. Only measured data can answer it, and omsys has none for a new problem. A run with every check passed can still be of the wrong problem. So there is no score, and no row says that the result is right.

`omsys study` adds what it found to the run of its finest mesh, `omsys compare` to each run it made; both write the report again. Other runs of the same case do not change.

## The run report

Every run, whatever its status, also has a report, `report.md` and `report.html`, generated from `run.json` and the run's pictures ([ADR 0059](../adr/0059-run-report.md)). It shows:

- the problem solved, in plain words, with the total of each load;
- the status and versions;
- the issues;
- [what is known of the result](#what-is-known-of-a-result), and what was not checked;
- the formulation and mathematical character;
- every input as written and in SI;
- the mesh, the size and extent of its regions, the quality of its elements, and the sizes asked for and made where it is finer;
- the backend and the settings it applied;
- the convergence history and engine messages;
- which checks ran;
- the results, environments and steps;
- the timings.

The same `run.json` and pictures always give the same report. Only the last section, *Timing*, differs between runs of the same case. The report shows only numbers the record holds. A convergence history longer than 200 rows shows its first and last 100 and says how many it leaves out. The HTML page needs no network and runs no scripts.

If the report cannot be written, the run records the warning `run.report_failed` and keeps `run.json`.
