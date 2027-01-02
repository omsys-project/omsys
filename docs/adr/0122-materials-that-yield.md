# 0122. Materials that yield

- Status: Accepted
- Date: 2027-01-02
- Amends: [0066](0066-linear-elasticity.md) (elastic only), [0119](0119-elastic-bodies-in-time.md) (every solid in time has inertia)

## Context

A linear elastic run warns when its stress passes the yield strength, but cannot say what happens then ([#142](https://github.com/omsys-project/omsys/issues/142)). This is the second part of that issue; [0121](0121-large-deformations.md) is the first.

## Decision

- **A catalog entry `plasticity`, with `model: von_mises`:** small strains, the von Mises criterion, and linear isotropic hardening.
- **`hardening_modulus` is required.** A body that does not harden is written as `0 Pa`, since a default would hide that choice.
- **The loads follow each other in `t`, with `solver.time`.** What a body does depends on the order of its loads, and unloading leaves stresses behind. A steady run is `model.unsupported_analysis`. There is no inertia and no rate, so `t` only orders the loads.
- **The body starts without load, stress or plastic strain.** A load given at the start comes on in the first step.
- **Implicit Euler only.** Each step ends on the yield surface. Any other scheme is `model.scheme_not_available`.
- **Steps are not divided on their own.** A step without an equilibrium is an error that gives its time.
- **A new result, `equivalent_plastic_strain`.** An assumption check warns when it passes 0.01, where small strains no longer hold.
- **The body must be held** as one at rest is, as it has no inertia.
- **Plane strain only in 2D.** Plane stress needs another return to the yield surface.

## Alternatives rejected

- **An option of `linear_elasticity`.** The unknown is the same, but the assumptions, the properties needed and the meaning of `t` are not.
- **Raising the load from zero in a steady run.** It would leave out unloading, and hide the number of steps the result depends on.
- **Kinematic hardening.** Loads that reverse past yield need it. It is a second model with its own parameter.

## Verification

Two benchmarks: a bar pulled past its yield stress and let go, exact to rounding; and Hill's thick sphere under pressure with a plastic zone through half its wall, converging at third order with quadratic elements.

## Consequences

- MFEM and OpenFOAM refuse it with `backend.unsupported_physics`.
- Without thermal expansion, without steps that adapt and not in a coupled case.
- The stress and the plastic strain are projected to the nodes, so a nodal von Mises stress can pass the yield stress a little near the edge of a plastic zone.
