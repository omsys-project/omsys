# Changelog

All notable changes to omsys are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/) ([ADR 0042](docs/adr/0042-versioning-and-releases.md)).

## [Unreleased]

### Added

- Architecture decision records 0001–0042, architecture overview and roadmap.
- Project skeleton: the four code layers, pixi environment, ruff, mypy, pytest, import-linter layer contracts, pre-commit hooks.
- CI on every pull request, with a DCO sign-off check; documentation site build.
- Tag-driven release workflow publishing to PyPI through Trusted Publishing.
- Code of conduct, security policy, issue and pull request templates, Dependabot for GitHub Actions.
- ADR 0043 (AGENTS.md only) and ADR 0044 (omsys is the simulation tool for AI agents); milestone plan M0–M6.
- Documentation site published on GitHub Pages (ADR 0045).
- Case-file schema `omsys/v0.1`, part 1: top level, geometry, mesh, named regions, constant materials and resources, shipped in the package; case files are read with YAML 1.2 number rules (ADR 0046).
- Physics section and the `heat_transfer` catalog entry in schema `omsys/v0.1`, with expressions in space and time for sources and boundary values; catalog reference pages generated from the schema (ADR 0047).
- Pydantic v2 classes generated from the schema (`omsys.model.generated.omsys_v0_1.CaseFile`), with a CI check that fails when they are out of date (ADR 0048).
- Units: every quantity in a case is checked against its expected dimension and converted to SI with pint, with temperature offsets handled, errors reported with JSON pointers, and warnings for plain numbers in strict mode (ADR 0049).
- Validation with stable, dotted error codes: every problem in a case file is reported with a JSON pointer, expected and found values, alternatives and a suggested fix; duplicate YAML keys and non-finite numbers are errors; cross-field rules for regions, materials and geometry (ADR 0050).
- `omsys errors` lists every error code; with `--json` it writes the `omsys-output/v1` envelope shared by all commands. Error codes are also listed in the reference docs.
- Backend contract `omsys-backend/v1` in `omsys.pipeline.interfaces`: the six stateless steps, mesher and result-writer interfaces, and JSON-serializable messages; backends receive the case in SI as the generated `CaseFile`, and the core checks a case against a backend's capability manifest before anything runs (ADR 0051).
- Isolated runner: each backend step runs in a worker process in the backend's environment, with request, response and log files per step, exit status and duration recorded, a time limit on `run`, and coded errors for steps that raise, crash or time out (ADR 0052).
- Limits configuration: `[limits]` in the user's `config.toml` bounds MPI ranks, wall time, disk use and concurrent runs; over-limit runs are rejected before they start, or stopped, with `limits.*` codes (ADR 0053).
- Gmsh mesher in its own `gmsh` environment, run through the isolated runner: rectangles, boxes, STEP and `.geo` geometry or an existing mesh; named regions from built-in names, physical groups and `regions` selectors become physical groups in a `.msh` 4.1 file; unknown or wrong-kind region names and mesh problems are reported with codes (ADR 0054).
- `solver` section in schema `omsys/v0.1`: time stepping (a case with `solver.time` is transient), nonlinear and linear solver settings, and `backend_options` passed through as data with a not-portable warning; transient runs require their initial values and material properties (ADR 0055).
- Expression parser: formulas are parsed into a typed tree that backends receive with their unit conversion, never evaluated as code; syntax errors, unknown names and functions, overlong formulas and `t` in steady runs are reported with codes and columns (ADR 0056).
- FEniCSx backend on dolfinx 0.10, in its own `fenicsx` environment: steady and transient heat conduction (implicit Euler, BDF2, Crank-Nicolson) on one or more MPI ranks, with a direct or iterative linear solver, PETSc options passed through, and the temperature written to VTKHDF; verified against exact, manufactured and temporal-order solutions (ADR 0057).
- Run directory and `run.json` (schema `omsys-run/v1`): every run of a case is validated, meshed, solved and recorded in a new directory, with the case and input digests, every value and its SI conversion, the mathematical character, the backend settings applied, each environment's package list, issues, diagnostics and steps; results keep catalog field names and open with VTK's VTKHDF reader (ADR 0058).
- Parameters: a case may name values under `parameters` and use them as `${name}` placeholders wherever a quantity goes; they are replaced before the case is checked, so the SI case, its hash and the backends see only resolved values, and misplaced, undefined and unused placeholders are reported with `parameter.*` codes (ADR 0063).
- Acceptance case of milestone M1: the manufactured heat-conduction benchmark converges at rate 2 ± 0.1 on FEniCSx, through the `omsys` command line and through a scripted MCP session, in CI (`tests/acceptance`).
- Material files: a material can be read from a local YAML or JSON file with `{$ref: path}`, relative to the case file; the file holds properties only, a missing or invalid file gives `material.file_not_found` or `material.invalid_file` at the `$ref`, and the run record lists each file read with its digest (ADR 0064).
- Verification harness: `omsys verify` and the MCP tool `verify` run a benchmark file (schema `omsys-benchmark/v1`) once per refinement level, measure the L2 error of each result against the exact solution and report each convergence-rate rule as passed or failed; the first benchmark, steady heat conduction on the unit square, runs in CI; measuring needs the `verify` extra (ADR 0062).
- Fixed: the Gmsh mesher ignored a `mesh.size` larger than Gmsh's own point sizes for shapes and STEP files, so sizes 0.5, 0.25 and 0.125 gave the same mesh of a unit square.
- Fixed: FEniCSx failed to start MPI on some Linux machines, where MPICH picked its UCX network layer; it now uses OFI unless `MPIR_CVAR_CH4_NETMOD` is set.
- Run report: every run, whatever its status, gets `report.md` and `report.html` generated from `run.json` alone, covering the formulation and assumptions, the mathematical character, inputs as written and in SI, the mesh, the backend settings applied, convergence, the checks that ran, issues and results; `run.json` gains `formulation` and `checks` (ADR 0059).
- Command line: `omsys check`, `run`, `report`, `schema`, `catalog` and `backends`, besides `errors`, each with `--json` output following the published schema `omsys-output/v1`, closed per command, with exit codes 0, 1, 2 and 130 (ADR 0060).
- MCP server: `omsys mcp` serves `check`, `run`, `report`, `schema`, `catalog`, `backends` and `errors` as MCP tools over stdio, each returning the same `omsys-output/v1` document as the command line; needs the `mcp` extra (ADR 0061).
- Fixed: a run into a relative directory failed in the engine; FEniCSx failed on cases with no source and no flux or convection boundary.
- Diagnostics carry coded issues from the run, a time step must divide the run into whole steps, and a step that passes its wall time is stopped with every process it started (ADR 0057).
- `omsys run`, `verify` and `check --backend` take `--wall-time`, and the MCP `run`, `verify` and `check` tools `wall_time`, a shorter wall time than the limit; an invalid one is `cli.invalid_wall_time` (ADR 0065).
- ADR 0065: Gmsh files and material files a case names are trusted input, documented on the command-line, MCP and materials pages.
- Fixed: the wall-time limit bounded only the engine; it now runs from the start of the run over every step, meshing included. The disk limit counts the whole run directory and is checked while each step runs, not only after it (ADR 0065).
- Fixed: an issue from a backend with an error code omsys does not know crashed the run; backend codes need not be registered in the core (ADR 0065).
- Fixed: two runs started at once could pick the same `runs/<case>-<n>` directory.
- Fixed: the MCP tools returned a bare tool error, not a `cli.unexpected_error` document, on an error omsys did not expect.
- Fixed: `disk` limits in `KiB`, `MiB`, `GiB` and `TiB` were refused; the units in the configuration page are now the ones accepted.
- Fixed: `omsys backends` and `omsys check --backend` could wait forever on a backend that did not answer.
- Fixed: the JSON pointer of an error at the root of a benchmark file was `/`; it is now the empty pointer.
- `linear_elasticity` catalog entry in schema `omsys/v0.1`: static small-strain elasticity of an isotropic solid with plane stress or plane strain on two-dimensional meshes, displacement (per component), traction and pressure conditions, a body force, and displacement, stress and von Mises stress results; vector values are written by component (`{x, y, z}`). Catalog entries give allowed ranges to material properties (`material.out_of_range`), and a case is checked against its mesh's dimension (`model.plane_required`, `model.plane_not_allowed`, `model.component_out_of_plane`) and against the analyses its physics has (`model.unsupported_analysis`) (ADR 0066).
- Capability manifests declare the platforms a backend runs on and the mathematical characters it solves; a case is refused before meshing on another platform (`backend.unsupported_platform`) or with a character the backend does not list (`backend.unsupported_character`). The manifest schema `omsys-manifest/v1` is published by `omsys schema manifest` and the MCP `schema` tool (ADR 0067).
- When a backend's capability manifest refuses a case, `omsys check --backend`, `omsys run` and their MCP tools add `backend.cannot_run`, whose `alternatives` list the installed backends that can run it (ADR 0068).
- The FEniCSx backend solves `linear_elasticity`: static, in plane stress, plane strain or 3D, with displacement, traction and pressure conditions and a body force; it writes the displacement, the stress (projected to the mesh nodes) and the von Mises stress to VTKHDF, refuses a case left free to slide along an axis with `backend.not_well_posed`, and uses GAMG with the rigid-body modes for an iterative solve; verified against exact solutions (ADR 0069).
- MFEM backend through PyMFEM 4.10, in its own `mfem` environment on Linux x86_64 and macOS arm64: steady heat conduction and static linear elasticity on one process, discretised and written as the FEniCSx backend does; a direct solve through SciPy's SuperLU or conjugate gradients with Jacobi or ILU; a transient or multi-rank case is refused and names FEniCSx; verified against the same exact and manufactured solutions (ADR 0070).
- Verification benchmarks take two new rules, `temporal_rate` (the error against the time step) and `max_error` (nodal or L2, at a chosen time), may run their case once, without refinement levels, and give a list of expressions for a field with several components. A benchmark may cite measured data, with its source, uncertainty and licence, as its reference (ADR 0071).
- A generated documentation page for every benchmark, with its problem, its inputs as written and in SI, its reference, levels, rules and source; `pixi run reference-docs` writes them and a test fails when one is stale or missing from the navigation. The site renders TeX math (ADR 0071).
- Eighteen benchmark files for the checks that were pytest code: linear exact solutions of heat conduction (heat flux, convection, a cube, an iterative solve with each preconditioner, two MPI ranks, a fixed temperature), a temperature rising in time and the order of each time scheme, and the elasticity patch tests (plane stress, plane strain, pressure, a cube, a hanging plate on second-order elements, constant expressions, a prescribed displacement, two ranks). CI runs every benchmark on every engine, and an end-to-end test that checks computed numbers outside a benchmark fails (ADR 0071).

### Changed

- omsys now registers two backends, so `omsys run` and `omsys verify` need `--backend`, even where only one is installed; without it they stop with `cli.backend_required`.
- FEniCSx result files name their array in VTK's `Vectors` attribute by the field's name, not dolfinx's `u`.
- `heat_transfer` cases whose `conductivity`, `density` or `specific_heat` is zero or negative are refused with `material.out_of_range` (ADR 0066).
- In the SI form of a case, expressions keep only their formula; their conversion to SI is recorded beside the case instead of as `si_scale`/`si_offset` keys (ADR 0051).
- Benchmark files need a `problem` statement. In `omsys verify` results, a level's `value` is null when the benchmark runs once, and each rule's keys depend on its kind.
