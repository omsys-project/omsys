# omsys architecture

**Status:** early development: the acceptance cases of milestones M1, the first solve, M2, the same model on two engines, M3, the agent loop, M4, a second method, and M5, a coupled run, pass in CI. Decisions are recorded in [docs/adr](adr/README.md); this page is the overview and links to them.

## What omsys is

An orchestrator for engineering simulation ([ADR 0001](adr/0001-orchestrator-over-existing-engines.md)). It owns a solver-neutral problem model, a pipeline, adapters to existing engines, a CLI and Python API, and a verification suite. It does not write numerical kernels: FEniCSx, MFEM, OpenFOAM, PETSc, preCICE, Gmsh and others do the numerics.

The north star is every engineering problem type: field problems (FEM, FVM, IGA, any physics, any coupling), dynamic systems (ODE so far), and later algebraic systems and optimisation, each selected by `problem.kind` ([0035](adr/0035-problem-kinds.md)). The first release is a narrow vertical slice of field problems that proves the architecture ([0002](adr/0002-north-star-scope-narrow-first-release.md), [0019](adr/0019-first-release-backends-and-benchmarks.md)).

Guiding principle: **AI formulates; numerical solvers calculate; omsys never reports a number it did not compute** ([0038](adr/0038-natural-language-outside-core.md)).

## A run, end to end

```text
case.yaml ──► validate (JSON Schema, units → SI) ──► mathematical character
   │                                                        ▼
   │                                     capability check per backend (--backend auto ranks them)
   │                                                        │ reject with clear error,
   │                                                        │ list backends that can run it
   ▼
geometry (STEP / .geo / built-in shapes) ──► Gmsh ──► neutral mesh with named regions
   ▼
for each physics participant:
   adapter.translate(model) ──► native case on disk (inspectable)
   adapter.run(native case, resources) in an isolated runner, under MPI if asked
   (coupled runs: generated preCICE config, participants run side by side)
   adapter.collect() ──► VTKHDF / XDMF results with catalog field names
   adapter.diagnostics() ──► convergence, residuals, timings, warnings
   ▼
post-solve checks (convergence, balances) ──► run.json (schema version, model hash, backend versions,
                      environment locks, choices made) ──► report (Markdown/HTML)
```

Each run writes into a new run directory: the case as given, each environment's package list, each step's log, the mesh, the native case, results with catalog field names, and `run.json`, which is written whatever the outcome and is the same for the same case and environments apart from its `volatile` part ([0014](adr/0014-neutral-formats-and-run-record.md), [0058](adr/0058-run-directory-and-record.md)). The run report, `report.md` and `report.html`, is generated from `run.json` alone for every outcome, so the same record always gives the same report ([0059](adr/0059-run-report.md)).

## The problem model

