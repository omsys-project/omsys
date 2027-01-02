# 0118. Planes of symmetry in any direction

- Status: Accepted
- Date: 2027-01-02
- Amends: [0066](0066-linear-elasticity.md) (a fourth boundary condition), [0082](0082-supports-checked-on-the-mesh.md) (the supports checked)

## Context

Symmetry in `linear_elasticity` was set by holding displacement components, which works only for planes along the axes ([#141](https://github.com/omsys-project/omsys/issues/141)). [0066](0066-linear-elasticity.md) left a condition of its own for later.

## Decision

- **A condition `{boundary: ..., type: symmetry}`** holds the displacement normal to the boundary, $\mathbf u \cdot \mathbf n = 0$, and leaves it free along the boundary, without shear. It takes no value.
- **The boundary lies in one plane,** or on one straight line in 2D. The core checks that on the mesh, to a millionth of the body's size. A curved boundary is refused with `backend.symmetry_not_flat`: no body is mirrored by a curved surface. Two planes need two conditions.
- **Supports are checked with the plane's normal** ([0082](0082-supports-checked-on-the-mesh.md)). A slide the supports leave free may now have a direction off the axes, such as `(1, 0.577)`.
- **FEniCSx imposes it exactly.** At each node the conditions are equations on the displacement. The solver projects the directions they hold out of the assembled system, which stays symmetric and positive definite, and solves for the rest. There is no parameter, and the reaction of each condition is the residual along its own direction. Cases without `symmetry` are solved as before.
- **Where boundaries meet,** the first condition that holds a direction counts. A displacement that moves the body through a plane of symmetry it touches is `backend.conflicting_supports`. Both conditions on one boundary are `model.conflicting_conditions`.
- **MFEM refuses it** with `backend.unsupported_boundary_condition`. On a plane along the axes, hold the component instead.

## Alternatives rejected

- **A penalty.** It lets the body through the plane a little, by a number the user would have to judge.
- **Nitsche's method.** It converges as well, but holds the plane only up to the error of the mesh, and needs a parameter.
- **A reaction by integrating the stress on the plane.** It is less accurate than the residual ([0077](0077-checks-after-the-solve.md)).

## Verification

| Benchmark | What it shows |
|---|---|
| tilted block | three planes at an angle to every axis in 3D, exact to rounding, with the edges and the corner where they meet |
| cylinder sector | a plane at 30° next to curved boundaries, second order |

## Consequences

- A sector of a part with cyclic symmetry can be solved where each plane is also one of reflection. Rotational symmetry without reflection is not covered.
