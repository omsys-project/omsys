# 0001. Orchestrator over existing engines

- Status: Accepted
- Date: 2026-12-13

## Context

The goal is one open-source tool that can set up and solve engineering problems with different numerical methods (FEM, FVM, IGA, ...), different physics, and coupling between them. Mature engines already exist for each method (FEniCSx, MFEM, deal.II, DUNE, OpenFOAM, SU2, Nutils, PETSc, preCICE). Writing new numerical kernels would duplicate decades of work.

## Decision

omsys is an **orchestrator / meta-framework**. It owns:

- a solver-neutral problem model (geometry, mesh, fields, physics, boundary conditions, materials, coupling, solver settings),
- adapters that translate that model into calls to existing engines,
- the CLI and Python API, the pipeline that runs a case, and the verification suite.

The engines do the numerics. Format conversion between tools (reading Abaqus `.inp`, Nastran, OpenFOAM cases, Exodus, ...) is added over time as I/O plugins, reusing meshio where possible.

## Alternatives rejected

- **Converter / interop hub only.** Useful, but doesn't solve problems; it becomes a plugin category instead.
- **A new unified solver framework** with its own kernels on PETSc (a new MOOSE or FEniCS). Contradicts "don't reinvent the wheel" and is far beyond a small team.

## Consequences

- The quality of omsys is bounded by its problem model and adapters, so these get the most design care.
- Every feature must be expressible in the neutral model; engine-specific features need an escape hatch ([0022](0022-solver-settings.md)).
- omsys depends on external projects' release cycles and APIs; adapters must pin and test engine versions.
