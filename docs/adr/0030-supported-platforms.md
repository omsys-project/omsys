# 0030. Supported platforms

- Status: Accepted
- Date: 2026-12-13

## Context

Facts as of 2026-12-13: dolfinx on conda-forge for Windows ships without PETSc; OpenFOAM has no native Windows build; conda-forge's MFEM has no Windows build; PyMFEM wheels cover only Linux x86_64 and macOS arm64.

## Decision

- **Linux** (x86_64, plus aarch64 where the engines allow): the main platform. Everything runs natively and is fully tested.
- **macOS** (Apple Silicon): core, FEniCSx and MFEM run natively; OpenFOAM runs through its container.
- **Windows:** supported only through WSL2 or containers. No native Windows support.

## Consequences

- CI runs on Linux for every change and on macOS nightly ([0031](0031-ci.md)).
- Each backend's manifest lists its platforms; `omsys check` reports when a backend isn't available on the current one.
