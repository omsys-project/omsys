# 0093. Flow that carries heat

- Status: Accepted
- Date: 2027-01-01
- Refines: [0047](0047-physics-section-and-heat-transfer.md), [0074](0074-no-condition-is-dropped.md), [0083](0083-incompressible-flow.md), [0084](0084-openfoam-backend.md)
- Amended by: [0096](0096-openfoam-cells-around-the-nodes.md) (the cells, and what is said here of regular meshes)

## Context

Milestone M5 ends with preCICE's flow over a heated plate: a fluid on OpenFOAM coupled with a solid on FEniCSx ([0019](0019-first-release-backends-and-benchmarks.md)). The fluid part needs a flow that changes in time, an inlet, an outlet, boundaries without friction, and a temperature the flow carries. The catalog's only flow is steady, has no temperature and takes a velocity on its whole boundary ([0083](0083-incompressible-flow.md)).

Tried on that case before this was written:

- **Buoyancy.** The tutorial has gravity. Solved with OpenFOAM and FEniCSx under omsys's preCICE configuration, with gravity and without, the interface temperatures at the end differ by at most about 0.0013 of the temperature difference between plate and inlet. The tutorial's own reference solutions differ from each other by more.
- **The solver.** In the v2512 image, only the `buoyantBoussinesq` solvers solve the temperature of an incompressible flow together with the flow. `pimpleFoam` has none.

## Decision

### The entry

`thermal_flow`: laminar flow of an incompressible Newtonian fluid that carries heat, transient only.

```text
ρ (∂u/∂t + (u·∇)u) = −∇p + μ ∇²u,  ∇·u = 0,  ρ c_p (∂T/∂t + u·∇T) = ∇·(k ∇T)
```

- **No buoyancy.** The temperature does not act on the flow, and the entry says so among its assumptions. Buoyancy needs a gravity vector, a reference temperature, an expansion coefficient and a benchmark that depends on them. The first case does not.
- **Material:** `density`, `dynamic_viscosity`, `conductivity` and `specific_heat`.
- **Conditions on the flow:** `velocity`, as in `incompressible_flow`; `slip`, where nothing flows through and there is no friction; and `pressure`, an open boundary at a given pressure where the velocity does not change along the normal. Every boundary needs one of them, and has only one. The check before meshing and the one on the mesh ask this of both flow entries.
- **Conditions on the heat:** `temperature` and `heat_flux`, with the sign they have in `heat_transfer`: a positive flux heats the fluid. A boundary has at most one. Without either, no heat is conducted through it, as in `heat_transfer`; through an open boundary the flow still carries heat.
- **Start:** `initial_velocity` and `initial_temperature` are both needed.
- **Pressure level:** as [0083](0083-incompressible-flow.md) where no boundary has a `pressure` condition.
- **Coupling fields:** `temperature` and `heat_flux`.
- `incompressible_flow` is left as it is. A flow without a temperature, in time or with an outlet, can come when a case needs it.

### On OpenFOAM

- **`buoyantBoussinesqPimpleFoam` with gravity 0,** in the container and on the meshes of [0084](0084-openfoam-backend.md), with the same schemes in space. Implicit Euler and BDF2 in time; Crank-Nicolson is refused with `openfoam.setting_not_available`.
- **Conditions are constant in time.** One that depends on `t` is refused with `openfoam.time_dependent_condition`. They may vary in space.
- **What OpenFOAM is given is shifted.** Its clock starts at 0, its pressure is counted from the mean prescribed and its temperature from the mean at the start. The results are shifted back. OpenFOAM measures a residual against how much the field varies, so a constant field other than 0 leaves round-off divided by round-off. A velocity that is the same everywhere is refused with `openfoam.uniform_flow`, as in [0084](0084-openfoam-backend.md).

### Convergence in a time step

- Each time step repeats the momentum, temperature and pressure equations until the residual of each, at the start of an iteration, is at most `solver.nonlinear.relative_tolerance` (default 1e-6), within `max_iterations` (default 1000). A step that does not get there fails the run with `backend.solver_failed`, which names the step. OpenFOAM itself goes on after such a step.
- **One pressure solve in each iteration.** With several, `residualControl` compares the residual of the last, which was about eight times smaller in one run than that of the first, the one that says how far the iteration is.
- OpenFOAM is given half the tolerance, and makes one more iteration after the one that met it. Near a steady state the residuals of that one are round-off: in one run they went from 3.9e-7 to 1.3e-6, in a step OpenFOAM had reported as converged. So a step is judged by the better of its last two iterations, and the record has that one.
- **Relaxation is worked out from the case.** The usual settings of PIMPLE diverged on a mesh of 0.05 m with a step of 0.1 s. The pressure correction leaves out what neighbouring cells hold through viscosity, and so goes too far when viscosity acts across many cells in one step. With `r` the part of the time derivative in a cell's momentum coefficient, the adapter relaxes the velocity so that this part becomes `√r`, and takes the share `√r` of the pressure correction. Both of the slowest errors then fall at the same rate. On one benchmark this took 523 iterations in a step where SIMPLE's usual relaxation had not converged in 1000. The converged result does not depend on it.
- The record has one entry for each field and time step, with `measure: nonlinear`.

