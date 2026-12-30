# Milestones and tasks (draft for review)

**Status: created on GitHub (2026-12-13).** Each milestone is a [GitHub Milestone](https://github.com/omsys-project/omsys/milestones) with its acceptance case in the description, and each task is an issue (linked below). From now on GitHub is the source of truth: add, change or close tasks there, and treat this page as the original plan.

Conventions:

- Each task names the labels it gets and says when it is **done**. A task is small enough for one pull request where possible.
- Tasks marked **(agent)** are part of the agent interface ([ADR 0044](../adr/0044-simulator-for-agents.md)); they are not optional extras.
- Order within a milestone is the suggested working order.

## M0 — Foundation

Acceptance: foundation PRs merged with green CI; `main` and release tags protected.

| # | Task | Labels | Done when |
|---|---|---|---|
| [M0-1](https://github.com/omsys-project/omsys/issues/2) | Merge the skeleton PR (#1) | `type: chore`, `area: ci` | Merged into `main` with both required checks green |
| [M0-2](https://github.com/omsys-project/omsys/issues/3) | Merge the repo-foundation PR (templates, security policy, code of conduct, Dependabot, ADRs 0043–0044, this plan) | `type: chore`, `area: ci` | Merged with green CI |
| [M0-3](https://github.com/omsys-project/omsys/issues/4) | Organisation settings: 2FA required, base permission Read, repo creation by owners only, `maintainers` team with Maintain | `type: chore` | Settings visible in the org; owner only |
| [M0-4](https://github.com/omsys-project/omsys/issues/5) | Register the PyPI pending publisher for `omsys` (workflow `release.yml`, environment `pypi`) | `type: chore`, `area: ci` | Pending publisher listed on pypi.org |
| [M0-5](https://github.com/omsys-project/omsys/issues/6) | Add the contact method to `CODE_OF_CONDUCT.md` | `type: docs` | Placeholder replaced with a real contact |
| [M0-6](https://github.com/omsys-project/omsys/issues/7) | Decide the docs theme before Material for MkDocs reaches end of life (5 May 2027): stay or move to Zensical | `type: adr`, `type: docs` | ADR accepted |
| [M0-7](https://github.com/omsys-project/omsys/issues/8) | Decide whether to publish the docs site on GitHub Pages | `type: adr`, `type: docs` | Decision recorded; if yes, deploy workflow merged |

## M1 — First solve

Acceptance: heat conduction with a manufactured solution on FEniCSx; convergence rate within ±0.1 of theory, run through the CLI and through a scripted MCP session. Tested by [`tests/acceptance/test_first_solve.py`](https://github.com/omsys-project/omsys/blob/main/tests/acceptance/test_first_solve.py), which runs the shipped benchmark both ways in CI.

| # | Task | Labels | Done when |
|---|---|---|---|
| [M1-1](https://github.com/omsys-project/omsys/issues/9) | Schema `omsys/v0.1`, part 1: top level (`schema`, `problem.kind`), geometry, mesh, named regions, materials (constants only), resources | `type: feat`, `area: model` | Schema published in the repo; valid and invalid example files tested |
| [M1-2](https://github.com/omsys-project/omsys/issues/10) | Schema part 2: `heat_transfer` catalog entry with fields, parameters, boundary condition types and mathematical character | `type: feat`, `area: model` | Catalog entry and its documentation generated from one source |
| [M1-3](https://github.com/omsys-project/omsys/issues/11) | Code generation: Pydantic v2 classes from the schema, in CI; generated files never edited by hand | `type: chore`, `area: model`, `area: ci` | CI fails if generated code is out of date |
| [M1-4](https://github.com/omsys-project/omsys/issues/12) | Units: quantities with units, dimension checks, conversion to SI with pint; strict mode for bare numbers | `type: feat`, `area: model` | Tests for valid, wrong-dimension and temperature-offset cases |
| [M1-5](https://github.com/omsys-project/omsys/issues/13) | Validation errors: stable error codes, JSON pointer to the offending field, suggested fix; `omsys errors` lists all codes **(agent)** | `type: feat`, `area: model`, `area: agents` | Every validation failure in the tests has a code and pointer |
| [M1-6](https://github.com/omsys-project/omsys/issues/14) | Pipeline interfaces: the six-step backend contract, mesher and writer interfaces, serializable inputs and outputs | `type: feat`, `area: pipeline` | Interfaces in `omsys.pipeline.interfaces`, strict-typed, with a fake backend in tests |
| [M1-7](https://github.com/omsys-project/omsys/issues/15) | Isolated runner: launch a step in a separate environment or process, pass files in and out, capture logs and exit status | `type: feat`, `area: pipeline` | A fake backend runs out-of-process in tests |
| [M1-8](https://github.com/omsys-project/omsys/issues/16) | Limits configuration: ranks, wall time, disk, concurrent jobs; enforced before a run starts | `type: feat`, `area: pipeline`, `area: agents` | Over-limit runs rejected with a coded error |
| [M1-9](https://github.com/omsys-project/omsys/issues/17) | Gmsh mesher in its own runner: geometry from STEP, `.geo` or a built-in box/rectangle; named regions to physical groups | `type: feat`, `area: adapters` | Unit-square and unit-cube meshes with named boundaries produced in CI |
| [M1-10](https://github.com/omsys-project/omsys/issues/18) | FEniCSx adapter: heat conduction, steady and transient, on the pinned dolfinx version, in its own pixi environment and container | `type: feat`, `area: adapters` | Adapter passes the contract tests |
| [M1-11](https://github.com/omsys-project/omsys/issues/19) | Results and run record: VTKHDF or XDMF output with catalog field names; `run.json` with schema version, model hash, versions and environment locks | `type: feat`, `area: pipeline` | Output opens in ParaView; `run.json` validated against its own schema |
| [M1-12](https://github.com/omsys-project/omsys/issues/20) | Run report: Markdown/HTML generated from `run.json` (formulation, inputs with units, choices, convergence, checks) | `type: feat`, `area: pipeline` | Report produced for every run |
| [M1-13](https://github.com/omsys-project/omsys/issues/21) | CLI: `omsys check`, `omsys run`, `omsys schema`, `omsys catalog`, `omsys backends`, all with `--json` **(agent)** | `type: feat`, `area: cli`, `area: agents` | JSON output validated against published output schemas |
| [M1-14](https://github.com/omsys-project/omsys/issues/22) | MCP server (thin): tools for check, run, schema, catalog, backends, errors **(agent)** | `type: feat`, `area: agents` | Scripted MCP session in CI calls every tool |
| [M1-15](https://github.com/omsys-project/omsys/issues/23) | Verification harness: benchmark = case file + reference + tolerance rules; convergence-rate rule ([ADR 0032](../adr/0032-benchmark-tolerances.md)) | `type: feat`, `area: verification` | Harness runs in CI and reports pass/fail per rule |
| [M1-16](https://github.com/omsys-project/omsys/issues/24) | Acceptance case: manufactured heat-conduction solution, through CLI and MCP | `type: feat`, `area: verification`, `area: agents` | Passes in CI; milestone closes |

## M2 — Same model, two engines

Acceptance: NAFEMS LE1 passes on FEniCSx and MFEM; asking MFEM for 4 processes is rejected and FEniCSx is suggested, through the CLI and MCP. Tested by [`tests/acceptance/test_same_model_two_engines.py`](https://github.com/omsys-project/omsys/blob/main/tests/acceptance/test_same_model_two_engines.py), which runs the shipped benchmark both ways in CI.

| # | Task | Labels | Done when |
|---|---|---|---|
| [M2-1](https://github.com/omsys-project/omsys/issues/25) | `linear_elasticity` catalog entry with its mathematical character | `type: feat`, `area: model` | Entry, docs and schema tests |
| [M2-2](https://github.com/omsys-project/omsys/issues/26) | Capability manifests: methods, physics, boundary condition types, characters, parallel support, platforms; validated against a schema | `type: feat`, `area: pipeline` | FEniCSx adapter publishes a valid manifest |
| [M2-3](https://github.com/omsys-project/omsys/issues/27) | Capability check with the rejection error listing backends that can run the model **(agent)** | `type: feat`, `area: pipeline`, `area: agents` | Coded error with alternatives over CLI and MCP |
| [M2-4](https://github.com/omsys-project/omsys/issues/28) | FEniCSx adapter: linear elasticity | `type: feat`, `area: adapters` | Contract tests pass |
| [M2-5](https://github.com/omsys-project/omsys/issues/29) | MFEM adapter: heat conduction and linear elasticity, single-process via PyMFEM wheels, `parallel: false` | `type: feat`, `area: adapters` | Contract tests pass on Linux x86_64 and macOS arm64 |
| [M2-6](https://github.com/omsys-project/omsys/issues/30) | Published-benchmark rule and NAFEMS LE1 reference with cited tolerance | `type: feat`, `area: verification` | Rule and reference in the harness |
| [M2-7](https://github.com/omsys-project/omsys/issues/31) | Cross-backend comparison report (side by side, not a CI failure) | `type: feat`, `area: verification` | Report shows both engines' LE1 results |
| [M2-8](https://github.com/omsys-project/omsys/issues/32) | Acceptance case: LE1 on both engines plus the MFEM 4-process rejection, through CLI and MCP | `type: feat`, `area: verification`, `area: agents` | Passes in CI; milestone closes |

## M3 — Agent loop

Acceptance: a scripted MCP session writes an LE1 case, checks it, dry-runs it, runs it with `--backend auto`, queries max stress and gets a passing balance check.

| # | Task | Labels | Done when |
|---|---|---|---|
| [M3-1](https://github.com/omsys-project/omsys/issues/33) | `omsys query`: statistics per field and region, probe at a point, integrals over regions and boundaries, convergence history **(agent)** | `type: feat`, `area: cli`, `area: agents` | Queries tested on M1 and M2 results |
| [M3-2](https://github.com/omsys-project/omsys/issues/34) | `diagnostics()` in all adapters feeding queries and the report | `type: feat`, `area: adapters` | Both adapters return structured diagnostics |
| [M3-3](https://github.com/omsys-project/omsys/issues/35) | Post-solve checks: solver convergence, energy or flux balance per catalog entry | `type: feat`, `area: verification` | Checks reported in `run.json` and the report |
| [M3-4](https://github.com/omsys-project/omsys/issues/36) | Dry run: mesh size and degrees of freedom without solving **(agent)** | `type: feat`, `area: pipeline`, `area: agents` | Numbers match the real run |
| [M3-5](https://github.com/omsys-project/omsys/issues/37) | `--backend auto` with explicit, logged ranking rules | `type: feat`, `area: pipeline` | Choice and reasons in `run.json` |
| [M3-6](https://github.com/omsys-project/omsys/issues/38) | Solver defaults from mathematical character; `--retry-alternatives` with every attempt recorded | `type: feat`, `area: pipeline` | Tests for SPD and stiff transient defaults; retry recorded |
| [M3-7](https://github.com/omsys-project/omsys/issues/39) | MCP tools for query, dry run and auto selection **(agent)** | `type: feat`, `area: agents` | Tools covered by the scripted session |
| [M3-8](https://github.com/omsys-project/omsys/issues/40) | Agent documentation: how an agent discovers, writes, checks, runs and verifies a case; worked transcripts | `type: docs`, `area: agents` | Docs published with the site |
| [M3-9](https://github.com/omsys-project/omsys/issues/41) | Acceptance case: the full scripted MCP loop on LE1 | `type: feat`, `area: verification`, `area: agents` | Passes in CI; milestone closes |

## M4 — Second method

Acceptance: lid-driven cavity on OpenFOAM matches Ghia et al. within tolerance, through the CLI and MCP. Tested by [`tests/acceptance/test_lid_driven_cavity.py`](https://github.com/omsys-project/omsys/blob/main/tests/acceptance/test_lid_driven_cavity.py), which runs the shipped benchmark both ways in CI.

| # | Task | Labels | Done when |
|---|---|---|---|
| [M4-1](https://github.com/omsys-project/omsys/issues/42) | `incompressible_flow` catalog entry | `type: feat`, `area: model` | Entry, docs and schema tests |
| [M4-2](https://github.com/omsys-project/omsys/issues/43) | OpenFOAM adapter, out-of-process: named regions to patches, case folder generation, result collection | `type: feat`, `area: adapters` | Contract tests pass in the OpenFOAM container |
| [M4-3](https://github.com/omsys-project/omsys/issues/44) | Ghia lid-driven cavity reference with cited tolerance | `type: feat`, `area: verification` | Reference in the harness |
| [M4-4](https://github.com/omsys-project/omsys/issues/45) | Nightly CI tier: full benchmarks, macOS, new engine versions | `type: chore`, `area: ci` | Nightly workflow green |
| [M4-5](https://github.com/omsys-project/omsys/issues/46) | Acceptance case: cavity through CLI and MCP | `type: feat`, `area: verification`, `area: agents` | Passes in CI; milestone closes |

## M5 — Coupled

Acceptance: preCICE heated-plate benchmark (OpenFOAM fluid, FEniCSx solid) passes in the nightly tier, started and followed as an async job over MCP.

| # | Task | Labels | Done when |
|---|---|---|---|
| [M5-1](https://github.com/omsys-project/omsys/issues/47) | Coupling section in the schema: participants, interfaces, exchanged fields, one-way/two-way/strong | `type: adr`, `type: feat`, `area: model` | ADR and schema accepted |
| [M5-2](https://github.com/omsys-project/omsys/issues/48) | preCICE configuration generator with defaults and `advanced:` overrides | `type: feat`, `area: pipeline` | Generated XML validated by preCICE |
| [M5-3](https://github.com/omsys-project/omsys/issues/49) | Coupled launch: several MPI jobs side by side | `type: feat`, `area: pipeline` | Two-participant run in CI |
| [M5-4](https://github.com/omsys-project/omsys/issues/50) | Check the preCICE FEniCSx adapter against newer dolfinx; move the pin if it works | `type: chore`, `area: adapters` | Pin decision recorded |
| [M5-5](https://github.com/omsys-project/omsys/issues/51) | Asynchronous jobs: start, status, logs, cancel, over CLI and MCP **(agent)** | `type: feat`, `area: cli`, `area: agents` | Long fake job controllable in tests |
| [M5-6](https://github.com/omsys-project/omsys/issues/52) | Acceptance case: heated plate as an async MCP job | `type: feat`, `area: verification`, `area: agents` | Passes nightly; milestone closes |

## M6 — 0.1.0

Acceptance: tag `v0.1.0` published through the release workflow; conda-forge recipe merged.

| # | Task | Labels | Done when |
|---|---|---|---|
| [M6-1](https://github.com/omsys-project/omsys/issues/53) | Backend container images on the GitHub Container Registry | `type: chore`, `area: ci` | Images built and published from CI |
| [M6-2](https://github.com/omsys-project/omsys/issues/54) | conda-forge recipe for omsys | `type: chore`, `area: ci` | Feedstock created |
| [M6-3](https://github.com/omsys-project/omsys/issues/55) | Documentation: install, tutorials (benchmarks as examples), agent guide, reference | `type: docs` | Docs complete for 0.1.0 |
| [M6-4](https://github.com/omsys-project/omsys/issues/56) | Release 0.1.0: changelog, version bump, signed tag | `type: chore`, `area: ci` | `v0.1.0` on PyPI and GitHub Releases; milestone closes |
