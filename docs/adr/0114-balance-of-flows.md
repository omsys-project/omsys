# 0114. The balance of a flow

- Status: Accepted
- Date: 2027-01-02
- Amends: [0077](0077-checks-after-the-solve.md) (one more kind of balance), [0083](0083-incompressible-flow.md) and [0084](0084-openfoam-backend.md) (a flow had no balance)

## Context

After a flow run the convergence was checked and the balance was `not_checked` ([#139](https://github.com/omsys-project/omsys/issues/139)). Convergence says that the engine solved its own equations, not that they are those of the case, nor that the results were carried to the nodes correctly.

The balances of [0077](0077-checks-after-the-solve.md) add up what flows through the boundary, and take what a fixed value supplies from the engine. Neither fits a flow:

- The mass through the boundary of a closed cavity is 0 whatever the flow does.
- The force on a wall follows from the slope of the velocity there. In the lid-driven cavity it grows without bound towards the corners of the lid. Added up from the results, the forces were off by 25, 12 and 10 % of their sizes at mesh sizes of 0.2, 0.1 and 0.05: they do not converge.
- OpenFOAM's gradient of the pressure is a fit, so its own forces do not add up to zero either.

## Decision

After every flow run omsys checks up to three balances, **computed from the results and the case alone.** The engine supplies nothing, so a wrong result cannot pass because the engine agrees with itself.

- **Mass:** what flows in through each boundary adds up to 0. On `velocity` boundaries it is what the case prescribes, elsewhere what the results say. Where fluid only flows past, along `slip` boundaries, the sum is held against the mass that flows along them: what crosses them is error alone, and no measure of itself.
- **Momentum, and energy in a `thermal_flow`:** the equation holds over the domain, multiplied by a weight that is 0 on the boundary and integrated. Integrated by parts, it needs no stress on the boundary:

$$\int_\Omega \left( p\, \nabla w - \mu \nabla \mathbf u \cdot \nabla w + \rho\, \mathbf u\, (\mathbf u \cdot \nabla w) - \rho \beta (T - T_{ref})\, \mathbf g\, w - \rho \frac{\partial \mathbf u}{\partial t} w \right) = 0.$$

- **The weights** are the distance from the boundary along the edges of the mesh, over its largest value, and that times each coordinate from the middle. The first alone would miss an error that is as much too large on one side as too small on the other. The worst of them is the one reported.
- **The imbalance is measured against the integral of the sizes of the terms,** which do not cancel in it. The level of the pressure and of the temperature is taken out first: it moves nothing, and would make the rest look small.
- **Up to 0.05 passes.** This is omsys's own bound. The results are those of a mesh, so the balance closes to within the error of the mesh and not to round-off.
- **A mesh too coarse to tell is `not_checked`, not a failure.** The error of the gradient in the cells is estimated from its difference from the mean around each node (O. C. Zienkiewicz and J. Z. Zhu, "A simple error estimator and adaptive procedure for practical engineering analysis", 1987). An imbalance above the bound by no more than that is reported with the advice to refine.
- The catalog lists the balances of an entry under `balances`, where it has more than one.

## Measured

The relative imbalance of the results of OpenFOAM:

| Case | Balance | size 0.2 | 0.1 | 0.05 |
|---|---|---|---|---|
| lid-driven cavity, Re = 100 | momentum | 0.094, too coarse to tell | 0.020 | 0.006 |
| Kovasznay flow | momentum | 0.024 | 0.010 | 0.003 |
| channel with porous walls | mass | 0.023 | 0.006 | 0.001 |
| channel with porous walls | momentum | 0.012 | 0.006 | 0.002 |
| half channel that friction stops | momentum | 0.003 | 0.001 | 0.000 |
| de Vahl Davis' cavity, Ra = 10⁴ | momentum | 0.048 | 0.008 | 0.001 |
| de Vahl Davis' cavity, Ra = 10⁴ | energy | 0.043 | 0.009 | 0.003 |

Judged against a case that differs from the one solved, the same results fail: in the cavity with 1.5, 2 or 0.5 times the viscosity or half the density, and in de Vahl Davis' cavity with twice the viscosity, expansion or conductivity, or 1.5 times the specific heat or gravity.

## Alternatives rejected

- **The forces and flows the engine reports.** They show that the engine is consistent with itself, and every backend would have to compute them.
- **The divergence in each cell.** The slopes of nodal values are off by O(h), so a right result has one too.
- **A tolerance of 1e-4, as for the other balances.** No result on a mesh a user can afford would pass.

## Consequences

- `omsys query RUN checks` gives `passed: true` for a flow run where every check passed.
- An error that changes little of the balance passes: gravity the other way in a flow driven mostly by its inlet, for one.
- Only the last time step is checked.
