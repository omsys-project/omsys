# 0004. Python core

- Status: Accepted
- Date: 2026-12-13

## Context

An orchestrator's job is to talk to many engines, so the language is decided by how easily it connects to them, not by raw speed. Nearly all run time is spent inside the solvers (PETSc, engine assembly, OpenFOAM), not in setup and dispatch.

## Decision

The core is written in **Python 3.11+ with full type hints**, checked statically (mypy or pyright) and validated at run time against the schema ([0005](0005-yaml-and-json-schema.md)). Backends are reached through their own Python bindings or as separate processes ([0012](0012-isolated-backend-runners.md)).

## Alternatives rejected

- **C++.** Gains direct linking and a native binary, but:
  - linking several engines into one process requires one shared build of PETSc, MPI, Boost, Kokkos, etc., which is close to impossible because each engine pins its own versions and options;
  - FEniCSx's main interface (UFL, JIT, dolfinx) is designed to be driven from Python;
  - each adapter costs several times more to write, and the contributor pool is much smaller.
- **Rust.** A clean language with good tooling, but calling C++ template libraries (deal.II, MFEM) needs C shims for every engine, MPI support and the scientific ecosystem are immature, and few computational engineers write Rust.

## Consequences

- Bindings already exist for most target engines (dolfinx, PyMFEM, petsc4py, pyprecice, gmsh, meshio, PyVista).
- Python's weak spots are managed: type errors by static typing plus schema validation; packaging by conda-forge ([0017](0017-distribution.md)); the GIL is irrelevant because parallelism comes from MPI processes.
- The core is defined by a language-neutral schema and a documented backend contract, so a C++ or Rust runtime could implement the same contract later without breaking user models. A C API, if ever needed, sits behind the versioned schema.
