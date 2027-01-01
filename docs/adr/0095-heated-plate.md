# 0095. The heated plate, acceptance case of the coupled milestone

- Status: Accepted
- Date: 2027-01-01
- Refines: [0019](0019-first-release-backends-and-benchmarks.md), [0032](0032-benchmark-tolerances.md), [0072](0072-published-benchmark-values.md), [0085](0085-published-profiles.md)

## Context

Milestone M5 closes when preCICE's flow over a heated plate, with OpenFOAM for the fluid and FEniCSx for the solid, passes in the nightly tier, started and followed as an asynchronous job over MCP. The tutorial has no exact solution and its page gives no table or band. Its repository holds reference results, one archive for each pair of solvers, which preCICE's own tests compare with.

## Decision

- **The reference is preCICE's own result of OpenFOAM with FEniCSx:** the temperature on the interface at 1 s, at eight points from 0.2 to 0.9 m along the plate, as a published profile ([0085](0085-published-profiles.md)). The benchmark names the commit, the archive, its hash and the file. Each block is compared with it.
- **Only these eight values are taken.** The tutorials are under the LGPL v3. The case, the geometry and the mesh are written for omsys from the tutorial's description, and no file of it is copied.
- **The tolerance is 0.05 K,** 0.5 % of the 10 K between the plate's underside and the inlet. preCICE states no band, so it is omsys's own. The reference results of OpenFOAM with five solid solvers (FEniCS, FEniCSx, DUNE-FEM, MFEM and OpenFOAM) differ from each other by 0.037 to 0.052 K at these points, so a solver within it is as close to the reference as they are to each other.
- **The ends of the plate are left out.** At 0.05 m the five differ by 0.14 K, at 0.1 m by 0.09 K and at 0.95 m by 0.10 K.
- **Gravity is left out.** The tutorial has buoyancy, which `thermal_flow` does not ([0093](0093-thermal-flow.md)). Solved with OpenFOAM and FEniCSx with gravity and without, the interface temperatures differed by at most 0.013 K.
- **The case runs on every pull request too,** like every benchmark, and as a job over MCP and from the command line in `tests/acceptance/test_heated_plate.py`.

Largest differences from the reference, in K, measured with `omsys verify`:

| Run | fluid | plate | |
|---|---|---|---|
| **the benchmark,** elements of 0.012 m along the plate | **0.022** | **0.027** | passes |
| elements twice as large | 0.022 | 0.041 | passes |
| elements half as large | 0.022 | 0.024 | passes |
| elements half as large, steps of 0.02 s | 0.017 | 0.019 | passes |
| conductivity of the plate 10 % too high | 0.268 | 0.271 | fails |
| conductivity of the fluid 10 % too high | 0.118 | 0.115 | fails |
| specific heat of the fluid 10 % too high | 0.103 | 0.100 | fails |
| velocity at the inlet 10 % too high | 0.035 | 0.040 | passes |
| specific heat of the plate 10 % too high, elements half as large | 0.023 | 0.024 | passes |

The difference does not fall with the mesh: what is left is mostly the reference's own error and the gravity left out. So the benchmark checks the coupling and the conduction on both sides, and hardly the flow: in 1 s the fluid moves by 0.1 m. The flow and the order of accuracy are checked by the benchmarks of [0093](0093-thermal-flow.md) and [0094](0094-openfoam-in-a-coupled-run.md), which have exact solutions.

## Alternatives rejected

- **The mean of the published results.** Nobody published it, and its source could not be looked up.
- **Vynnycky et al. (1998),** who inspired the tutorial. Their plate is solved in the steady state.
- **A bound tight enough to see the velocity.** It would be tighter than the references agree among themselves.
- **Running longer, until the flow matters.** There is then no published result to compare with.

## Consequences

- When preCICE updates its reference results, this benchmark keeps those of the named commit.
- A coupled benchmark that tests the flow more would need another reference.
