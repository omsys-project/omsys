# 0121. Large deformations of rubber-like bodies

- Status: Accepted
- Date: 2027-01-02
- Amends: [0066](0066-linear-elasticity.md) (small deformations only), [0110](0110-varying-material-properties.md) (Newton's iteration)

## Context

`linear_elasticity` holds for small strains and small rotations. Rubber parts, seals and thin strips go far beyond both ([#142](https://github.com/omsys-project/omsys/issues/142)). This is the first part of that issue; bodies that yield are the second.

## Decision

- **A catalog entry of its own, `hyperelasticity`.** Its equation, its assumptions and its meaning of traction and stress differ from those of `linear_elasticity`, so it is not an option of that one.
- **`model` is required.** The only one is `neo_hookean`, the compressible neo-Hookean model with the energy μ/2 (F:F − 3 − 2 ln J) + λ/2 (ln J)². Several models carry that name, so the catalog states the energy. Young's modulus and Poisson's ratio give μ and λ, and at small strains the model is Hooke's law.
- **The equilibrium is stated on the undeformed body.** Results are given at its points. The stress is the Cauchy stress, per deformed area.
- **A traction is per undeformed area and keeps its direction. A pressure follows the deformed boundary,** in direction and in area.
- **The load is raised only where it must be.** Newton's iteration starts with the whole load. Where it fails, the load is raised in parts, each from the last equilibrium, and the run record says in how many.
- **An element may not turn inside out.** det F is checked at the points of integration after each change. A change that makes it negative is shortened, or the part of the load is.
- **A load the body cannot carry is an error** that says how much of it the body did carry.
- **Plane strain only in 2D.** Plane stress needs the strain across the thickness solved for at each point.

## Alternatives rejected

- **Always raising the load in a fixed number of steps.** Most cases need one, and some need more than any fixed number.
- **Arc-length continuation,** which follows a body past the load where it buckles. It is work of its own, and a prescribed displacement passes many such loads already.
- **A penalty for a nearly incompressible rubber.** With Poisson's ratio close to 0.5, these elements are too stiff. That needs a mixed formulation with the pressure as an unknown.

## Verification

Three benchmarks: a block squeezed evenly to 0.8 of its size by a pressure that follows its sides, exact to rounding; a pad in large shear with an exact solution, converging at second order; and a thin strip whose end moves by three quarters of its length, against the theory of large deflection. The balance of forces is checked on the deformed body after every run.

## Consequences

- MFEM and OpenFOAM refuse it with `backend.unsupported_physics`.
- Steady only, without thermal expansion and not in a coupled case.
- Of several equilibria, a run finds one and does not say that there are others.
