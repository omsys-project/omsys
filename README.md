# omsys

**Status: early development.** This repository holds the architecture, the decisions behind it, the project skeleton (tooling, CI, docs) and the first parts of the case-file schema `omsys/v0.1`, including the physics [`heat_transfer`](docs/reference/catalog/heat_transfer.md), [`linear_elasticity`](docs/reference/catalog/linear_elasticity.md), [`hyperelasticity`](docs/reference/catalog/hyperelasticity.md), [`plasticity`](docs/reference/catalog/plasticity.md), [`incompressible_flow`](docs/reference/catalog/incompressible_flow.md) and [`thermal_flow`](docs/reference/catalog/thermal_flow.md), and equations of your own as [weak forms](docs/reference/weak-forms.md), ordinary differential equations as [dynamic systems](docs/reference/dynamic-systems.md), validation with stable error codes, [parameters](docs/reference/parameters.md) and [material files](docs/reference/materials.md), and the backend contract that engine adapters implement. The Gmsh mesher and the [FEniCSx backend](docs/reference/backends/fenicsx.md) solve heat conduction and linear elasticity, steady and in time, and large deformations of rubber-like bodies and metals that yield through the pipeline; the [MFEM backend](docs/reference/backends/mfem.md) solves the steady cases of the first two on one process, with the same discretisation; and the [OpenFOAM backend](docs/reference/backends/openfoam.md) solves laminar flow in 2D and 3D with finite volumes, steady or in time, with heat or without, in OpenFOAM's official container. Two physics blocks that exchange heat across a boundary, such as a flow on OpenFOAM and a solid on FEniCSx, or a flow and a solid that it deforms, are solved together in a [coupled run](docs/reference/coupling.md) with preCICE. Each run writes VTKHDF results, a [`run.json`](docs/reference/run-record.md) record and a Markdown and HTML run report. After every solve omsys checks that the solver converged and, for heat and elasticity, that energy or force balances, and fails a run whose result does not. Each run says [what is known of its result](docs/reference/run-record.md#what-is-known-of-a-result), and what was not checked. The [command line](docs/reference/cli.md) checks and runs cases, with `--json` output for programs, and the [MCP server](docs/reference/mcp.md) serves the same commands to AI agents. A [mesh study](docs/reference/cli.md#mesh-studies) estimates how far a case's numbers are from those of an ever finer mesh, and a [sweep](docs/reference/cli.md#sweeps) solves it for several values of its parameters, [`omsys uncertainty`](docs/reference/cli.md#uncertainty) gives the spread of its results when those are uncertain, and [`omsys optimise`](docs/reference/cli.md#optimisation) finds their best values. A long run or verification can be started as a [job](docs/reference/cli.md#jobs), followed and cancelled. [Verification benchmarks](docs/reference/verification.md), NAFEMS LE1 and the lid-driven cavity of Ghia et al. among them, each with a [page](docs/reference/benchmarks/index.md) stating its problem and reference, run in CI on every engine and report each pass/fail rule. Five milestones' acceptance cases pass in CI, each through the command line and a scripted MCP session: a manufactured heat-conduction solution converging at its theoretical rate; NAFEMS LE1 on FEniCSx and MFEM, with a request for 4 processes refused by MFEM and FEniCSx suggested; the agent loop on LE1, where the case is written, checked, dry-run, run with `--backend auto` and queried for its largest stress, and its balance check passes; a lid-driven cavity on OpenFOAM matching Ghia et al. within 1 % of the lid's speed, with FEniCSx and MFEM refusing it and suggesting OpenFOAM; and preCICE's flow over a heated plate on OpenFOAM and FEniCSx, started and followed as a job, within 0.05 K of the interface temperature preCICE publishes. Nothing is published to PyPI or conda-forge. Gmsh files and material files that a case names are [trusted input](docs/reference/cli.md#trusted-input): run cases from untrusted sources inside a container. Progress is tracked in the [milestones](https://github.com/omsys-project/omsys/milestones).

omsys is an open-source simulation tool for AI agents: an orchestrator for engineering simulation with one problem description, one interface for agents (JSON and MCP) and for people (CLI and Python API), and many existing engines behind them.

You describe a problem once (geometry, mesh, physics, materials, boundary conditions, coupling, solver settings) in a YAML file validated by a published JSON Schema. omsys checks it against what each engine can do, translates it into that engine's own inputs, runs it, and returns results in neutral formats you can open in ParaView. Different physics can be coupled across different engines and methods (FEM, FVM, and later IGA) through preCICE.

omsys does not write its own numerical kernels. It builds on established open-source engines such as FEniCSx, MFEM, OpenFOAM, PETSc, preCICE and Gmsh.

From a source checkout, after `pixi install`, `pixi install -e gmsh`, `pixi install -e fenicsx` and, on Linux x86_64 or macOS arm64, `pixi install -e mfem` (for flow, also `pixi install -e openfoam`, Docker, and `pixi run openfoam-image`, which downloads the OpenFOAM image; for coupled cases, also `pixi run precice` and, with OpenFOAM, `pixi run openfoam-precice`, which build preCICE for each engine):

```bash
pixi run omsys check case.yaml --backend fenicsx   # validate and check against the backend, without solving
pixi run omsys dry-run case.yaml --backend fenicsx # mesh and count the unknowns, without solving
pixi run omsys run case.yaml --backend fenicsx     # mesh, solve, and write run.json and the report
pixi run omsys run case.yaml --backend auto        # let omsys choose the backend, and record why
pixi run omsys run case.yaml --backend auto --retry-alternatives  # after a failed solve, try the alternatives
pixi run omsys verify benchmarks/heat_transfer/manufactured_square.yaml --backend mfem   # check convergence
pixi run omsys compare benchmarks/linear_elasticity/nafems_le1.yaml --backend fenicsx --backend mfem  # side by side
pixi run omsys query runs/case-1 stats temperature --region xmin            # read the results of a run
pixi run omsys start verify benchmarks/coupled/heated_plate.yaml --backend flow=openfoam,heated_plate=fenicsx  # two engines, as a job
```

Every command takes `--json` and prints one document following a published schema. `omsys examples` gives complete cases to start from. `omsys schema`, `omsys catalog`, `omsys backends` and `omsys errors` describe the case-file schema, the physics, the installed backends and every error code. `omsys mcp` serves the same commands as MCP tools. See the [command line](docs/reference/cli.md) and the [MCP server](docs/reference/mcp.md).

## Development

omsys uses [pixi](https://pixi.sh) for environments. With pixi installed:

```bash
pixi install
pixi run check
```

`pixi run check` runs linting, type checks, the import-layer rules, a check that the classes generated from the schema are up to date, and the tests. See [CONTRIBUTING.md](CONTRIBUTING.md) for the full workflow: branches, pull requests, sign-off and the changelog.

## Documentation

- [Architecture overview](docs/architecture.md)
- [Architecture decision records](docs/adr/)
- [Command line](docs/reference/cli.md) and [MCP server](docs/reference/mcp.md)
- [omsys for AI agents](docs/agents/index.md), with worked transcripts
- [Physics catalog](docs/reference/catalog/index.md) and [error codes](docs/reference/errors.md), generated from their sources
- [Roadmap](docs/roadmap.md)
- [Contributing](CONTRIBUTING.md): development setup, branches, pull requests, DCO sign-off
- [Changelog](CHANGELOG.md) and [how releases work](docs/adr/0042-versioning-and-releases.md)
- [Rules for AI agents](AGENTS.md)

## License

The omsys core is licensed under the [Apache License 2.0](LICENSE). Backend adapters are separate packages under licenses compatible with the engines they drive. See [ADR 0003](docs/adr/0003-license-apache-2-and-dco.md).

Contributions are accepted under the [Developer Certificate of Origin](https://developercertificate.org/): sign off each commit with `git commit -s`.
