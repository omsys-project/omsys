# 0017. conda-forge first, pip core, per-backend containers

- Status: Accepted
- Date: 2026-12-13

## Context

Most engines (dolfinx, PETSc, MPI, OpenFOAM) cannot be installed reliably with pip, but are available on conda-forge or as official containers. The core itself is pure Python.

## Decision

- **conda-forge** is the primary channel for omsys and its backends.
- The pure-Python **core is also on PyPI**.
- Each backend has a **container image** (Docker, usable by Apptainer on HPC) for clusters and for isolated runs.
- Development uses **pixi** with lockfiles; lockfiles also feed the run record ([0014](0014-neutral-formats-and-run-record.md)).

## Consequences

- Backend environments are defined declaratively and reproducibly.
- Exception: the MFEM runner environment installs PyMFEM from PyPI, since it is not on conda-forge ([0026](0026-mfem-serial-via-pymfem.md)).
- Platform coverage per backend follows what conda-forge and the engine support (see Open questions in [architecture.md](../architecture.md)).
