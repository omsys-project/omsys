# 0058. The run directory and its record, `run.json`

- Status: Accepted
- Date: 2026-12-13
- Refines: [0014](0014-neutral-formats-and-run-record.md), [0012](0012-isolated-backend-runners.md)
- Amends: [0051](0051-backend-contract-v1.md) (`NativeCase.settings`; a non-finite residual is null)
- Amended by: [0105](0105-checking-the-models-assumptions.md) (assumptions checked in the results), [0059](0059-run-report.md) (`formulation`, `checks`)

## Context

[0014](0014-neutral-formats-and-run-record.md) promises results with catalog field names that open in ParaView, and a `run.json` per run. That record must hold the schema version, a hash of the model, backend versions and environment locks. Other ADRs add to it:

- the mathematical character ([0036](0036-mathematical-characterisation.md));
- the choices made ([0037](0037-automatic-backend-and-solver-selection.md), [0055](0055-solver-section.md));
- inputs with units and conversions ([0049](0049-unit-conversion-rules.md));
- enough to generate the run report from the record alone ([0039](0039-run-report-and-diagnostics.md)).

[0044](0044-simulator-for-agents.md) asks that the same case and environments give the same record. Until now only the tests chained the mesher and the backend (issue #19).

## Decision

- **One function runs a case:** `run_case` in `omsys.pipeline.internal.run`. It places everything in a new run directory: the case file as given, the environments' package lists, each step's request, response and log, the mesh, the native case and the results. It refuses a directory that already holds files (`run.directory_not_empty`): a run never overwrites another. In order, it:
  1. validates the case file;
  2. checks the case against the limits, the backend's manifest and its `validate`, which need no mesh, so a refused run is never meshed ([0008](0008-capability-manifests-fail-fast.md), [0053](0053-limits-configuration.md));
  3. takes a job slot, which covers meshing as well as the solve;
  4. meshes the case and checks the mesh against the manifest;
  5. runs the backend through the isolated runner.
- **`run.json` is written for every outcome.** The status is one of:
  - `invalid`: the case file did not validate;
  - `refused`: checks before the run stopped it;
  - `failed`: meshing or the run failed;
  - `succeeded`: results were written.

  It is written atomically, and validated before it is written.
  - **Errors decide the status:** a run with any error, such as passing the disk limit while results are collected, is `failed`. Warnings do not change the status.
  - **Unexpected exceptions:** any other exception is recorded as `run.unexpected_error` with status `failed`.
  - **Interrupts:** an interrupt is recorded as `run.interrupted`, then re-raised. Either way a run directory always holds its `run.json`.
- **Its schema** is hand-written, `run-v1.schema.json`, versioned `omsys-run/v1`, and ships in the package. It is the single source: the code builds the record as data and validates it against the schema. Every object sets `additionalProperties`: closed everywhere except the backend's `settings`, whose keys are the backend's own.
- **What it holds:**
  - **Versions:** omsys, the case schema, and the contract and adapter versions of the mesher and backend.
  - **The case:** the digest of the case file's bytes, `case_hash` ([0051](0051-backend-contract-v1.md)), and the digests of the geometry or mesh files it names. `case_hash` covers the case, not those files.
  - **Values:** every quantity and expression as written, with its SI value or its conversion.
  - **The analysis** and each physics block's character from the catalog.
  - **The mesh:** file, size and regions.
  - **The settings the backend applied**, defaults included.
  - **Environments**, issues, diagnostics and steps.
  - **The result files with their fields:** catalog name, physics, location, dimension and SI unit.
- **The inputs are hashed when the run starts**, before any step could change them.
- **Settings come from the backend as data.** `NativeCase` gains `settings`, the settings the backend applies as it names them, which the core records without interpreting. The FEniCSx backend records:
  - the element and degree;
  - the linear solver and whether the case or omsys chose it;
  - every PETSc option it sets, for the case's rank count;
  - the time steps, including BDF2's first step.
- **Environments are identified by what is installed.** A fixed script runs in each environment's Python and lists its conda packages from `conda-meta` and its Python distributions. The list is saved in `environments/<name>.txt` and its SHA-256 is recorded with the Python version and platform. This works for an installed omsys and for `OMSYS_FENICSX_PYTHON`, where no `pixi.lock` describes the environment. The record has a `kind` (`packages`), so container images can add `image` with a digest later. The record holds no absolute paths, user names or environment variables.
- **Results go in `results/`** (hard-linked from the native case when possible), at paths relative to the run directory.
  - **Field names are checked:** after `collect`, the core checks that every field is a result field of the case's physics in the catalog (`run.unknown_field`) and that every listed file exists (`run.missing_result`).
  - **Opening in ParaView:** the tests open the FEniCSx results with VTK's own VTKHDF reader, which ParaView uses, for a steady, a transient and a 2-rank run. They check the point and cell counts against the mesh, the field name and the time steps. VTK lives in a test-only `vtk` environment.
- **Determinism:** everything outside `volatile` is the same for the same case file and environments. The tests compare two runs of the same case with the fake backend, and with FEniCSx using a direct solve on one rank and an iterative solve on two.
  - **Paths in issue messages:** paths in the run directory are written relative to it, paths beside the case file relative to the case's folder, and other paths under the home folder start with `~`.
  - **Steps** are listed grouped by role, backend then mesher, each group in the order run.
  - **Non-finite residuals** after a diverged solve are recorded as null, so the file stays valid JSON.
  - **Environment names** identify environments, so they must be unique within a run.
  - **`volatile` holds:**
    - the start and end times;
    - the step and engine timings;
    - the result files' sizes and digests, since HDF5 files carry their write times.
- **Failures of the run itself:**
  - `run.environment_unavailable`: an environment could not be started.
  - Runner failures, such as a timeout or a step that ends without a response, are recorded with their `runner.*` codes and status `failed`.

## Alternatives rejected

- **Generating the schema from Pydantic models.** The schema would follow the code. [0005](0005-yaml-and-json-schema.md) makes published schemas the source.
- **Recording `pixi.lock`.** It is absent in an installed omsys and wrong when another Python is named.
- **Result digests in the stable part.** Identical solves give different HDF5 bytes.

## Consequences

- The CLI (`omsys run`, issue #21) and the MCP server call `run_case`. The run report (issue #20) is generated from `run.json` and the files it names.
- Derived result fields such as `heat_flux` are not written yet. They come with post-processing, after this milestone.
- CI installs the `vtk` environment, about 1.4 GB, for these checks.
