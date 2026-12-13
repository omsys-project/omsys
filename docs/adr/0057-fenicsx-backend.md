# 0057. The FEniCSx backend

- Status: Accepted
- Date: 2026-12-13
- Refines: [0029](0029-fenicsx-version-pin.md), [0016](0016-backend-adapter-contract.md)
- Amends: [0051](0051-backend-contract-v1.md) (diagnostics carry coded issues), [0052](0052-isolated-runner.md) (the runner stops a step's process group), [0055](0055-solver-section.md) (the step divides the run)

## Context

The first milestone needs one backend that solves heat conduction, steady and transient, for the acceptance case (issue #18). [0029](0029-fenicsx-version-pin.md) pins one dolfinx version per release. [0051](0051-backend-contract-v1.md) defines the contract, and [0052](0052-isolated-runner.md) runs each step in the backend's own environment.

## Decision

- **Environment:** a `fenicsx` pixi environment with `fenics-dolfinx` 0.10, MPICH and h5py. dolfinx reads Gmsh's `.msh` files through the Gmsh Python module, so `python-gmsh` is in this environment and loads into the solver process. That process is separate from omsys, as [0033](0033-gmsh-out-of-process.md) requires; no GPL code loads into the omsys process.
- **The adapter is data-only on the omsys side.** `omsys.adapters.fenicsx` imports dolfinx only inside `capabilities`. import-linter forbids every other layer to import dolfinx, UFL, Basix, mpi4py or PETSc. The backend is registered under the `omsys.backends` entry point as `fenicsx`.
- **`translate`** writes `problem.json` and a copy of the mesh. `problem.json` holds the following, and no source code:
  - values in SI;
  - expression trees with their conversions;
  - physical-group tags;
  - the time settings;
  - the linear solver after defaults;
  - the PETSc options passed through.

  It can be inspected and rerun.
- **`run`** starts `python -m omsys.adapters.fenicsx.solver DIR`, under `mpiexec -n ranks` when more than one rank is asked for. The solver runs in its own session, and at the wall time the backend stops the session and reports exit status 124. The runner waits 10 s longer than the wall time and then stops the worker's process group, so a backend that ignores the limit cannot outlive it. An exception on any rank aborts every rank.
- **Discretisation:**
  - Lagrange elements of the mesh's geometric order.
  - Expressions are translated node by node into UFL, with x, y, z from the spatial coordinate and t a constant updated each step.
  - The source and fluxes are integrated as UFL; temperatures are interpolated.
  - Heat flux is into the domain.
  - Time stepping uses a fixed step: implicit Euler, Crank–Nicolson (both time levels in every term), or BDF2 with one implicit Euler step to start.
- **Linear solver:**
  - The default is direct: LU through MUMPS.
  - `iterative` is conjugate gradients, since the system is symmetric positive definite, with BoomerAMG by default.
  - `ilu` is PETSc's ILU on one rank, and block Jacobi with ILU in each block on more.
  - `petsc_options` in `solver.backend_options.fenicsx` are applied after these. No other backend option exists (`fenicsx.unknown_option`).
  - Whether the case or omsys chose the method is recorded in `problem.json`.
- **Checks before the run:**
  - A steady case with no temperature or convection condition has no unique solution: `fenicsx.temperature_not_determined`.
  - Nonlinear solver settings do not apply to linear heat conduction: `fenicsx.setting_not_used`, a warning.
  - A time step that does not divide `end - start` into whole steps is rejected by the core: `model.invalid_time_step`, amending [0055](0055-solver-section.md). No step is shortened silently.
- **Checks during the run:** temperatures interpolated from expressions are checked at every node, reduced across ranks. One below absolute zero stops the run with `units.below_absolute_zero` and the expression's pointer, as [0056](0056-expression-parser-and-tree.md) requires. A linear solve that does not converge stops it with `fenicsx.linear_solver_failed`. These arrive in `Diagnostics.issues`, a new field of the contract. `run_backend` reports them in place of the generic `backend.run_failed`.
- **Results:** one VTKHDF file, `temperature.vtkhdf`, with the temperature at the mesh nodes for each output time (the initial state and every step). It is written in parallel by dolfinx and read by ParaView. `results.json` lists it for `collect`, and `diagnostics.json` holds the convergence record, timings and messages.

## Verification

The tests run every case through the Gmsh mesher and this backend in their own environments, then read the result file back:

- **Exact solutions for linear elements:** a linear temperature with a heat flux condition, and with a convection condition, checked at every node to 1e-8. The flux case also runs on 2 ranks.
- **A manufactured solution** with a source and Dirichlet values, at two mesh sizes: second-order nodal convergence.
- **A temporal-order check** with a spatially uniform solution, so only time integration errs: order 1 for implicit Euler and 2 for Crank–Nicolson and BDF2, within ±0.1 ([0032](0032-benchmark-tolerances.md)).
- **The failure paths:** below absolute zero, and the wall-time stop, after which no solver process may remain.

## Alternatives rejected

- **Generating a Python script per case.** It is code built from case data, which [0028](0028-resource-limits-and-no-command-execution.md) forbids; `problem.json` is data, read by fixed code.
- **XDMF output.** It is two files, and it needs ADIOS2 or a separate HDF5 writer in parallel. VTKHDF is one file that ParaView reads.
- **Shortening the last step** when the step does not divide the run. BDF2 would need a variable-step formula, and the change would be silent.

## Consequences

- The `fenicsx` environment is large, about 2.6 GB. CI installs it alongside `default` and `gmsh`.
- Results are at mesh nodes only. Cell data and derived fields such as heat flux come with the run report and results work (issues #19, #20).