- **Problem kind:** `problem.kind` selects `field`, a problem on a geometry, or `dynamic_system`, ordinary differential equations without one; each has its own JSON Schema, and `algebraic` and `optimisation` are reserved ([0035](adr/0035-problem-kinds.md), [0130](adr/0130-dynamic-systems.md)).
- **YAML case files** validated by a **published, versioned JSON Schema**, which is the single source of truth. Python classes are generated from it ([0005](adr/0005-yaml-and-json-schema.md), [0048](adr/0048-generated-python-classes.md)). Every file declares `schema: omsys/vX.Y`.
- **Physics** come from a versioned **physics catalog** of named modules (`heat_transfer`, `linear_elasticity`, `hyperelasticity`, `plasticity`, `incompressible_flow` and `thermal_flow` so far; [0121](adr/0121-large-deformations.md), [0122](adr/0122-materials-that-yield.md), [0047](adr/0047-physics-section-and-heat-transfer.md), [0066](adr/0066-linear-elasticity.md), [0083](adr/0083-incompressible-flow.md), [0093](adr/0093-thermal-flow.md)). An equation the catalog does not have can be stated as a [weak form](reference/weak-forms.md), which a backend must declare ([0011](adr/0011-physics-catalog.md), [0129](adr/0129-weak-forms.md)). Each entry declares its **mathematical character** (steady/transient, linear/nonlinear, SPD, elliptic/parabolic/hyperbolic), and omsys computes the character of the whole model ([0036](adr/0036-mathematical-characterisation.md)).
- **Units** are allowed on any quantity and converted centrally to SI with pint. Backends only see SI ([0013](adr/0013-units.md), [0049](adr/0049-unit-conversion-rules.md)).
- **Named regions** carry boundary conditions, materials and coupling interfaces; never node or element IDs ([0014](adr/0014-neutral-formats-and-run-record.md)). Their physical groups never overlap, so no condition is lost ([0074](adr/0074-no-condition-is-dropped.md)).
- **Materials** inline or read from local files by `$ref`, which hold properties only ([0023](adr/0023-materials.md), [0064](adr/0064-material-files.md), [materials](reference/materials.md)); each a constant, a formula in the position or the temperature, or a table against the temperature ([0110](adr/0110-varying-material-properties.md)). A solid may have several domains, each with its material ([0111](adr/0111-several-domains-in-one-physics.md)).
- **Geometry** from files a few built-in shapes, which can be added, cut and intersected, or [templates](reference/geometry-templates.md) of common parts, through Gmsh/OpenCASCADE ([0024](adr/0024-geometry.md), [0123](adr/0123-geometry-templates.md), [0117](adr/0117-round-and-combined-shapes.md)).
- **Solver settings**: a common portable set plus `backend_options.<name>` passed through unchanged and flagged as not portable; a case with `solver.time` is transient ([0022](adr/0022-solver-settings.md), [0055](adr/0055-solver-section.md)).
- **Coupling** described independently of strategy: two physics blocks, the boundary they share, the fields exchanged and how strongly ([0089](adr/0089-coupling-section.md), [coupling](reference/coupling.md)); resource hints for MPI ([0006](adr/0006-partitioned-coupling-precice.md), [0009](adr/0009-mpi-from-first-release.md)).
- **Parameters** with `${name}` placeholders, which `omsys sweep` gives several values ([0126](adr/0126-parameter-sweeps.md)) and `omsys uncertainty` samples from distributions ([0132](adr/0132-uncertainty.md)) and `omsys optimise` searches for the best ([0133](adr/0133-optimisation.md)): a placeholder stands for a whole quantity and is replaced before the case is checked, so backends never see one ([0025](adr/0025-deferred-features.md), [0063](adr/0063-parameters-and-placeholders.md), [parameters](reference/parameters.md)).

A sketch of what a case file might look like (illustrative; the schema is being written section by section, starting with [0046](adr/0046-schema-v0-1-part-1.md) and [0047](adr/0047-physics-section-and-heat-transfer.md)):

```yaml
schema: omsys/v0.1
problem:
  kind: field
geometry:
  file: plate.step
mesh:
  generator: gmsh
  size: 2 mm
materials:
  steel: { $ref: lib/steel.yaml }
physics:
  solid:
    type: heat_transfer
    region: plate
    material: steel
    initial_temperature: 20 degC
    boundary_conditions:
      - { boundary: left,  type: temperature, value: 100 degC }
      - { boundary: right, type: heat_flux,   value: 0 W/m^2 }
solver:
  time: { end: 60 s, step: 0.5 s, scheme: bdf2 }
resources:
  ranks: 4
```

## Code layers

Enforced in CI with import-linter ([0021](adr/0021-layered-architecture.md)):

| Layer | Package | Holds | May import |
|---|---|---|---|
| 1 | `omsys.model` | schema-generated classes, physics catalog, units, validation | nothing of omsys |
| 2 | `omsys.pipeline` | run steps; interfaces for backends, meshers, writers | `omsys.model` |
| 3 | adapters | backend adapters, Gmsh/meshio tools, result writers | `omsys.model`, `omsys.pipeline` interfaces |
| 4 | `omsys.cli`, public API | entry points | everything |

Third-party adapters may import only `omsys.model` and the `omsys.pipeline` interfaces.

