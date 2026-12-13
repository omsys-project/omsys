# Roadmap

**Status: proposal.** The order of milestones below was not part of the design decisions; it is a suggestion to be reviewed. The scope it covers is decided in [ADR 0002](adr/0002-north-star-scope-narrow-first-release.md) and [ADR 0019](adr/0019-first-release-backends-and-benchmarks.md).

Principle: get one thin slice working end to end first, then widen.

## M0 — Repository foundations

- GitHub repository, LICENSE, NOTICE, DCO check, AGENTS.md, CHANGELOG.
- Ruleset protecting `main`, squash-only merging, release workflow ([ADR 0041](adr/0041-access-branches-and-protection.md), [ADR 0042](adr/0042-versioning-and-releases.md)).
- pixi environment, ruff, mypy, pytest, pre-commit, import-linter with the layer contract ([ADR 0034](adr/0034-development-tooling.md)).
- GitHub Actions skeleton for the per-pull-request tier ([ADR 0031](adr/0031-ci.md)).
- MkDocs Material site rendering the ADRs.

## M1 — One end-to-end slice: heat conduction on FEniCSx

- `omsys.model`: first JSON Schema (`omsys/v0.1`) covering `problem.kind: field`, geometry, mesh, one material, `heat_transfer` with its mathematical character, boundary conditions, solver settings, resources; Python class generation; units with pint.
- `omsys.pipeline`: the backend, mesher and writer interfaces; the run steps.
- Gmsh meshing with named regions; neutral mesh output.
- FEniCSx adapter implementing the six-step contract, in an isolated runner, on the pinned dolfinx version ([ADR 0029](adr/0029-fenicsx-version-pin.md)).
- Gmsh in its own out-of-process runner ([ADR 0033](adr/0033-gmsh-out-of-process.md)).
- `omsys check` and `omsys run`; `run.json`; the first Markdown/HTML run report.
- `--json` output with stable error codes from the start; `omsys catalog`, `omsys schema`, `omsys backends`.
- The `limits` configuration; no command execution from case files.
- Benchmark: heat conduction against a manufactured solution, with a convergence-rate check, in CI.

## M2 — Backend swapping: MFEM and linear elasticity

- MFEM adapter, single-process through PyMFEM wheels ([ADR 0026](adr/0026-mfem-serial-via-pymfem.md)).
- `linear_elasticity` in the catalog; NAFEMS LE1 on both FEniCSx and MFEM.
- Capability manifests (including mathematical character) and the "which backends can run this" error.
- `--backend auto` and character-based solver defaults; `--retry-alternatives`.
- Cross-backend comparison in the verification suite.
- `omsys query` (statistics, probes, integrals, convergence history), post-solve checks, dry run.

## M3 — A different method: OpenFOAM

- `incompressible_flow` in the catalog.
- OpenFOAM adapter, out-of-process, writing case folders.
- Lid-driven cavity against Ghia et al.
- Nightly CI tier: full benchmarks, macOS, new engine versions.

## M4 — Coupling

- Strategy-neutral coupling section in the schema.
- Generated preCICE configuration with defaults and `advanced:` overrides.
- Conjugate heat transfer: preCICE "flow over a heated plate", OpenFOAM fluid with FEniCSx solid. Check whether the preCICE FEniCSx adapter works with a newer dolfinx, and move the pin up if so.
- Multi-rank MPI runs for coupled participants.
- Asynchronous jobs: start, status, logs, cancel.

## M5 — First release

- Release 0.1.0 through the tag-driven workflow ([ADR 0042](adr/0042-versioning-and-releases.md)): PyPI core via Trusted Publishing, conda-forge recipe, backend container images.
- MCP server (`omsys mcp`) over the now-stable JSON interface.
- Documentation and examples (the benchmarks double as examples).

## After the first release

Parallel MFEM (through a conda-forge PyMFEM package, or a C++ driver if GPU or large-scale MFEM runs become a goal), rendered result images, runtime estimates, a mesh-convergence helper, IGA (Nutils or splinepy), monolithic coupling within one backend, raw weak forms, more physics, scheduler integrations, sweeps on the public API, optimisation (OpenMDAO) and UQ (OpenTURNS), further problem kinds (`dynamic_system` on SUNDIALS, `algebraic`, `optimisation` on CasADi/IPOPT), PDF reports and plots, format-conversion plugins. A web interface or hosted service, if wanted, is a separate project ([ADR 0040](adr/0040-out-of-scope-platform-services.md)).
