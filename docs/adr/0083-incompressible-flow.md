# 0083. The `incompressible_flow` catalog entry

- Status: Accepted
- Date: 2026-12-29
- Refined by: [0084](0084-openfoam-backend.md) (the backend, and the checks left to it), [0093](0093-thermal-flow.md) (a flow in time, with an outlet and heat)
- Refines: [0047](0047-physics-section-and-heat-transfer.md), [0074](0074-no-condition-is-dropped.md)

## Context

Milestone M4 runs a second method, finite volumes on OpenFOAM, and checks it against the lid-driven cavity of Ghia et al. ([0019](0019-first-release-backends-and-benchmarks.md)). The catalog has only solids. The cavity needs steady laminar flow in a closed box: three walls at rest and a lid moving in its own plane. This is milestone task M4-1.

## Decision

### The entry

Steady, laminar flow of an incompressible Newtonian fluid, for the velocity `u` and the pressure `p`:

```text
ρ (u·∇)u = −∇p + μ ∇²u,  ∇·u = 0
```

```yaml
physics:
  cavity:
    type: incompressible_flow
    region: domain
    material: fluid                     # density, dynamic_viscosity
    boundary_conditions:
      - { boundary: xmin, type: velocity, value: { x: 0 m/s } }   # a wall at rest
      - { boundary: xmax, type: velocity, value: { x: 0 m/s } }
      - { boundary: ymin, type: velocity, value: { x: 0 m/s } }
      - { boundary: ymax, type: velocity, value: { x: 1 m/s } }   # the lid
```

- **Material properties:** `density` `ρ` and `dynamic_viscosity` `μ`, both above 0. The kinematic viscosity is `μ/ρ`, and is not asked for.
- **Boundary condition:** `velocity`, the whole vector. Components left out are 0, as in every `vector_field` ([0066](0066-linear-elasticity.md)), so a wall at rest is `{ x: 0 m/s }`.
- **Every boundary needs a condition.** `boundary_conditions` is required, and there is no default. A face forgotten would otherwise become a wall, or an outlet, without a word.
- **Pressure level.** With the velocity given on the whole boundary, the equations fix the pressure only up to a constant. The entry fixes it: the mean of `p` over the domain is 0.
- **Result fields:** `velocity` (vector, m/s) and `pressure` (scalar, Pa). An engine that solves for `p/ρ` multiplies by `ρ`.
- **Coupling fields:** `velocity` and `pressure`.
- **Mathematical character:** steady only. Nonlinear, not symmetric, indefinite (a saddle point), elliptic.

### Checks before meshing

- Two `velocity` conditions on one boundary are refused with `model.conflicting_conditions`, before and after meshing, whatever components they give, since each fixes all of them.
- A face of a `rectangle` or `box` with no condition is refused with the new code `model.boundary_without_condition`. This is checked only when every condition names a built-in face: a region of another name may cover the face, and only the mesh tells.

### Left to the OpenFOAM backend (M4-2)

No backend solves flow yet, so a flow case passes `omsys check` and every backend refuses it with `backend.unsupported_physics`. These parts are decided with the backend, where they can be tested:

- **Checks on the mesh:** a boundary facet no condition covers, for geometry from files and selected regions, and a net flow through the boundary, which no incompressible flow can have.
- **Convergence:** [0077](0077-checks-after-the-solve.md) wants a true relative residual of at most 1e-6 from every linear solve. A segregated solver such as SIMPLE solves each linear system only roughly, many times over, so it needs a criterion on the nonlinear residual.
- **Balance:** the entry states none, so the balance is `not_checked` until one is chosen.
- **Linear solver settings:** the character gives a direct solve by default ([0080](0080-solver-choices-and-retries.md)). A backend that cannot use `solver.linear` must refuse it, not ignore it.

## Alternatives rejected

- **An outlet (pressure) condition now.** The cavity does not need it, and a capability lands with its benchmark ([0010](0010-verification-suite-gates-adapters.md)). It comes with the first case that has an outlet.
- **Transient flow now,** for the same reason.
- **Walls as the default,** as most flow codes have it. It hides a forgotten inlet or lid.
- **Kinematic viscosity,** as OpenFOAM takes it. The pressure would then be `p/ρ`, not a pressure in Pa.
- **A pressure fixed at one point.** The value there depends on the mesh, and a case would have to name a point.

## Consequences

- `omsys/v0.1` is still open ([0046](0046-schema-v0-1-part-1.md)), so no version bump is needed.
- Without an outlet, only closed flows and flows whose velocity is known on the whole boundary can be posed.
- The benchmark comes with the backend (M4-2, M4-3).