## Backends

- **Contract** `omsys-backend/v1`: `capabilities()`, `validate(case)`, `translate(case, mesh, directory)`, `run(native, resources)`, `collect(native, outcome)`, `diagnostics(native, outcome)`. A dry run asks `run` to count each system's unknowns without solving, through `Resources.count_only`, of backends whose manifest has `dry_run` ([0078](adr/0078-dry-run.md)), and says the problem in plain words with the total of each load, as the report does ([0104](adr/0104-the-problem-in-words.md)). After a solve the core also checks the catalog's assumptions in the results ([0105](adr/0105-checking-the-models-assumptions.md)). Steps are stateless and every input and output is a JSON-serializable message; backends receive the case in SI. Meshers and result writers have their own interfaces. Discovered through the `omsys.backends` entry point group ([0016](adr/0016-backend-adapter-contract.md), [0039](adr/0039-run-report-and-diagnostics.md), [0051](adr/0051-backend-contract-v1.md)). Diagnostics are measured alike by every backend: one record per linear solve, naming its system, with the true relative residual of the assembled system, and the number of unknowns of each system ([0076](adr/0076-diagnostics-measured-alike.md)). They also report what each fixed boundary condition supplies to the body, from the residual of the solved system ([0077](adr/0077-checks-after-the-solve.md)).
- **Selection:** `--backend auto` ranks the installed backends by explicit rules, in order, once the case is within the limits: environment starts, manifest, the backend's own checks, fewest warnings, name; the rules and every backend's answer are recorded in `run.json` ([0079](adr/0079-backend-auto.md)); linear-solver and time-stepper defaults follow the mathematical character and are passed to backends with `solver_choices` in their manifest; retrying alternatives after a failed solve only with `--retry-alternatives`, every attempt recorded ([0037](adr/0037-automatic-backend-and-solver-selection.md), [0080](adr/0080-solver-choices-and-retries.md)).
- **Capability manifests** let the core reject unsupported models before running, and never substitute silently: physics, boundary conditions, analyses, mathematical characters, platforms, parallel and GPU support, dry runs, mesh formats; their schema is `omsys schema manifest` ([0008](adr/0008-capability-manifests-fail-fast.md), [0067](adr/0067-capability-manifest-platforms-and-characters.md)).
- **Isolation:** each backend runs in its own conda environment or container by default; in-process when importable is an optimisation. Each step runs as a worker process with its request, response and log as files ([0012](adr/0012-isolated-backend-runners.md), [0052](adr/0052-isolated-runner.md)).
- **Coupling:** preCICE, with the configuration generated from the model and defaults overridable under `advanced:` ([0018](adr/0018-generated-precice-config.md), [0090](adr/0090-precice-configuration.md)). Both solvers run at once, each physics block in a run directory of its own ([0091](adr/0091-coupled-runs.md)). FEniCSx takes part, for heat conduction and for an elastic solid that a flow deforms ([0092](adr/0092-fenicsx-in-a-coupled-run.md)), and OpenFOAM, for a flow that carries heat or moves with a solid ([0125](adr/0125-flow-with-a-deforming-solid.md)): preCICE and its OpenFOAM adapter are mounted into the container, whose only connection omsys carries in and out ([0094](adr/0094-openfoam-in-a-coupled-run.md)). Two heat conduction blocks can instead be solved as one system by one backend ([0124](adr/0124-monolithic-coupling.md)).
- **First release:** FEniCSx (one pinned dolfinx version per release, [0029](adr/0029-fenicsx-version-pin.md); heat conduction and linear elasticity on dolfinx 0.11 ([0088](adr/0088-dolfinx-0-11.md)) with VTKHDF results, [0057](adr/0057-fenicsx-backend.md), [0069](adr/0069-fenicsx-linear-elasticity.md)) and MFEM (FEM), OpenFOAM (FVM), preCICE (heat conduction, or a flow that carries heat beside a solid). MFEM runs single-process through PyMFEM: steady heat conduction and static linear elasticity, discretised as FEniCSx does ([0026](adr/0026-mfem-serial-via-pymfem.md), [0070](adr/0070-mfem-backend.md)). OpenFOAM solves laminar, incompressible flow in 2D and 3D, steady or in time, with heat or without ([0093](adr/0093-thermal-flow.md), [0112](adr/0112-open-and-transient-flow.md)), and natural convection ([0113](adr/0113-buoyancy.md)): it runs in OpenCFD's own container image, pinned by digest, while the adapter's Python runs outside it ([0084](adr/0084-openfoam-backend.md)). The FEniCSx and MFEM adapters share the native problem, its translation and the solver process (`omsys.adapters.native`). Gmsh always runs out-of-process, in its own environment, and turns named regions into physical groups ([0033](adr/0033-gmsh-out-of-process.md), [0054](adr/0054-gmsh-mesher.md)). IGA next, likely Nutils or splinepy ([0019](adr/0019-first-release-backends-and-benchmarks.md)).