### Results

Velocity and temperature are written at the start, as the case gives them, and at every step; the pressure at every step, since the case gives none at the start. Cell values go to the nodes as in [0084](0084-openfoam-backend.md). On a boundary that prescribes the velocity, the pressure or the temperature, the nodes have the prescribed value.

### Benchmarks

Five, in `benchmarks/thermal_flow/`, each with an exact solution:

| Benchmark | What it checks |
|---|---|
| Kovasznay flow with its vorticity as temperature | the order in space of velocity and temperature |
| developed flow in a heated channel | every condition: inlet, wall, slip, outlet, temperature, heat flux |
| decaying channel flow, implicit Euler | the order in time of velocity and temperature |
| decaying channel flow, BDF2 | that the error is one a first-order scheme cannot reach |
| decaying Taylor-Green vortex | convection of momentum in time, and a closed domain with slip |

Decided on what was measured while they were written:

- **The rate in space is taken between meshes a factor 8 apart,** at 0.1 and 0.0125 m. Gmsh's mesh differs at every size and between platforms, and the error with it. Over 33 sizes from 0.12 to 0.011 m, the temperature's error times the number of cells was 63 to 77, with no trend. Between sizes a factor 2 apart this put the temperature's rate anywhere from 1.84 to 2.25. A factor 4, tried first, gave 1.93 on macOS and 1.885 on Linux, outside the 0.1 of [0032](0032-benchmark-tolerances.md). Any of nine meshes between 0.12 and 0.08 m with any of six between 0.0135 and 0.011 m gives 1.94 to 2.06 for the temperature and 1.95 to 2.00 for the velocity. [0084](0084-openfoam-backend.md) gave up 0.1 as its coarsest mesh, for rates between sizes a factor 2 apart.
- **The second order holds on irregular triangles, and not on every mesh.** On a square cut into right triangles that all lean the same way, a temperature linear in `x` and `y`, without flow, converged at a rate of 0.85 to 0.93 under a tolerance of 1e-10, where the scheme should have been exact. At a boundary OpenFOAM measures the distance from the cell's centre along the normal only, and takes the prescribed value as if it held at the foot of that normal. Where the boundary's cells all lean one way, the errors add up to one of first order; on Gmsh's own meshes, and where the diagonals alternate, they largely cancel. On those regular meshes the temperature of this benchmark converged at 1.2 and 0.6, and its velocity at no more than 1.7 on either kind. This is a property of the engine and applies to `incompressible_flow` too. It can only be met with a mesh file or a transfinite `.geo`, since omsys's own meshes are irregular. The error still falls with the mesh size.
- **The order of BDF2 is not measured.** On triangles the error of the mesh was of the size of the scheme's at any step short enough for the scheme to be at its order. The benchmark bounds the error instead, below a third of what implicit Euler leaves. Run with implicit Euler, it fails.
- **`slip` is first-order** where the speed varies along the boundary. In the vortex the velocity's amplitude at 1 s was 5.9, 2.9, 1.4 and 0.7 % too small at sizes 0.08, 0.04, 0.02 and 0.01 m. The likely cause is the term of the viscous stress with the transposed gradient, which should be 0 there and which OpenFOAM takes from the neighbouring cell; this was not tested separately. So the vortex has bounds and no rate.
- The bounds of 1 %, 2 %, 5 % and 10 % are omsys's own, set after the errors had been seen and above them. In the channel, a conductivity or a viscosity 10 % off, a wall in place of the slip boundary, and 7 W/m² in place of 8 each failed the benchmark.
- **No rule on the pressure's rate.** It was 1.09 to 1.50 over those sequences. The pressure is bounded in the channel and in the vortex.

## Alternatives rejected

- **Buoyancy in the entry now,** for the tutorial's sake: no result in M5 would show whether it is right.
- **A temperature in `incompressible_flow`.** An optional second equation would make the needed properties and conditions depend on each other.
- **`pimpleFoam` with OpenFOAM's `scalarTransport` function.** It solves the temperature once after each step, outside the iteration and its convergence check.
- **Exchanging omsys's own derivative for OpenFOAM's term at `slip`.** It needs a compiled solver, and [0084](0084-openfoam-backend.md) runs the official image unchanged.

## Consequences

- `omsys/v0.1` is still open ([0046](0046-schema-v0-1-part-1.md)), so no version bump is needed.
- A long time step on a fine mesh in a viscous fluid takes hundreds of iterations in each step.
- The coupled run with OpenFOAM is a step of its own ([0094](0094-openfoam-in-a-coupled-run.md)).
