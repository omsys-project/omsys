# FEniCSx backend

The `fenicsx` backend solves [`heat_transfer`](../catalog/heat_transfer.md), steady and transient, and [`linear_elasticity`](../catalog/linear_elasticity.md), static, with the finite element method on dolfinx 0.11, on one or more MPI ranks ([ADR 0057](../../adr/0057-fenicsx-backend.md), [ADR 0069](../../adr/0069-fenicsx-linear-elasticity.md)).

## Installing

It runs in its own environment, which the isolated runner starts for each step:

```bash
pixi install -e fenicsx
```

`OMSYS_FENICSX_PYTHON` names another Python with dolfinx 0.11 to use instead.

MPICH uses its OFI network layer (`MPIR_CVAR_CH4_NETMOD=ofi`). On Linux, conda-forge's MPICH would otherwise pick UCX, which fails to start on some machines. Set the variable yourself to choose another layer.

## What it supports

| | |
|---|---|
| Physics | `heat_transfer`: temperature, heat flux and convection conditions; sources and values as constants or [expressions](../expressions.md); two blocks [as one system](../coupling.md#both-blocks-as-one-system) |
| | `linear_elasticity`, at rest or in time ([ADR 0119](../../adr/0119-elastic-bodies-in-time.md)): displacement (by component), symmetry on a plane in any direction ([ADR 0118](../../adr/0118-planes-of-symmetry.md)), traction and pressure conditions; body force; thermal expansion, with a temperature given or [taken from a heat block](../coupling.md#one-block-after-the-other); in a coupled run, [the force of a flow](../coupling.md#a-flow-and-a-solid-that-deforms); plane stress or plane strain in 2D |
| | `hyperelasticity` ([ADR 0121](../../adr/0121-large-deformations.md)): large deformations of a compressible neo-Hookean body, in 3D or plane strain, with the same conditions; a pressure follows the deformed boundary |
| | `plasticity` ([ADR 0122](../../adr/0122-materials-that-yield.md)): small deformations of a body that yields by the von Mises criterion with linear isotropic hardening, in 3D or plane strain, with the same conditions |
| | `weak_form`: an equation of your own for one scalar unknown, steady, with Newton's iteration where it is not linear ([weak forms](../weak-forms.md), [ADR 0129](../../adr/0129-weak-forms.md)) |
| Dynamic systems | ordinary differential equations, on PETSc's time integrators ([dynamic systems](../dynamic-systems.md), [ADR 0130](../../adr/0130-dynamic-systems.md)) |
| Material properties | `heat_transfer`: constant, or varying with the position or the temperature. `linear_elasticity`, `hyperelasticity` and `plasticity`: constant, or varying with the position ([materials](../materials.md#properties-that-vary)) |
| Analyses | `heat_transfer`: steady; transient with `solver.time` (implicit Euler, BDF2, Crank–Nicolson). `linear_elasticity`: the same, with Crank–Nicolson when the case names no scheme. `hyperelasticity`: steady. `plasticity`: a history of loads in `t`, without inertia, with `solver.time` |
| Elements | Lagrange, of the mesh's geometric order; vector Lagrange for the displacement |
| Mesh | Gmsh `.msh` 4.1 with physical groups |
| Ranks | any number, through MPI |
| Dry runs | yes: `omsys dry-run` counts the unknowns of each system the run solves, without solving ([ADR 0078](../../adr/0078-dry-run.md)) |
| Solver choices | yes: applies omsys's choices from the mathematical character where the case says nothing, and records `chosen_by` ([ADR 0080](../../adr/0080-solver-choices-and-retries.md)) |
| Platforms | `linux-64`, `linux-aarch64`, `osx-arm64` |
| Domains | several in one physics, each with its material ([materials](../materials.md#several-materials-in-one-physics)) |
| Characters | linear, and nonlinear for a property that depends on the temperature, for large deformations, for a body that yields and for some weak forms; elliptic, parabolic, hyperbolic, and unclassified (weak forms) |
| Results | `temperature.vtkhdf`: the temperature at the mesh nodes, one step per output time |
| | `displacement.vtkhdf`, `stress.vtkhdf`, `von_mises_stress.vtkhdf`, and in time `velocity.vtkhdf`: and for `plasticity` `equivalent_plastic_strain.vtkhdf`: at the mesh nodes; the displacement with three components (z = 0 in 2D), the stress as a 3 × 3 tensor of nine components |
| | `solution.vtkhdf`: the unknown of a `weak_form`, at the mesh nodes |
| | `states.csv`: the states of a dynamic system at the written times |

The stress is a derivative of the displacement, discontinuous between elements. It and the von Mises stress are each projected in L2 onto continuous Lagrange elements of the mesh order, which smooths them; the run record says so in `backend.settings.stress`. The von Mises stress is projected on its own, not recomputed from the projected stress.

## Linear solver

| `solver.linear` | PETSc |
|---|---|
| left out, or `method: direct` | LU through MUMPS |
| `method: iterative` | conjugate gradients with BoomerAMG; for `linear_elasticity`, GAMG with the rigid-body modes; GMRES where the system is not symmetric, as for a nonlinear problem or a weak form |
| `preconditioner: jacobi` / `ilu` / `none` | Jacobi; ILU (block Jacobi with ILU on more than one rank); none |

`relative_tolerance` and `max_iterations` apply to the iterative method, with defaults 1e-10 and 1000.

## Nonlinear solver

A body that yields is solved by Newton's iteration in each step of its loads, with the stress returned to the yield surface at each point of integration. Steps are not divided on their own: where one finds no equilibrium, the run ends with `backend.solver_failed` and the time it happened at. Use `mesh.order: 2` where much of the body yields, since linear triangles and tetrahedra are then too stiff.

A hyperelastic body is solved by Newton's iteration too. The whole load is tried first. Where the iteration does not converge, or an element would turn inside out, the loads and the prescribed displacements are raised in parts, each from the last equilibrium; the run record says in how many. Where no part is small enough, the run ends with `backend.solver_failed` and says how much of the load the body carried.

`solver.time.output` chooses the times to write, with `every` or `times`. `solver.time.adaptive` chooses each step from its error, for heat conduction with implicit Euler or Crank–Nicolson ([ADR 0120](../../adr/0120-output-times-and-adaptive-steps.md)):

```yaml
solver:
  time:
    end: 1 h
    step: 1 s                 # the first step
    adaptive: { tolerance: 0.1 K, max_step: 5 min }
    output: { every: 10 min }
```

`solver.time.checkpoints`, with `every` or `times`, keeps what `omsys run --continue` [goes on from](../cli.md#continuing-a-run), for heat conduction and linear elasticity with fixed steps ([ADR 0134](../../adr/0134-continuing-a-run.md)). It is a NumPy archive in `native/checkpoint/` with the fields of the last two steps at the mesh nodes, in the order of the mesh file, so a run can go on with another number of ranks.

A conductivity or specific heat that depends on the temperature is solved by Newton's iteration, in each time step of a transient run ([ADR 0110](../../adr/0110-varying-material-properties.md)). `solver.nonlinear` sets `relative_tolerance`, `absolute_tolerance` and `max_iterations`, with defaults 1e-10, 0 and 50. Its linear systems are not symmetric, so `method: iterative` uses GMRES in place of conjugate gradients.

## Backend options

`solver.backend_options.fenicsx.petsc_options` sets PETSc options directly, after the ones above, for example `{ksp_type: gmres}`. A case that uses it gets the `model.not_portable` warning, and any other key is an error (`fenicsx.unknown_option`).

Only solver and preconditioner options pass, each with a single word or number as its value: names starting `ksp_` (type, tolerances, iteration limit, restart, norm), `pc_` (type, factorisation, Hypre and GAMG settings, Jacobi, SOR, ASM overlap), `sub_` (block solver) and `mat_mumps_icntl_`/`mat_mumps_cntl_`. Options that write files (`ksp_view`, `log_view`, monitors with a file), read files (`options_file`) or load code (`pc_type: python`) are refused with `fenicsx.option_not_allowed`.

## Errors

- `backend.not_well_posed`: a steady heat case with only heat flux conditions; an elasticity case whose displacement conditions leave the body free to slide or to rotate. A slide is found before the run for a `rectangle` or `box`, and everything else once the case is meshed, before it is solved.
- `backend.step_too_short`: a run with `solver.time.adaptive` needs a step shorter than `min_step`.
- `backend.checkpoint_mismatch`: the checkpoint to go on from was kept on another mesh or for another problem.
- `backend.start_conflict`: a run in time whose initial displacement does not meet a displacement condition.
- `backend.symmetry_not_flat`, `backend.conflicting_supports`: a `symmetry` condition on a boundary that does not lie in one plane, or next to a displacement that moves the body through it.
- `backend.setting_not_used` (warning): `solver.nonlinear` on a linear problem.
- `backend.solver_failed`: the linear solver or Newton's iteration did not converge.
- `material.out_of_range`: a property that varies leaves its allowed range at a mesh node.
- `backend.outside_table`: the solution has a temperature that a property's table does not cover.
- `backend.timed_out`: the run passed its wall time and was stopped.
- `fenicsx.unknown_option`, `fenicsx.option_not_allowed`: a backend option this backend does not pass through.
- `units.below_absolute_zero`: an expression gives a temperature below 0 K at a mesh node where it applies: anywhere for the initial temperature, on its boundary for a boundary value or ambient.

See [error codes](../errors.md).
