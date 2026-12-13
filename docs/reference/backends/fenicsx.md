# FEniCSx backend

The `fenicsx` backend solves [`heat_transfer`](../catalog/heat_transfer.md) with the finite element method on dolfinx 0.10, steady and transient, on one or more MPI ranks ([ADR 0057](../../adr/0057-fenicsx-backend.md)).

## Installing

It runs in its own environment, which the isolated runner starts for each step:

```bash
pixi install -e fenicsx
```

`OMSYS_FENICSX_PYTHON` names another Python with dolfinx 0.10 to use instead.

## What it supports

| | |
|---|---|
| Physics | `heat_transfer`: temperature, heat flux and convection conditions; sources and values as constants or [expressions](../expressions.md) |
| Analyses | steady; transient with `solver.time` (implicit Euler, BDF2, Crank–Nicolson) |
| Elements | Lagrange, of the mesh's geometric order |
| Mesh | Gmsh `.msh` 4.1 with physical groups |
| Ranks | any number, through MPI |
| Results | `temperature.vtkhdf`: the temperature at the mesh nodes, one step per output time |

## Linear solver

| `solver.linear` | PETSc |
|---|---|
| left out, or `method: direct` | LU through MUMPS |
| `method: iterative` | conjugate gradients with BoomerAMG |
| `preconditioner: jacobi` / `ilu` / `none` | Jacobi; ILU (block Jacobi with ILU on more than one rank); none |

`relative_tolerance` and `max_iterations` apply to the iterative method, with defaults 1e-10 and 1000.

## Backend options

`solver.backend_options.fenicsx.petsc_options` sets PETSc options directly, after the ones above, for example `{ksp_type: gmres}`. A case that uses it gets the `model.not_portable` warning, and any other key is an error (`fenicsx.unknown_option`).

## Errors

- `fenicsx.temperature_not_determined`: a steady case with only heat flux conditions.
- `fenicsx.setting_not_used` (warning): `solver.nonlinear` on a linear problem.
- `fenicsx.linear_solver_failed`: the linear solver did not converge.
- `units.below_absolute_zero`: an expression gives a temperature below 0 K at a mesh node.

See [error codes](../errors.md).
