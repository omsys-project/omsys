# OpenFOAM backend

The `openfoam` backend solves laminar flow in two dimensions with the finite volume method, on OpenFOAM v2512:

- [`incompressible_flow`](../catalog/incompressible_flow.md), steady with `simpleFoam` ([ADR 0084](../../adr/0084-openfoam-backend.md)) and in time with `pimpleFoam` ([ADR 0112](../../adr/0112-open-and-transient-flow.md));
- [`thermal_flow`](../catalog/thermal_flow.md), flow that carries heat, in time, with `buoyantBoussinesqPimpleFoam` ([ADR 0093](../../adr/0093-thermal-flow.md)), and with buoyancy where the case gives `gravity` ([ADR 0113](../../adr/0113-buoyancy.md)).

## Installing

OpenFOAM runs in OpenCFD's official container image, so the backend needs [Docker](https://docs.docker.com/get-docker/), started. Its Python runs outside the container, in an environment of its own:

```bash
pixi install -e openfoam
```

```bash
pixi run openfoam-image
```

The second command downloads the image, pinned by its digest, for Linux on x86_64 or ARM; Docker Desktop runs it on a Mac. A run never downloads it: `omsys check` reports a missing image and gives the command.

`OMSYS_DOCKER` names the `docker` command when it is not on the `PATH` or in Docker's usual places. `OMSYS_OPENFOAM_PYTHON` names another Python with numpy, h5py and Gmsh's Python module.

The container has no network and sees only the run's OpenFOAM case, `native/openfoam`; in a coupled run, also what is [below](#coupled-runs). It stops when the run stops, and at the wall time.

## What it supports

| | |
|---|---|
| Physics | velocity, slip and pressure conditions; for `thermal_flow`, temperature and heat flux conditions too. Values are constants or [expressions](../expressions.md) in x and y, not in t |
| Analyses | `incompressible_flow` steady and transient, `thermal_flow` transient |
| Time schemes | `implicit_euler` (default) and `bdf2` |
| Mesh | Gmsh `.msh` 4.1 with physical groups; triangles and quadrilaterals of order 1, also in one mesh, in the x-y plane, or tetrahedra of order 1 ([ADR 0116](../../adr/0116-flow-in-three-dimensions.md)); in one piece. A coupled flow is solved in 2D only |
| Schemes | second-order central differences, corrected for skewed and non-orthogonal faces |
| Ranks | one: `parallel: false` |
| Coupled runs | `thermal_flow`: takes a heat flux, gives a temperature. `incompressible_flow`: takes a displacement, with `implicit_euler`, and gives a force |
| Dry runs | yes: `omsys dry-run` counts the unknowns, two of `velocity` and one each of `pressure` and `temperature` per cell; it needs Docker's image to be present, as `omsys check` does |
| Platforms | `linux-64`, `linux-aarch64`, `osx-arm64` |
| Characters | nonlinear; elliptic and parabolic |
| Results | `velocity.vtkhdf`, `pressure.vtkhdf` and, for `thermal_flow`, `temperature.vtkhdf`; beside a solid that moves, `mesh_displacement.vtkhdf`; at the mesh nodes. In time, at the start and every step; the pressure has no value at the start |

## Coupled runs

In a [coupled case](../coupling.md), a `thermal_flow` block exchanges heat with another block, such as a solid on FEniCSx ([ADR 0094](../../adr/0094-openfoam-in-a-coupled-run.md)). An `incompressible_flow` block exchanges its force for the displacement of an elastic solid, and OpenFOAM moves its mesh with it ([ADR 0125](../../adr/0125-flow-with-a-deforming-solid.md)). Both need preCICE and its OpenFOAM adapter as libraries the container can load:

```bash
pixi run openfoam-precice
```

It builds them in OpenCFD's development image, which it downloads, and puts them into the `openfoam` environment. `OMSYS_OPENFOAM_PRECICE` names another folder that holds them. The adapter is under the GPL; omsys does not distribute it.

A coupled run mounts that folder, read-only, and the run's `coupling` folder into the container. The container still has no network: the backend carries the other solver's connection into it.

## When it stops

