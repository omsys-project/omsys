# 0092. FEniCSx in a coupled run

- Status: Accepted
- Date: 2027-01-01
- Refines: [0057](0057-fenicsx-backend.md), [0071](0071-benchmarks-for-every-end-to-end-check.md), [0077](0077-checks-after-the-solve.md), [0090](0090-precice-configuration.md), [0091](0091-coupled-runs.md)

## Context

[0091](0091-coupled-runs.md) runs the two solvers of a coupled case at once, with no solver yet that takes part. This gives heat conduction with FEniCSx its part, and the coupled run its first benchmarks. It completes milestone task M5-3.

## Decision

### The solver's part

- **The solver calls preCICE itself,** not through preCICE's FEniCSx adapter. The adapter gives points that coincide, which the default mapping cannot take ([0090](0090-precice-configuration.md)). The points are the degrees of freedom of the temperature on the interface, each given once.
- **It takes and gives both fields.** A temperature taken is a fixed temperature on the interface; a heat flux taken enters through it. Where a condition of the case fixes the temperature at a point of the interface too, the case's condition holds there.
- **The heat flux it gives is what its own equations hold.** At a fixed temperature, the residual of the system is the heat the condition supplies, tested with each basis function. The flux with the same integrals over the interface is found by solving with the interface's mass matrix. So the heat that leaves one block is the heat its balance shows, and it is more accurate than the gradient of the temperature. The gradient is used for the initial state, for an interface whose temperature is not fixed, and at points another condition fixes as well.
- **Implicit Euler and BDF2 only.** The heat flux of Crank-Nicolson is that of the middle of a time step, and the other solver needs the end. It is refused.
- **The record of the solves has the solve of each step that stands,** not every repeat. The repeats are counted under `coupling`.
- **The balance check counts the interface** as a term of its own, `interface`.
- **Without preCICE** in FEniCSx's environment, a coupled case is refused before meshing with `backend.precice_missing`.

### The mesh

Both blocks use one geometry, and each gets a mesh of its own domain. The other block's domain and the boundaries that do not touch this one are left out. A condition or an interface on such a boundary is refused (`mesh.boundary_of_other_domain`).

### Benchmarks

Five, each with an exact solution, in `benchmarks/coupled/`: a strong coupling on one and two MPI ranks, one in 3D with both time schemes, the order in space with a heat flux that varies along the interface, the order in time of a two-way coupling, and a one-way coupling with both mappings.

A rule on a coupled case names the physics block it measures, in the new key `block`. It is refused on any other case. The key is optional in the schema, so a benchmark file stays `omsys-benchmark/v1`. The results of `omsys verify` and `omsys compare` have `block` in each rule, null for any other case.

The order in space is measured between sizes 0.025 and 0.0125 m. With a first level of 0.05 m the rate between the first two scattered with the mesh Gmsh makes: 1.92 to 2.12 over ten sizes near it on macOS, and as low as 1.90 on Linux. Between the last two it stayed within 1.93 and 2.06. So the coarsest mesh was left out and the tolerance kept, as in [0084](0084-openfoam-backend.md).

## Alternatives rejected

- **The gradient of the temperature as the heat flux everywhere.** It is of one order less, and heat would be lost or made between the blocks.
- **Interpolating BDF2's or Crank-Nicolson's steps in time with preCICE's waveforms.** Both solvers take the same steps, so there is nothing to interpolate.
- **Removing the coincident points in preCICE's adapter.** It would mean maintaining a changed copy of it.

## Consequences

- A two-way coupling can be unstable, and then its error grows from step to step. In the two-way benchmark, exchanging which slab gives the temperature does that. omsys does not detect it; the reference page says so and points to `strong`.
- OpenFOAM and MFEM still refuse a coupled case.
- The defaults of 0090 hold on these benchmarks: no time step took more than 11 iterations.
