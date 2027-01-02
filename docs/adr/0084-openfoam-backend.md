# 0084. The OpenFOAM backend

- Status: Accepted
- Date: 2026-12-29
- Refined by: [0093](0093-thermal-flow.md) (flow that carries heat, in time)
- Amended by: [0096](0096-openfoam-cells-around-the-nodes.md) (the cells, the values at the nodes and the meshes of the benchmark)
- Amends: [0032](0032-benchmark-tolerances.md) (a wider tolerance for one rate), [0054](0054-gmsh-mesher.md) (a backend's solver process reads meshes with Gmsh), [0076](0076-diagnostics-measured-alike.md) and [0077](0077-checks-after-the-solve.md) (a segregated solver reports a nonlinear residual), [0071](0071-benchmarks-for-every-end-to-end-check.md) (the L2 norm measures vectors)
- Refines: [0012](0012-isolated-backend-runners.md), [0057](0057-fenicsx-backend.md), [0083](0083-incompressible-flow.md)

## Context

Milestone task M4-2 adds the backend that solves the [`incompressible_flow`](0083-incompressible-flow.md) entry with finite volumes. [0083](0083-incompressible-flow.md) left it the checks that need a mesh, a convergence criterion for a segregated solver, and what to do with `solver.linear`.

OpenFOAM's current release has no conda package for macOS or for Linux on ARM: conda-forge has an older one, for Linux x86_64 only. OpenCFD publishes a run-time container image of each release for both processors. The image's `latest` tag names v2512; v2606 is published too, and the nightly tier tries it ([0086](0086-nightly-ci.md)). The image has no Python, so omsys's worker cannot run in it.

Tried on that image before this was written:

- A container started with `docker run --interactive` sees its standard input close when the `docker` client dies, even when it is killed.
- `simpleFoam` ends with status 0 when it reaches its last iteration, converged or not.
- `simpleFoam` stops when the velocities prescribed do not balance to 1e-8 of the flux.
- On Kovasznay's exact solution, central schemes on Gmsh's triangles with plain linear interpolation converged at a rate near 1.5 in the velocity. With a correction for skewed faces and gradients fitted over the cells that share a point, the rate was 2.
- OpenFOAM's usual pressure condition where the velocity is given, a normal derivative of 0, leaves an error in the pressure of the cells along a boundary the flow crosses, which does not fall as the mesh is refined. `fixedFluxExtrapolatedPressure` avoids that condition but `simpleFoam` refuses it when the velocity is given on the whole boundary.

## Decision

### Where it runs

- **Python outside the container.** The backend's steps run in a small pixi environment, `openfoam`, with numpy, h5py and Gmsh's reader. The solver process that `run` starts writes the OpenFOAM case, runs the container, reads the fields back and writes the results. This is the same on macOS and on Linux. It reads the mesh with Gmsh's Python module, in that process and environment only, so the core still never loads Gmsh ([0033](0033-gmsh-out-of-process.md)).
- **OpenCFD's own image, unmodified,** `opencfd/openfoam-run` for v2512, pinned by the digest of its multi-platform index. The digest is in `backend.settings.container_image` of `run.json`, and the platform that ran in an engine message. omsys ships no OpenFOAM and links none.
- **A run never downloads the image.** Docker missing or stopped is `openfoam.docker_unavailable`, and an absent image `openfoam.image_missing`, both from `validate`, so `omsys check` says so with the command that fixes it. `capabilities` needs no Docker, since `--backend auto` asks every backend about every case. `OMSYS_DOCKER` names the `docker` command when it is not on the PATH.
- **What the container may do.** It has no network, no capabilities, the user's own user and group, and one folder: the run's OpenFOAM case. Under rootless Docker it runs as the container's root, which is the user.
- **Stopping.** The container's script kills the solver when its standard input closes, so it ends with the process that started it, however that ends. `timeout` in the container stops it at the wall time in any event ([0081](0081-stopping-engines-and-malformed-input.md)).

### What it solves

- **`simpleFoam`, laminar,** with SIMPLEC, on one process, for steady `incompressible_flow` with `velocity` conditions, on 2D meshes of straight triangles. A 3D case is `openfoam.two_dimensions_only`, other elements are `openfoam.unsupported_element`, and a condition on facets inside the domain is `openfoam.boundary_inside`. Each can be added with a benchmark.
- **The mesh is written by the adapter,** as a layer of prisms one cell thick. The order of cells and faces is then known, and `checkMesh` checks it on every run; what it flags is a warning among the engine messages.
- **Second-order schemes:** central differences for convection and diffusion, with corrections for skewed and non-orthogonal faces.
- **Prescribed velocities** may be expressions, evaluated by omsys, never by OpenFOAM. Each face gets the average over the face, by a Gauss rule, not the value at its centre: a finite volume takes what flows through a face, so velocities that balance still do on the mesh.
- **Solver settings.** `solver.nonlinear` sets the tolerance (default 1e-6) and the most iterations (default 10000). `solver.linear` and `absolute_tolerance` cannot be applied, and are refused with `openfoam.setting_not_available`.

### Checks on the mesh

- **Every boundary facet needs a condition.** The core checks it after meshing, for every backend, and refuses the case with `model.boundary_without_condition`. The facets are those of one cell only: a facet in no named region is not in the mesh file.
- **No net flow.** Velocities that let more in than out, beyond 1e-9 of the integral of the speed over the boundary, stop the run with `backend.net_boundary_flow`. The adapter checks it, on the averages it prescribes. A dry run makes the same check.
- **Flat, and in one piece.** A surface that is not flat in x and y is `openfoam.outside_xy_plane`: the adapter would solve on its projection. A domain in pieces that share no edge is `backend.not_well_posed`, since each piece has a pressure level of its own and the entry fixes only one.
- **Not a uniform velocity.** OpenFOAM normalises a residual by how much the field varies. With the same velocity on the whole boundary nothing varies, the residuals are round-off and stay near 0.4, so the case is refused with `openfoam.uniform_flow` rather than iterated to the limit.

### Convergence

- A segregated solver solves its linear systems roughly and many times over, so the true residual of one says nothing about the solution. It reports instead the **nonlinear residual** of each equation: its residual with the current fields, before it is solved again, in the last iteration. This is the initial residual OpenFOAM prints, normalised as OpenFOAM does, and what its own `residualControl` compares.
- A `ConvergenceRecord` gains `measure`, `linear` (the default, as [0076](0076-diagnostics-measured-alike.md) defines it) or `nonlinear`. The field is optional in the contract and in `run.json`, where a record without it is linear, so the contract stays `omsys-backend/v1` and earlier records are still read. `run.json`, the report and `omsys query RUN convergence` show it.
- The check after the solve holds a nonlinear residual to 1e-6, or to the case's own tolerance when that is looser. On Kovasznay flow a tolerance of 1e-9 gave the same errors as 1e-6, to six decimals.
- An iteration that ends above its tolerance is `backend.solver_failed`, and there is no result.
- The balance stays `not_checked`, as [0083](0083-incompressible-flow.md) says.

### Results

- OpenFOAM's values belong to cells. omsys's results are at the mesh nodes, so the adapter **interpolates** them, and `backend.settings.node_values` says so: at each node, a linear function fitted by least squares to the cells around it. On the boundary the velocity is the one prescribed; where two conditions meet, the first in the case.
- The pressure is fitted to cells that have no face on the boundary, because of the error described above. The nodes along the boundary are extrapolated from inside. On a mesh with fewer than six such cells all cells are used, and an engine message warns of it.
- The pressure is multiplied by ρ and shifted so that its mean over the domain, as the nodes give it, is 0.

### The benchmark

Kovasznay flow, an exact solution with convection, diffusion and a pressure gradient, at a density other than 1. Over three meshes the velocity must converge at 2 ± 0.1 in the L2 norm, as [0032](0032-benchmark-tolerances.md) asks, and the pressure at 1.5 ± 0.3. The pressure's rate is omsys's own estimate, for an error of O(h) in a layer of width O(h) along the boundary the flow crosses; it is not a published one, so its tolerance is wider. The meshes have sizes 0.05, 0.025 and 0.0125. The benchmark first began at 0.1, about ten cells along a side. It passed on macOS, with velocity rates of 1.98 and 1.96, and failed on Linux x86_64, with 1.90 and 1.99, on OpenFOAM v2512 and v2606 alike. Gmsh's mesh is not the same at every size, and that scatters the rate. Over 15 sequences of four meshes on macOS, starting between 0.091 and 0.109, the velocity's rate was 1.91 to 2.02 between the first two meshes (standard deviation 0.032), 1.92 to 1.98 between the next two (0.017) and 1.99 to 2.07 between the last two (0.022). So the coarsest mesh was dropped and the tolerance kept. The pressure's rate scatters more: 1.31 to 1.74 and 1.14 to 1.56 between the finer meshes, so other sizes than these can fall outside its tolerance. Leaving out the density, using first-order upwind convection or a wrong viscosity fails the benchmark. The `l2` norm adds the squares of a vector's components, so it measures the velocity too.

## Alternatives rejected

- **Python inside the container.** omsys would build and publish an image of its own, with OpenFOAM in it, for every release.
- **conda-forge's package.** It is one release behind, and leaves out macOS and Linux on ARM.
- **`gmshToFoam` for the mesh.** The order of its faces is known only after it ran, and a velocity given by an expression needs it before: the run would take two containers.
- **Expressions in OpenFOAM's syntax.** A second evaluator could give other values than omsys's.
- **Cell values in the result files.** Every reader of results, `omsys query` and the benchmarks work at nodes, and would need a second path.
- **The pressure as OpenFOAM leaves it in the cells along the boundary.** It is more accurate on a coarse mesh, but refining the mesh does not improve it.
- **Judging a linear solve's true residual,** as for the other backends. It would pass a flow that is far from converged.

## Consequences

- The backend needs Docker, and one `docker pull` before the first run. CI pulls the image.
- `omsys compare` without `--backend` runs every installed backend, and no benchmark suits both solids and flow, so the backends have to be named.
- At a high Reynolds number on a coarse mesh, central differences may not converge. That is reported, never hidden by a more dissipative scheme.
- The pressure is less accurate than the velocity, most of all along a boundary the flow crosses.
- The lid-driven cavity's published values (M4-3) are at points that are not mesh nodes, so that benchmark needs a rule of its own.
