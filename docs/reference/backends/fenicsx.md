# FEniCSx backend

The `fenicsx` backend solves [`heat_transfer`](../catalog/heat_transfer.md) with the finite element method on dolfinx 0.10, steady and transient, on one or more MPI ranks ([ADR 0057](../../adr/0057-fenicsx-backend.md)).

## Installing

It runs in its own environment, which the isolated runner starts for each step:

```bash
pixi install -e fenicsx
```

`OMSYS_FENICSX_PYTHON` names another Python with dolfinx 0.10 to use instead.

MPICH uses its OFI network layer (`MPIR_CVAR_CH4_NETMOD=ofi`). On Linux, conda-forge's MPICH would otherwise pick UCX, which fails to start on some machines. Set the variable yourself to choose another layer.

## What it supports

| | |
|---|---|
| Physics | `heat_transfer`: temperature, heat flux and convection conditions; sources and values as constants or [expressions](../expressions.md) |
| Analyses | steady; transient with `solver.time` (implicit Euler, BDF2, Crank–Nicolson) |
| Elements | Lagrange, of the mesh's geometric order |
| Mesh | Gmsh `.msh` 4.1 with physical groups |
| Ranks | any number, through MPI |
| Platforms | `linux-64`, `linux-aarch64`, `osx-arm64` |
| Characters | linear; elliptic (steady) and parabolic (transient) |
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

Only solver and preconditioner options pass, each with a single word or number as its value: names starting `ksp_` (type, tolerances, iteration limit, restart, norm), `pc_` (type, factorisation, Hypre and GAMG settings, Jacobi, SOR, ASM overlap), `sub_` (block solver) and `mat_mumps_icntl_`/`mat_mumps_cntl_`. Options that write files (`ksp_view`, `log_view`, monitors with a file), read files (`options_file`) or load code (`pc_type: python`) are refused with `fenicsx.option_not_allowed`.

## Errors

- `backend.not_well_posed`: a steady case with only heat flux conditions.
- `backend.setting_not_used` (warning): `solver.nonlinear` on a linear problem.
- `backend.solver_failed`: the linear solver did not converge.
- `backend.timed_out`: the run passed its wall time and was stopped.
- `fenicsx.unknown_option`, `fenicsx.option_not_allowed`: a backend option this backend does not pass through.
- `units.below_absolute_zero`: an expression gives a temperature below 0 K at a mesh node where it applies: anywhere for the initial temperature, on its boundary for a boundary value or ambient.

See [error codes](../errors.md).
