# MFEM backend

The `mfem` backend solves [`heat_transfer`](../catalog/heat_transfer.md), steady, and [`linear_elasticity`](../catalog/linear_elasticity.md), static, with the finite element method on MFEM 4.10 through PyMFEM, on one process ([ADR 0026](../../adr/0026-mfem-serial-via-pymfem.md), [ADR 0070](../../adr/0070-mfem-backend.md)). It discretises both physics as the [FEniCSx backend](fenicsx.md) does, so on the same mesh the two give the same answer.

## Installing

It runs in its own environment, which the isolated runner starts for each step:

```bash
pixi install -e mfem
```

PyMFEM comes from PyPI, which has wheels for Linux x86_64 and for macOS 14 or later on arm64 only. `OMSYS_MFEM_PYTHON` names another Python with PyMFEM 4.10 to use instead.

## What it supports

| | |
|---|---|
| Physics | `heat_transfer`: temperature, heat flux and convection conditions; sources and values as constants or [expressions](../expressions.md) |
| | `linear_elasticity`: displacement (by component), traction and pressure conditions; body force; thermal expansion, with a temperature given or [taken from a heat block](../coupling.md#one-block-after-the-other); plane stress or plane strain in 2D |
| Material properties | constant, or varying with the position ([materials](../materials.md#properties-that-vary)); one that depends on the temperature is refused |
| Analyses | steady only: a transient case is refused, naming the backends that can run it |
| Elements | Lagrange, of the mesh's geometric order (1 or 2); vector Lagrange for the displacement |
| Mesh | Gmsh `.msh` 4.1 with physical groups; triangles and tetrahedra of order 1 or 2 |
| Ranks | one: `parallel: false` |
| Dry runs | yes: `omsys dry-run` counts the unknowns of each system the run solves, without solving ([ADR 0078](../../adr/0078-dry-run.md)) |
| Solver choices | yes: applies omsys's choices from the mathematical character where the case says nothing, and records `chosen_by` ([ADR 0080](../../adr/0080-solver-choices-and-retries.md)) |
| Platforms | `linux-64`, `osx-arm64` |
| Domains | several in one physics, each with its material ([materials](../materials.md#several-materials-in-one-physics)) |
| Characters | linear; elliptic |
| Results | the same files as FEniCSx: `temperature.vtkhdf`, or `displacement.vtkhdf`, `stress.vtkhdf` and `von_mises_stress.vtkhdf`, at the mesh nodes |

The stress and the von Mises stress are each projected in L2 onto continuous Lagrange elements of the mesh order, from the displacement gradient at each quadrature point, as FEniCSx does.

## Linear solver

PyMFEM's wheels have no direct sparse solver of their own and no algebraic multigrid.

| `solver.linear` | Solver |
|---|---|
| left out, or `method: direct` | SciPy's SuperLU, on the matrix MFEM assembles |
| `method: iterative` | MFEM's conjugate gradients with Jacobi |
| `preconditioner: ilu` / `none` | ILU(0); none |
| `preconditioner: amg` | refused: `mfem.preconditioner_not_available` |

`relative_tolerance` and `max_iterations` apply to the iterative method, with defaults 1e-10 and 1000. The run record names the implementation in `backend.settings.linear_solver.implementation`.

## Errors

- `backend.unsupported_boundary_condition`: a `symmetry` condition; on a plane along the axes, hold the displacement component instead.
- `backend.not_well_posed`: a steady heat case with only heat flux conditions; an elasticity case whose displacement conditions leave the body free to slide or to rotate, found before it is solved.
- `backend.setting_not_used` (warning): `solver.nonlinear` on a linear problem.
- `backend.solver_failed`: the iterative solver did not converge, or the direct solve found the matrix singular.
- `backend.timed_out`: the run passed its wall time and was stopped.
- `mfem.unknown_option`: `solver.backend_options.mfem`; this backend has no options.
- `mfem.preconditioner_not_available`: `preconditioner: amg`.
- `mfem.unsupported_element`: a mesh with elements other than triangles and tetrahedra, or of order 3 or more.
- `units.below_absolute_zero`: a prescribed or ambient temperature below 0 K at a node of its boundary.

See [error codes](../errors.md).
