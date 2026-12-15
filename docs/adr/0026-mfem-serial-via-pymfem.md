# 0026. MFEM backend: single-process through PyMFEM for the first release

- Status: Accepted
- Date: 2026-12-13
- Resolves: risk 1 in [0019](0019-first-release-backends-and-benchmarks.md)
- Refined by: [0070](0070-mfem-backend.md)

## Context

MFEM's role in the first release is to prove that the same FEM model runs on two engines with matching answers ([0019](0019-first-release-backends-and-benchmarks.md)). Facts as of 2026-12-13:

- **PyMFEM** (PyPI package `mfem`, v4.10.0.3, wrapping MFEM 4.10) has wheels for Linux x86_64 and macOS arm64 only, and they are **serial only**. A parallel build means compiling it from source. It is not on conda-forge.
- **conda-forge `mfem`** (C++) is at 4.8 while upstream is at 4.10. It has MPI builds but no CMake config files and no HDF5, has no Windows build, and its Gmsh reader handles only format 2.2. The 4.9/4.10 updates are open, unmerged pull requests.

## Decision

- The MFEM backend uses the **PyMFEM wheels from PyPI**, inside its own isolated runner environment ([0012](0012-isolated-backend-runners.md)).
- It runs **on a single process** in the first release. Its capability manifest declares `parallel: false`, so `omsys check` rejects `ranks > 1` for MFEM and names backends that can run in parallel ([0008](0008-capability-manifests-fail-fast.md)).
- Supported platforms for this backend are those PyMFEM ships wheels for: Linux x86_64 and macOS arm64.
- The coupled heated-plate benchmark uses FEniCSx as the solid; MFEM does not take part in coupling in the first release.
- Parallel MFEM is a post-release roadmap item, through either a conda-forge PyMFEM package or a C++ driver if GPU or large-scale MFEM runs become a goal.

## Alternatives rejected

- **Build parallel PyMFEM ourselves.** A complex build that breaks on every MFEM release.
- **Publish PyMFEM on conda-forge now.** The right long-term fix, but slow and needs a long-term maintainer; deferred.
- **A C++ driver on top of MFEM.** conda-forge's MFEM is too old to build on, so this means building MFEM ourselves *and* writing C++ per physics: the most expensive option for the backend that matters least in the first release. It is the right choice later if MFEM's strengths (GPU, high order at scale, adaptive refinement) become goals.

## Consequences

- omsys stays Python-only for the first release.
- [0009](0009-mpi-from-first-release.md) is clarified: the schema and orchestrator support MPI from the first release, but not every backend must.
- [0017](0017-distribution.md) gets an exception: the MFEM runner environment installs PyMFEM from PyPI.