The equations are solved in turn until they agree, in a transient run in every time step. That stops when the residual of each, at the start of an iteration and as OpenFOAM normalises it, is at most the tolerance.

| `solver` | |
|---|---|
| `nonlinear.relative_tolerance` | the tolerance; default 1e-6 |
| `nonlinear.max_iterations` | default 10000, and in a transient run 1000 in each time step; a flow or a step that has not converged by then is `backend.solver_failed` |
| `nonlinear.absolute_tolerance`, `linear` | refused: `openfoam.setting_not_available` |

The run record holds the residuals of the last iteration, in a transient run of every time step, with `measure: nonlinear`.

A long time step on a fine mesh in a viscous fluid takes many iterations. The time step is the setting to change first.

After every run omsys checks that the results at the nodes keep the balance of mass, of momentum and, with heat, of energy ([ADR 0114](../../adr/0114-balance-of-flows.md)). It computes them from the results and the case, and takes nothing from OpenFOAM.

## Cells and results at the nodes

OpenFOAM does not solve on the elements of the mesh. The backend builds one cell around each mesh node, and OpenFOAM computes one value per cell. On meshes that repeat a pattern, such as a grid cut into right triangles, the velocity on the triangles themselves does not converge to the solution ([ADR 0096](../../adr/0096-openfoam-cells-around-the-nodes.md)). `mesh.cells` in the run record counts the triangles, and `dofs` the cells solved on.

The backend carries each cell's value to its node with a linear function fitted to the cells next to it, and the run record says so in `backend.settings.node_values`.

- On the boundary, the velocity is the one the case prescribes. At a corner where two conditions meet, it is that of the first in the case.
- Along a boundary, the pressure is fitted to cells that have no face on the boundary, and extrapolated. It is less accurate than the velocity, most of all along a boundary the flow crosses: on [Kovasznay flow](../benchmarks/incompressible_flow/kovasznay.md) the velocity converges at order 2 and the pressure at about 1.5.
- Nodes on a boundary have the velocity, pressure or temperature prescribed there, and the pressure is extrapolated only to `velocity` and `slip` boundaries. Its mean over the domain is 0 where no boundary has a `pressure` condition, and it is not shifted where one has.
- Any mesh of triangles and quadrilaterals will do, regular or not. In 2D, to build the cells, a quadrilateral is split into two triangles; the results are on the quadrilateral ([ADR 0115](../../adr/0115-flow-on-quadrilaterals.md)). The order falls towards 1 where obtuse triangles lie along a boundary and all lean one way.
- Along a `slip` boundary where the speed varies, the velocity is accurate to the first order only ([ADR 0093](../../adr/0093-thermal-flow.md)).

## Errors

- `model.boundary_without_condition`: a part of the boundary has no condition, found on the mesh.
- `backend.net_boundary_flow`: the velocities let more fluid in than out, or less.
- `backend.solver_failed`: the iteration did not converge, or the solver stopped; its log is `native/openfoam/simpleFoam.log` or `native/openfoam/buoyantBoussinesqPimpleFoam.log`.
- `backend.timed_out`: the run passed its wall time and was stopped.
- `openfoam.docker_unavailable`, `openfoam.image_missing`: the container cannot start.
- `openfoam.container_failed`: the container ended before solving; `native/engine.log` has what Docker said.
- `backend.precice_missing`: a coupled case needs the libraries `pixi run openfoam-precice` builds.
- `openfoam.port_unavailable`: in a coupled run, the port for the other solver was taken in the meantime.
- `openfoam.two_dimensions_only`, `openfoam.outside_xy_plane`, `openfoam.unsupported_element`, `openfoam.boundary_inside`: the mesh is not one the backend solves on.
- `backend.not_well_posed`: the domain is in pieces that share no edge, so nothing relates their pressures.
- `openfoam.time_dependent_condition`: a condition on the boundary depends on `t`.
- `openfoam.uniform_flow`: the velocity does not vary, and OpenFOAM's normalised residuals cannot confirm such a flow.
- `openfoam.setting_not_available`, `openfoam.unknown_option`: a solver setting it cannot apply.

See [error codes](../errors.md).
