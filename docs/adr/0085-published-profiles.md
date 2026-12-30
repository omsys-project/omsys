# 0085. Published profiles, and the lid-driven cavity

- Status: Accepted
- Date: 2026-12-30
- Refines: [0072](0072-published-benchmark-values.md), [0032](0032-benchmark-tolerances.md)

## Context

Milestone task M4-3 compares a lid-driven cavity with the tables of Ghia, Ghia and Shin (1982): two velocity profiles, at points that are not nodes of the mesh. The `point_value` rule of [0072](0072-published-benchmark-values.md) reads values at nodes only and compares relative to the published value. In these tables a value is 0.00332 where others are 0.84, so a relative bound would hold one point 250 times tighter than another. 0072 left a published curve to a new rule.

## Decision

- **A `published` reference may hold `profiles`,** next to `values` or alone. A profile has a name, a field, a component, its points in metres, one value per point in the field's SI unit, and its location in the source. A value may be 0. The number of values must be the number of points.
- **The `profile` rule:** at every level, the field at every point of the profile must differ from the value there by at most `tolerance`, in the field's SI unit. It takes an optional `time`, as `point_value` does.
- **Interpolated, with the result's own shape functions:** by the code `omsys query RUN probe` uses ([0075](0075-querying-results.md)). A point outside the mesh is refused with `verify.unsupported_result`. Nothing is extrapolated.
- **What it reports:** at each level the value at every point, the largest difference and the point it is at. `omsys compare` compares the largest differences.
- **`point_value` is unchanged.** A target at a node is still read without interpolation.

## The first: the cavity at Re = 100

The case has a density of 2 kg/m³, so a solver that leaves the density out fails. Each profile has the 15 points inside the cavity; on the walls the case prescribes the velocity, so those points would test nothing.

**The values.** The paper was not available. The numbers are those of public transcriptions of Tables I and II, which agree with each other at Re = 100; they may share an origin. The value of u at y = 0.0703 departs from its neighbours by about 0.001 m/s against the computed profile, on every mesh. It is kept as transcribed.

**The tolerance is 0.01 m/s, 1 % of the lid's speed.** The paper states no band, so it is omsys's own bound. The paper's values have an error of about that size: Marchi, Suero and Araki (2009), on a 1024 × 1024 grid with an estimated error of at most 1.1e-5 m/s in these two values, give −0.25380 m/s for the smallest vertical velocity, where the paper's table has −0.24533, and −0.20915 m/s for the horizontal velocity at the centre, where the paper has −0.20581.

Largest differences from the paper, in m/s, measured with `omsys verify` on OpenFOAM:

| Run | u, vertical centreline | v, horizontal centreline | |
|---|---|---|---|
| size 0.1 | 0.0280 | 0.0434 | fails |
| size 0.05 | 0.0095 | 0.0047 | passes |
| **size 0.025, the benchmark** | **0.0069** | **0.0063** | passes |
| size 0.0125 | 0.0053 | 0.0085 | passes |
| size 0.00625 | 0.0047 | 0.0087 | passes |
| size 0.025, first-order upwind convection | 0.0264 | 0.0172 | fails |
| size 0.025, density left out | 0.0474 | 0.0356 | fails |
| size 0.025, viscosity 10 % too high | 0.0124 | 0.0027 | fails |

The difference settles near 0.005 and 0.009 as the mesh is refined, so a converged solution passes, with about 0.001 m/s to spare. Most of the bound is the paper's own error. That limits what it can catch: size 0.05 passes too, and the viscosity error fails on the horizontal velocity only.

The difference does not fall to 0 with the mesh, so the benchmark has no convergence rate. Order of accuracy is checked by [Kovasznay flow](0084-openfoam-backend.md), which has an exact solution.

## Consequences

- A benchmark that publishes a curve or a table along a line becomes a benchmark file.
- The bound cannot be made much tighter against this paper. A tighter check of the cavity needs a more accurate reference, such as Marchi et al.
- The interpolation adds its own error, second order in the mesh size on linear cells.
