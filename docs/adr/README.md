# Architecture Decision Records

Each file records one decision: its context, the decision, the alternatives rejected, and the consequences.
A decision is changed by writing a new ADR that supersedes the old one, never by editing an accepted ADR's decision.

Format: `NNNN-short-title.md`, status one of `Proposed`, `Accepted`, `Superseded by NNNN`.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-orchestrator-over-existing-engines.md) | Orchestrator over existing engines | Accepted |
| [0002](0002-north-star-scope-narrow-first-release.md) | North-star scope, narrow first release | Accepted |
| [0003](0003-license-apache-2-and-dco.md) | Apache-2.0 core, engine-compatible adapters, DCO | Accepted |
| [0004](0004-python-core.md) | Python core | Accepted |
| [0005](0005-yaml-and-json-schema.md) | YAML case files validated by a published JSON Schema | Accepted |
| [0006](0006-partitioned-coupling-precice.md) | Partitioned coupling through preCICE first | Accepted |
| [0007](0007-pre-and-post-processing-scope.md) | Meshing and post-processing in scope; CAD and GUI out | Accepted |
| [0008](0008-capability-manifests-fail-fast.md) | Capability manifests; reject unsupported models up front | Accepted |
| [0009](0009-mpi-from-first-release.md) | MPI launching and resource hints from the first release | Accepted |
| [0010](0010-verification-suite-gates-adapters.md) | Shared verification suite gates every adapter | Accepted |
| [0011](0011-physics-catalog.md) | Named physics catalog first, raw weak forms later | Accepted |
| [0012](0012-isolated-backend-runners.md) | Isolated backend runners by default | Accepted |
| [0013](0013-units.md) | Units in the schema, converted centrally to SI | Accepted |
| [0014](0014-neutral-formats-and-run-record.md) | Neutral mesh/result formats, named regions, run record | Accepted |
| [0015](0015-name-hosting-governance.md) | Name, hosting and governance | Accepted |
| [0016](0016-backend-adapter-contract.md) | Five-step backend adapter contract and plugin discovery | Accepted |
| [0017](0017-distribution.md) | conda-forge first, pip core, per-backend containers | Accepted |
| [0018](0018-generated-precice-config.md) | Generate the preCICE configuration from the model | Accepted |
| [0019](0019-first-release-backends-and-benchmarks.md) | First-release backends and benchmarks | Accepted |
| [0020](0020-agent-rules.md) | Rules for AI agents, including no attribution | Accepted |
| [0021](0021-layered-architecture.md) | Four-layer architecture enforced in CI | Accepted |
| [0022](0022-solver-settings.md) | Common solver settings plus per-backend options | Accepted |
| [0023](0023-materials.md) | Materials inline or by reference | Accepted |
| [0024](0024-geometry.md) | Geometry from files or a few built-in shapes | Accepted |
| [0025](0025-deferred-features.md) | Sweeps, optimisation, UQ and restart deferred | Accepted |
| [0026](0026-mfem-serial-via-pymfem.md) | MFEM backend single-process through PyMFEM for the first release | Accepted |
| [0027](0027-ai-agents-first-class.md) | AI agents as first-class users | Accepted |
| [0028](0028-resource-limits-and-no-command-execution.md) | Resource limits; case files cannot run commands | Accepted |
| [0029](0029-fenicsx-version-pin.md) | One pinned FEniCSx version per release | Accepted |
| [0030](0030-supported-platforms.md) | Supported platforms | Accepted |
| [0031](0031-ci.md) | CI on GitHub Actions in two tiers | Accepted |
| [0032](0032-benchmark-tolerances.md) | Benchmark pass/fail rules | Accepted |
| [0033](0033-gmsh-out-of-process.md) | Gmsh always out-of-process | Accepted |
| [0034](0034-development-tooling.md) | Development tooling | Accepted |
| [0035](0035-problem-kinds.md) | Every problem type as the long-term goal; field problems first | Accepted |
| [0036](0036-mathematical-characterisation.md) | Mathematical characterisation of each problem | Accepted |
| [0037](0037-automatic-backend-and-solver-selection.md) | Automatic backend and solver defaults; recovery only on request | Accepted |
| [0038](0038-natural-language-outside-core.md) | Natural-language input stays outside the core | Accepted |
| [0039](0039-run-report-and-diagnostics.md) | A generated report for every run; diagnostics as a sixth adapter step | Accepted |
| [0040](0040-out-of-scope-platform-services.md) | No web app, database or cluster platform in the core | Accepted |
| [0041](0041-access-branches-and-protection.md) | Access, branches and protection of `main` | Accepted |
| [0042](0042-versioning-and-releases.md) | Versioning and releases | Accepted |
| [0043](0043-agents-md-only.md) | AGENTS.md is the only agent instructions file | Accepted |
| [0044](0044-simulator-for-agents.md) | omsys is the simulation tool for AI agents | Accepted |
| [0045](0045-docs-theme-and-hosting.md) | Docs theme for now, and publishing on GitHub Pages | Accepted |
| [0046](0046-schema-v0-1-part-1.md) | Schema `omsys/v0.1`, part 1: top level, geometry, mesh, regions, materials, resources | Accepted |
| [0047](0047-physics-section-and-heat-transfer.md) | Physics section and the `heat_transfer` catalog entry | Accepted |
| [0048](0048-generated-python-classes.md) | Python classes generated from the schema | Accepted |
| [0049](0049-unit-conversion-rules.md) | Unit conversion rules | Accepted |
| [0050](0050-validation-errors.md) | Validation errors and the JSON output envelope | Accepted |
| [0051](0051-backend-contract-v1.md) | Backend contract v1: stateless steps, typed messages, the case in SI | Accepted |
| [0052](0052-isolated-runner.md) | The isolated runner: one worker process per step, files in and out | Accepted |
| [0053](0053-limits-configuration.md) | The limits configuration | Accepted |
| [0054](0054-gmsh-mesher.md) | The Gmsh mesher: its own environment, named regions as physical groups | Accepted |
| [0055](0055-solver-section.md) | The `solver` section of schema `omsys/v0.1` | Accepted |
| [0056](0056-expression-parser-and-tree.md) | The expression parser and the tree backends receive | Accepted |
| [0057](0057-fenicsx-backend.md) | The FEniCSx backend | Accepted |
| [0058](0058-run-directory-and-record.md) | The run directory and its record, `run.json` | Accepted |
| [0059](0059-run-report.md) | The run report, generated from `run.json` | Accepted |
| [0060](0060-cli-commands.md) | The first CLI commands and their JSON output | Accepted |
| [0061](0061-mcp-server.md) | The MCP server | Accepted |
| [0062](0062-verification-harness.md) | The verification harness | Accepted |
| [0063](0063-parameters-and-placeholders.md) | Parameters and `${name}` placeholders | Accepted |
| [0064](0064-material-files.md) | Material files by `$ref` | Accepted |
| [0065](0065-trusted-input-files-and-whole-run-limits.md) | Gmsh files and material paths are trusted input; limits bound the whole run | Accepted |
| [0066](0066-linear-elasticity.md) | The `linear_elasticity` catalog entry | Accepted |
| [0067](0067-capability-manifest-platforms-and-characters.md) | Capability manifests: platforms, mathematical characters and a published schema | Accepted |
| [0068](0068-refusal-names-capable-backends.md) | A refusal names the backends that can run the case | Accepted |
| [0069](0069-fenicsx-linear-elasticity.md) | Linear elasticity in the FEniCSx backend | Accepted |
| [0070](0070-mfem-backend.md) | The MFEM backend | Accepted |
| [0071](0071-benchmarks-for-every-end-to-end-check.md) | Every end-to-end check of computed numbers is a benchmark | Accepted |
| [0072](0072-published-benchmark-values.md) | Published benchmark values and the point-value rule | Accepted |
| [0073](0073-comparing-backends.md) | Comparing backends on one benchmark, side by side | Accepted |
| [0074](0074-no-condition-is-dropped.md) | No boundary condition is dropped, and no result is not a number | Accepted |
| [0075](0075-querying-results.md) | Querying a run's results: `omsys query` | Accepted |
| [0076](0076-diagnostics-measured-alike.md) | Diagnostics measured the same way by every backend | Accepted |
| [0077](0077-checks-after-the-solve.md) | Checks after the solve: convergence and balance | Accepted |
| [0078](0078-dry-run.md) | Dry runs: the size of a case without solving it | Accepted |
| [0079](0079-backend-auto.md) | `--backend auto`: ranking rules, recorded | Accepted |
| [0080](0080-solver-choices-and-retries.md) | Solver settings from the mathematical character; retries on request | Accepted |
| [0081](0081-stopping-engines-and-malformed-input.md) | Stopping a run stops its engine; malformed input is refused by name | Accepted |
| [0082](0082-supports-checked-on-the-mesh.md) | The supports of an elastic body are checked on the mesh | Accepted |
| [0083](0083-incompressible-flow.md) | The `incompressible_flow` catalog entry | Accepted |
| [0084](0084-openfoam-backend.md) | The OpenFOAM backend | Accepted |
| [0085](0085-published-profiles.md) | Published profiles, and the lid-driven cavity | Accepted |
| [0086](0086-nightly-ci.md) | The nightly CI tier | Accepted |
| [0087](0087-asynchronous-jobs.md) | Asynchronous jobs: start, status, logs, cancel | Accepted |
| [0088](0088-dolfinx-0-11.md) | The FEniCSx pin moves to dolfinx 0.11 | Accepted |
| [0089](0089-coupling-section.md) | The `coupling` section | Accepted |
| [0090](0090-precice-configuration.md) | The generated preCICE configuration, and where preCICE comes from | Accepted |
| [0091](0091-coupled-runs.md) | How a coupled case is run | Accepted |
| [0092](0092-fenicsx-in-a-coupled-run.md) | FEniCSx in a coupled run | Accepted |
| [0093](0093-thermal-flow.md) | Flow that carries heat | Accepted |
| [0094](0094-openfoam-in-a-coupled-run.md) | OpenFOAM in a coupled run | Accepted |
| [0095](0095-heated-plate.md) | The heated plate, acceptance case of the coupled milestone | Accepted |
| [0096](0096-openfoam-cells-around-the-nodes.md) | OpenFOAM solves on cells around the mesh nodes | Accepted |
| [0097](0097-engines-end-with-omsys.md) | An engine ends when omsys ends | Accepted |
| [0098](0098-quadrilaterals-and-hexahedra.md) | Results on quadrilaterals and hexahedra | Accepted |
| [0099](0099-values-along-a-line.md) | Values along a line, at several points, and with units | Accepted |
| [0100](0100-schema-parts-and-examples.md) | Parts of a schema, shipped examples, and the unit of geometry files | Accepted |
| [0101](0101-finer-mesh-near-regions.md) | A finer mesh near named regions | Accepted |
| [0102](0102-what-the-mesh-turned-out-to-be.md) | Region sizes and element quality in the run record | Accepted |
| [0103](0103-inspect-a-geometry.md) | List what a geometry holds before writing the case | Accepted |
| [0104](0104-the-problem-in-words.md) | Say the problem in plain words, with the total of each load | Accepted |
| [0105](0105-checking-the-models-assumptions.md) | Check the model's assumptions in the results | Accepted |
| [0106](0106-mesh-studies.md) | Estimate the error of a case's mesh | Accepted |
| [0107](0107-credibility-summary.md) | Say what is known of a result, and what was not checked | Accepted |
| [0108](0108-thermal-expansion.md) | Thermal expansion in `linear_elasticity`, and optional parts of a physics | Accepted |
| [0109](0109-blocks-solved-in-turn.md) | A physics block takes a field from another, and is solved after it | Accepted |
| [0110](0110-varying-material-properties.md) | Material properties that vary with the position or the temperature | Accepted |
| [0111](0111-several-domains-in-one-physics.md) | One physics on several domains, each with its material | Accepted |
| [0112](0112-open-and-transient-flow.md) | Flow without heat: an outlet, slip and time | Accepted |
| [0113](0113-buoyancy.md) | Buoyancy in a flow that carries heat | Accepted |
| [0114](0114-balance-of-flows.md) | The balance of a flow | Accepted |
| [0115](0115-flow-on-quadrilaterals.md) | Flow on quadrilaterals and mixed meshes | Accepted |
| [0116](0116-flow-in-three-dimensions.md) | Flow in three dimensions | Accepted |
| [0117](0117-round-and-combined-shapes.md) | Round and combined shapes | Accepted |
| [0118](0118-planes-of-symmetry.md) | Planes of symmetry in any direction | Accepted |
| [0119](0119-elastic-bodies-in-time.md) | Elastic bodies in time | Accepted |
| [0120](0120-output-times-and-adaptive-steps.md) | Output times and time steps that adapt | Accepted |
| [0121](0121-large-deformations.md) | Large deformations of rubber-like bodies | Accepted |
| [0122](0122-materials-that-yield.md) | Materials that yield | Accepted |
| [0123](0123-geometry-templates.md) | Templates of common parts | Accepted |
| [0124](0124-monolithic-coupling.md) | Two blocks solved as one system | Accepted |
| [0125](0125-flow-with-a-deforming-solid.md) | A flow with a solid that deforms | Accepted |
| [0126](0126-parameter-sweeps.md) | Parameter sweeps | Accepted |
| [0127](0127-pictures-of-results.md) | Pictures of the results | Accepted |
| [0128](0128-no-partitioning-preferences.md) | No partitioning preferences in a case | Accepted |
| [0129](0129-weak-forms.md) | An equation of the user's own, as a weak form | Accepted |
| [0130](0130-dynamic-systems.md) | Dynamic systems: ordinary differential equations as a problem kind | Accepted |
| [0131](0131-plots-and-no-pdf.md) | Plots in the report, and no PDF | Accepted |
| [0132](0132-uncertainty.md) | Uncertainty from uncertain parameters | Accepted |
| [0133](0133-optimisation.md) | Optimisation over a case's parameters | Accepted |
| [0134](0134-continuing-a-run.md) | Going on from a run that was stopped | Accepted |
