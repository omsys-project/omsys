# 0007. Meshing and post-processing in scope; CAD and GUI out

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0033](0033-gmsh-out-of-process.md)

## Context

Without meshing, users must bring meshes in each engine's format, which defeats backend swapping. A GUI or CAD modeller would grow the project past what a small team can maintain.

## Decision

In scope, all through existing tools:

- geometry from STEP or a Gmsh script (or a few built-in shapes, [0024](0024-geometry.md)),
- meshing with **Gmsh**,
- mesh conversion with **meshio**,
- results written as VTKHDF or XDMF/HDF5 ([0014](0014-neutral-formats-and-run-record.md)), viewable in ParaView, with optional PyVista helpers.

Out of scope: CAD modelling and any GUI. The CLI and Python API must be good enough that a GUI could be built on them later, by this project or others.

## Consequences

- The pipeline is geometry → neutral mesh → solver → neutral results.
- Gmsh becomes a dependency of the meshing step. It is GPL-2.0-or-later (with a linking exception), so the core calls it out-of-process until a legal review says otherwise ([0003](0003-license-apache-2-and-dco.md)).