## AI agents and automation

omsys is the simulation tool for AI agents ([0044](adr/0044-simulator-for-agents.md)): every capability is reachable through `--json` and the MCP server, errors carry stable codes, JSON pointers and suggested fixes ([0050](adr/0050-validation-errors.md)), and the schema, catalog, backends and error codes are self-described. Agents are served by ([0027](adr/0027-ai-agents-first-class.md)): `--json` output with stable error codes on every command; commands listing the catalog, schema and backends; asynchronous jobs (`start`, `status`, `logs`, `cancel`), each a process that outlives the client that started it ([0087](adr/0087-asynchronous-jobs.md)); `omsys query` for statistics, probes, integrals and convergence history; automatic post-solve checks (convergence, energy/flux balance); a dry run reporting mesh size, region sizes and degrees of freedom; and an MCP server (`omsys mcp`) as a thin wrapper over the JSON interface. omsys never calls an LLM itself: agents turn natural language into case files ([0038](adr/0038-natural-language-outside-core.md)). Every run produces a report of formulation, assumptions, choices, convergence and checks ([0039](adr/0039-run-report-and-diagnostics.md)). The first commands, `omsys check`, `run`, `report`, `query`, `study`, `verify`, `compare`, `schema`, `examples`, `inspect`, `catalog`, `backends` and `errors`, are functions returning data that the CLI prints and the MCP server calls, with JSON output following a schema closed per command ([0060](adr/0060-cli-commands.md), [command line](reference/cli.md)). `omsys query` answers questions about a run's results: the fields and regions, statistics, probes at points and along a line ([0099](adr/0099-values-along-a-line.md)), integrals over a region or boundary and the convergence history, evaluating the written field with its own cells' shape functions and finding regions in the run's mesh ([0075](adr/0075-querying-results.md)). After every solve omsys checks that each linear solve converged with a small true residual and that energy or force balances, as the catalog entry states: it integrates the loads on the run's mesh and adds the reactions the backend reports. A failed check fails the run ([0077](adr/0077-checks-after-the-solve.md)). Each run lists what is known of its result, and what was not checked ([0107](adr/0107-credibility-summary.md)). `omsys mcp` serves them as MCP tools that return the same documents ([0061](adr/0061-mcp-server.md), [MCP server](reference/mcp.md)).

Runs are bounded by a user-level `limits` configuration (ranks, wall time, disk, concurrent jobs), enforced by the CLI, API and MCP server ([0053](adr/0053-limits-configuration.md), [configuration](reference/configuration.md)). Case files can never execute commands, and `backend_options` are passed as data only ([0028](adr/0028-resource-limits-and-no-command-execution.md)).

## Verification

