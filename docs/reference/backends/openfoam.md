# OpenFOAM backend

The `openfoam` backend solves [`incompressible_flow`](../catalog/incompressible_flow.md), steady and laminar, in two dimensions, with the finite volume method: `simpleFoam` from OpenFOAM v2512 ([ADR 0084](../../adr/0084-openfoam-backend.md)).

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

The container has no network and sees only the run's OpenFOAM case, `native/openfoam`. It stops when the run stops, and at the wall time.

## What it supports

| | |
|---|---|
| Physics | `incompressible_flow`: velocity conditions, as constants or [expressions](../expressions.md) in x and y |
| Analyses | steady only |
| Mesh | Gmsh `.msh` 4.1 with physical groups; triangles of order 1, in the x-y plane, in one piece |
| Schemes | second-order central differences, corrected for skewed and non-orthogonal faces |
| Ranks | one: `parallel: false` |
| Dry runs | yes: `omsys dry-run` counts the unknowns, two of `velocity` and one of `pressure` per cell; it needs Docker's image to be present, as `omsys check` does |
| Platforms | `linux-64`, `linux-aarch64`, `osx-arm64` |
| Characters | nonlinear; elliptic |
| Results | `velocity.vtkhdf` and `pressure.vtkhdf`, at the mesh nodes |

## When it stops

SIMPLE solves the equations in turn until they agree. It stops when the residual of the velocity and of the pressure, at the start of an iteration and as OpenFOAM normalises them, are at most the tolerance.

| `solver` | |
|---|---|
| `nonlinear.relative_tolerance` | the tolerance; default 1e-6 |
| `nonlinear.max_iterations` | default 10000; a flow that has not converged by then is `backend.solver_failed` |
| `nonlinear.absolute_tolerance`, `linear` | refused: `openfoam.setting_not_available` |

The run record holds both residuals of the last iteration, with `measure: nonlinear`.

omsys has no balance for this physics yet, so after every run `check.not_checked` warns of it, and `omsys query RUN checks` gives `passed: false` with convergence `passed` and the balance `not_checked`. No check failed: a failed one would fail the run.

## Results at the nodes

OpenFOAM computes one value per cell. The backend interpolates them to the mesh nodes, with a linear function fitted to the cells around each node, and the run record says so in `backend.settings.node_values`.

- On the boundary, the velocity is the one the case prescribes. At a corner where two conditions meet, it is that of the first in the case.
- The pressure is fitted to cells that have no face on the boundary, and extrapolated to it, and its mean over the domain is 0. It is less accurate than the velocity, most of all along a boundary the flow crosses: on [Kovasznay flow](../benchmarks/incompressible_flow/kovasznay.md) the velocity converges at order 2 and the pressure at about 1.5.

## Errors

- `model.boundary_without_condition`: a part of the boundary has no condition, found on the mesh.
- `backend.net_boundary_flow`: the velocities let more fluid in than out, or less.
- `backend.solver_failed`: the iteration did not converge, or `simpleFoam` stopped; its log is `native/openfoam/simpleFoam.log`.
- `backend.timed_out`: the run passed its wall time and was stopped.
- `openfoam.docker_unavailable`, `openfoam.image_missing`: the container cannot start.
- `openfoam.container_failed`: the container ended before solving; `native/engine.log` has what Docker said.
- `openfoam.two_dimensions_only`, `openfoam.outside_xy_plane`, `openfoam.unsupported_element`, `openfoam.boundary_inside`: the mesh is not one the backend solves on.
- `backend.not_well_posed`: the domain is in pieces that share no edge, so nothing relates their pressures.
- `openfoam.uniform_flow`: the velocity is the same on the whole boundary, and OpenFOAM's normalised residuals cannot confirm such a flow.
- `openfoam.setting_not_available`, `openfoam.unknown_option`: a solver setting it cannot apply.

See [error codes](../errors.md).
