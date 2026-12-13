# 0019. First-release backends and benchmarks

- Status: Accepted
- Date: 2026-12-13

## Decision

**Backends**

- **FEM:** FEniCSx (dolfinx) and MFEM (through PyMFEM).
- **FVM:** OpenFOAM, out-of-process, through case files.
- **Coupling:** preCICE, with its official OpenFOAM adapter and FEniCSx adapter.
- All backends run in isolated runners by default; in-process is an optimisation, not a property of any backend ([0012](0012-isolated-backend-runners.md)).

**Benchmarks** ([0010](0010-verification-suite-gates-adapters.md))

- Heat conduction against an exact manufactured solution, with a convergence-rate check.
- NAFEMS LE1 (linear elasticity, elliptic membrane).
- Lid-driven cavity flow against Ghia et al.
- One coupled case: the preCICE tutorial "flow over a heated plate" (conjugate heat transfer). The tutorial exists with an OpenFOAM fluid and a FEniCSx solid participant.

**IGA** is deferred to the next release. The schema reserves room for spline geometry now ([0024](0024-geometry.md)). The Python-usable candidates are **Nutils** (MIT, pure Python, maintained) and **splinepy** (MIT, spline/NURBS building blocks, maintained). GeoPDEs (Octave/MATLAB) and PetIGA (C on PETSc) do not fit a Python core directly.

## Known risks (verified 2026-12-13)

1. **PyMFEM packaging.** PyMFEM is not on conda-forge, and its PyPI wheels are serial only. **Resolved by [0026](0026-mfem-serial-via-pymfem.md):** MFEM runs single-process from the PyPI wheels in the first release.
2. **FEniCSx adapter version lag.** The preCICE FEniCSx adapter (v1.0.2, 2026-10) targets dolfinx 0.10. conda-forge has dolfinx 0.11, and dolfinx 0.12 was released 2026-12-11. The FEniCSx backend must pin a dolfinx version the adapter supports, and the coupled benchmark depends on it. Fallback: pin dolfinx 0.10 in the coupled runner's environment, which isolated runners make possible.
3. **Windows.** OpenFOAM has no native Windows build, and conda-forge's dolfinx for Windows ships without PETSc. See Open questions in [architecture.md](../architecture.md).

## Consequences

- MFEM and FEniCSx together prove that the same FEM model runs on two engines; OpenFOAM proves a different method; the heated-plate case proves cross-engine coupling.
