# omsys

**Status: early development.** The repository holds the architecture, the decisions behind it, the project skeleton, the first parts of the case-file schema `omsys/v0.1` with the physics `heat_transfer`, `linear_elasticity`, `hyperelasticity`, `plasticity`, `incompressible_flow` and `thermal_flow`, equations of your own as [weak forms](reference/weak-forms.md), ordinary differential equations as [dynamic systems](reference/dynamic-systems.md), validation with stable error codes, the backend contract, the Gmsh mesher, the FEniCSx and MFEM backends, which solve heat conduction and linear elasticity, and on FEniCSx large deformations of rubber-like bodies and metals that yield, and the OpenFOAM backend, which solves laminar flow in 2D and 3D, steady or in time, with heat or without, end to end through the pipeline into a run directory with VTKHDF results, a `run.json` record and a Markdown and HTML report. After every solve omsys checks that the solver converged and, for heat and elasticity, that energy or force balances. Each run says [what is known of its result](reference/run-record.md#what-is-known-of-a-result), and what was not checked. Two physics blocks that exchange heat, such as a flow on OpenFOAM and a solid on FEniCSx, or a flow and a solid that it deforms, are solved together in a [coupled run](reference/coupling.md) with preCICE. The command line checks and runs cases, with `--json` output, and the MCP server serves the same commands to AI agents. [Mesh studies](reference/cli.md#mesh-studies) estimate the error of a case's mesh. A long run or verification can be started as a job, followed and cancelled. Verification benchmarks, NAFEMS LE1, the lid-driven cavity of Ghia et al. and preCICE's heated plate among them, each with a page stating its problem and reference, run in CI on every engine and report each pass/fail rule.

omsys is an open-source simulation tool for AI agents, and an orchestrator for engineering simulation. You describe a problem once in a YAML file validated by a published JSON Schema; omsys checks it against what each engine can do, translates it into that engine's own inputs, runs it in an isolated environment, and returns results in neutral formats with a report of what was done. It builds on established engines such as FEniCSx, MFEM, OpenFOAM, PETSc, preCICE and Gmsh rather than writing its own numerical kernels.

## Read next

- [omsys for AI agents](agents/index.md): how an agent discovers, writes, checks, runs and verifies a case, with two worked transcripts recorded from real sessions.
- [Does omsys help an AI agent?](evaluation/index.md): what the repository shows, what it does not show yet, and the proposed experiment that will test it.
- [Architecture overview](architecture.md): how a run works, the problem model, the code layers and the backends.
- [Architecture decision records](adr/README.md): every design decision, with its alternatives and consequences.
- [Command line](reference/cli.md): `omsys check`, `run`, `dry-run`, `report`, `query`, `picture`, `study`, `sweep`, `uncertainty`, `optimise`, `verify`, `compare`, `schema`, `catalog`, `backends` and `errors`, and their JSON output.
- [MCP server](reference/mcp.md): the commands as MCP tools, for AI agents.
- [Physics catalog](reference/catalog/index.md): the physics a case file can use, generated from the schema.
- [FEniCSx backend](reference/backends/fenicsx.md): heat conduction on dolfinx, and linear elasticity, both steady and in time.
- [MFEM backend](reference/backends/mfem.md): steady heat conduction and static linear elasticity on MFEM through PyMFEM, on one process.
- [OpenFOAM backend](reference/backends/openfoam.md): laminar, incompressible flow in 2D, steady or in time, with heat or without, on OpenFOAM, in its official container.
- [Run directory, run.json and report](reference/run-record.md): what a run writes, records and reports.
- [Verification benchmarks](reference/verification.md): benchmark files, their rules, `omsys verify` and `omsys compare`; [every benchmark](reference/benchmarks/index.md), with its problem, inputs, reference and rules.
- [Coupling](reference/coupling.md): two physics blocks that act on each other across a boundary (heat, or a flow and a solid that it deforms), and a block that takes the result of another, for thermal stress.
- [Expressions](reference/expressions.md): formulas in space and time, and the tree backends receive.
- [Parameters](reference/parameters.md): named values and `${name}` placeholders in case files.
- [Materials](reference/materials.md): materials inline or read from files by `$ref`.
- [Error codes](reference/errors.md): every error omsys reports, with how to fix it.
- [Configuration](reference/configuration.md): the user configuration file and its limits.
- [Roadmap](roadmap.md): the proposed milestones to the first release.