Every capability a backend claims must pass shared benchmarks: manufactured solutions with convergence rates, and standard benchmarks (NAFEMS LE1, Ghia lid-driven cavity, preCICE flow over a heated plate). Results are compared across backends as well as against references. Pass/fail rules live with each benchmark: convergence rate within ±0.1 for manufactured solutions (wider for a rate omsys estimates itself, with its reason, [0084](adr/0084-openfoam-backend.md)), cited tolerances for published benchmarks, or omsys's own bound where the source states none, and per-backend regression checks ([0010](adr/0010-verification-suite-gates-adapters.md), [0032](adr/0032-benchmark-tolerances.md)). A benchmark is a file in `benchmarks/` naming a case, the problem it poses, its reference (an exact solution, the target values a standard benchmark publishes, or measured data with its citation, uncertainty and licence), the refinement levels if any and the rules; `omsys verify` runs it once or once per level, measures the error of each result and reports each rule as passed or failed ([0062](adr/0062-verification-harness.md), [0071](adr/0071-benchmarks-for-every-end-to-end-check.md), [0072](adr/0072-published-benchmark-values.md), [verification benchmarks](reference/verification.md)). The rules are a spatial and a temporal convergence rate, a maximum error, nodal or L2, a published value at a point, a published profile ([0085](adr/0085-published-profiles.md)), and a mesh study whose error estimate must hold the exact value. `omsys study` makes that estimate for any case, from runs on coarser meshes ([0106](adr/0106-mesh-studies.md)). Each benchmark has a [generated page](reference/benchmarks/index.md) with its problem, inputs, reference, rules and source. `omsys compare` runs a benchmark on several backends and reports what each measured side by side, with the spread between them, which is never a failure ([0073](adr/0073-comparing-backends.md)). One hundred and nine benchmarks ship, for steady and transient heat conduction, static linear elasticity and incompressible flow, NAFEMS LE1 and the lid-driven cavity of Ghia et al. among them, and CI runs each on every engine that can run it; an end-to-end test that checks computed numbers outside a benchmark fails ([0071](adr/0071-benchmarks-for-every-end-to-end-check.md)).

CI runs on GitHub Actions: fast Linux checks and small benchmarks on every pull request; full benchmarks, the coupled case, macOS (without OpenFOAM, whose container GitHub's Apple silicon runners cannot run) and new engine versions nightly ([0031](adr/0031-ci.md), [0086](adr/0086-nightly-ci.md)).

## Distribution, licensing, governance

- conda-forge first, the pure-Python core also on PyPI, one container image per backend, pixi for development and lockfiles ([0017](adr/0017-distribution.md)).
- Apache-2.0 core; adapters as separate packages under engine-compatible licenses; GPL engines (OpenFOAM, Gmsh, DUNE) out-of-process; DCO sign-off ([0003](adr/0003-license-apache-2-and-dco.md)).
- Founder as final decision-maker until there are other regular maintainers; schema, catalog and contract changes through written proposals and new ADRs ([0015](adr/0015-name-hosting-governance.md)).
- Platforms: Linux main; macOS (Apple Silicon) supported, OpenFOAM via container; Windows only through WSL2 or containers ([0030](adr/0030-supported-platforms.md)).
- Tooling: Python ≥ 3.11, ruff, mypy --strict on the inner layers, pytest, datamodel-code-generator, pre-commit, MkDocs Material ([0034](adr/0034-development-tooling.md)).
- AI agents follow [AGENTS.md](https://github.com/omsys-project/omsys/blob/main/AGENTS.md), starting with no agent attribution anywhere ([0020](adr/0020-agent-rules.md)).

## Out of scope

Not in the core project at all: a web frontend, a database server, Kubernetes/Prometheus-style platform services, a design-codes library. A web interface or hosted service can be a separate project on the API and MCP server ([0040](adr/0040-out-of-scope-platform-services.md)).

Not in the first release:

CAD modelling, any GUI, a geometry DSL beyond basic shapes, a bundled material database, weak forms in time or of several unknowns, monolithic coupling of anything but heat conduction, IGA, checkpoint/restart, scheduler integrations, parallel MFEM, runtime estimates, systems with algebraic equations, and the problem kinds `algebraic` and `optimisation`.

## Open questions

All open questions from the design interview were decided on 2026-12-13 (ADRs 0026, 0029–0034). The trademark search for "omsys" is a pre-publication task, not a design decision.
