# Roadmap

**Status: accepted (2026-12-13).** Scope is decided in [ADR 0002](adr/0002-north-star-scope-narrow-first-release.md), [ADR 0019](adr/0019-first-release-backends-and-benchmarks.md) and [ADR 0044](adr/0044-simulator-for-agents.md). Tasks for each milestone are drafted in [planning/milestones.md](planning/milestones.md) and tracked as GitHub Milestones and issues.

## Rules

- **A milestone is one new thing a user can do, proven by an acceptance case that runs in CI.** It closes when that case passes. Anything that does not serve the acceptance case moves to a later milestone or the backlog.
- **The user is usually an AI agent** ([ADR 0044](adr/0044-simulator-for-agents.md)). From M1 on, every acceptance case also runs as a scripted MCP session: a fixed sequence of tool calls, with no LLM in CI.

## Milestones

| | Milestone | What becomes possible | Acceptance case (in CI) |
|---|---|---|---|
| M0 | Foundation | Contributors can work safely | Foundation PRs merged with green CI; `main` and release tags protected |
| M1 | First solve | An agent or a person runs heat conduction on FEniCSx from a case file and gets results, a report and checked numbers | Manufactured-solution convergence rate within ±0.1, through the CLI and through MCP |
| M2 | Same model, two engines | One case file runs on FEniCSx or MFEM; unsupported requests are rejected with alternatives | NAFEMS LE1 passes on both; asking MFEM for 4 processes is rejected with FEniCSx suggested |
| M3 | Agent loop | An agent goes from a question to a checked answer with no human in between | A scripted MCP session writes an LE1 case, checks it, dry-runs it, runs it with `--backend auto`, queries max stress and gets a passing balance check |
| M4 | Second method | Incompressible flow on OpenFOAM | Lid-driven cavity matches Ghia et al. within tolerance |
| M5 | Coupled | OpenFOAM fluid with FEniCSx solid through a generated preCICE configuration, multi-process MPI, asynchronous jobs | Heated-plate benchmark passes in the nightly tier, started and followed as an async job over MCP |
| M6 | 0.1.0 | Anyone can install omsys with pip or conda and run the examples | Tag `v0.1.0` published through the release workflow; conda-forge recipe merged |

## M0 — Foundation

- Repository, license, NOTICE, AGENTS.md, CHANGELOG, contributing guide, code of conduct, security policy.
- pixi environment, ruff, mypy, pytest, pre-commit, import-linter layer contracts ([ADR 0034](adr/0034-development-tooling.md)).
- CI on every pull request with DCO check ([ADR 0031](adr/0031-ci.md)); docs site build.
- Rulesets protecting `main` and release tags; squash-only merging; release workflow with a protected `pypi` environment ([ADR 0041](adr/0041-access-branches-and-protection.md), [ADR 0042](adr/0042-versioning-and-releases.md)).
- Issue and PR templates, labels, Dependabot for GitHub Actions; secret scanning, Dependabot alerts and private vulnerability reporting.

## M1 — First solve

- First JSON Schema (`omsys/v0.1`): `problem.kind: field`, geometry, mesh, one material, `heat_transfer` with its mathematical character, boundary conditions, solver settings, resources; generated Python classes; units with pint.
- Pipeline interfaces and run steps; the six-step backend contract.
- Gmsh in its own runner; neutral mesh with named regions.
- FEniCSx adapter on the pinned dolfinx version, in an isolated runner.
- `omsys check`, `omsys run`, `run.json`, the Markdown/HTML report.
- Agent interface from the start: `--json` with stable error codes and JSON pointers, `omsys schema`, `omsys catalog`, `omsys backends`, `omsys errors`; the `limits` configuration; a thin MCP server exposing check, run and the listing commands.

## M2 — Same model, two engines

- MFEM adapter, single-process through PyMFEM ([ADR 0026](adr/0026-mfem-serial-via-pymfem.md)).
- `linear_elasticity` in the catalog; NAFEMS LE1 on both engines; cross-backend comparison.
- Capability manifests including mathematical character; the rejection error with alternatives, exposed over MCP.

## M3 — Agent loop

- `omsys query`: statistics, probes, integrals, convergence history.
- Post-solve checks: convergence, energy or flux balance.
- Dry run with mesh size and degrees of freedom.
- `--backend auto`, character-based solver defaults, `--retry-alternatives`.
- All of it exposed as MCP tools.

## M4 — Second method

- `incompressible_flow` in the catalog; OpenFOAM adapter, out-of-process.
- Lid-driven cavity against Ghia et al.
- Nightly CI tier: full benchmarks, macOS, new engine versions.

## M5 — Coupled

- Strategy-neutral coupling section in the schema; generated preCICE configuration with `advanced:` overrides.
- Conjugate heat transfer: OpenFOAM fluid with FEniCSx solid. Check whether the preCICE FEniCSx adapter supports a newer dolfinx, and move the pin up if so.
- Multi-process MPI for coupled participants; asynchronous jobs (start, status, logs, cancel) over CLI and MCP.

## M6 — 0.1.0

- Release 0.1.0 through the tag-driven workflow: PyPI via Trusted Publishing, conda-forge recipe, backend container images.
- Documentation for people and for agents; the benchmarks double as examples.

## After 0.1.0

Parallel MFEM (through a conda-forge PyMFEM package, or a C++ driver if GPU or large-scale MFEM runs become a goal), rendered result images, runtime estimates, a mesh-convergence helper, IGA (Nutils or splinepy), monolithic coupling within one backend, raw weak forms, more physics, scheduler integrations, sweeps on the public API, optimisation (OpenMDAO) and UQ (OpenTURNS), further problem kinds (`dynamic_system` on SUNDIALS, `algebraic`, `optimisation` on CasADi/IPOPT), PDF reports and plots, format-conversion plugins. A web interface or hosted service, if wanted, is a separate project ([ADR 0040](adr/0040-out-of-scope-platform-services.md)).
