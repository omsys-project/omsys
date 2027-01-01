# 0094. OpenFOAM in a coupled run

- Status: Accepted
- Date: 2027-01-01
- Refines: [0003](0003-license-apache-2-and-dco.md), [0084](0084-openfoam-backend.md), [0086](0086-nightly-ci.md), [0090](0090-precice-configuration.md), [0091](0091-coupled-runs.md), [0093](0093-thermal-flow.md)

## Context

The acceptance case of milestone M5 couples a fluid on OpenFOAM with a solid on FEniCSx. FEniCSx takes part in a coupled run since [0092](0092-fenicsx-in-a-coupled-run.md), and OpenFOAM solves the fluid since [0093](0093-thermal-flow.md). Three things are in the way:

- OpenCFD's run-time image has no preCICE and no compiler.
- The container has no network ([0084](0084-openfoam-backend.md)), and the two solvers talk over a socket.
- OpenFOAM has no interface of its own to preCICE.

## Decision

### preCICE in the container

- **preCICE's own OpenFOAM adapter** exchanges the fields. It is a plug-in the solver loads, version 1.4.0, and reads and writes the temperature and the heat flux of a boundary.
- **`pixi run openfoam-precice` builds it, with preCICE 3.5.0,** in OpenCFD's development image of the same OpenFOAM release. That image is pinned by digest and the sources by commit. The result is a folder of libraries in the `openfoam` environment, kept in `.cache` too.
- **OpenCFD's run-time image stays as it is.** A coupled run mounts the folder into it, read-only.
- **Without the libraries** a coupled case is refused before meshing with `backend.precice_missing`. `OMSYS_OPENFOAM_PRECICE` names another folder.
- **Licenses:** the adapter is under the GPL and preCICE under the LGPL. Both are built on the user's machine and loaded by OpenFOAM inside the container. omsys contains, links and distributes neither ([0003](0003-license-apache-2-and-dco.md)).

### The connection

- **The container still has no network.** OpenFOAM listens on the container's own loopback. The backend's process listens on the same port of the host's loopback and carries each connection into the container through `docker exec`, over its standard input and output. Inside, a few lines of Perl pass the bytes on: of the languages with sockets, the image has only that one.
- **OpenFOAM is the one that listens,** as [0091](0091-coupled-runs.md) has it. A port taken in the meantime is `openfoam.port_unavailable`.
- The container also sees the run's `coupling` folder, where the solvers find each other.

### OpenFOAM's part

- **`thermal_flow` takes a heat flux and gives a temperature.** The other way round is refused with `backend.unsupported_coupling`. For the same problem, the case gives the temperature from the fluid and the heat flux from the solid.
- **The values are at the centres of the faces** on the interface, and the conductivity the adapter turns a flux into a gradient with is the case's.
- **The temperature is not shifted** in a coupled run, as it is otherwise ([0093](0093-thermal-flow.md)): the adapter gives the other solver OpenFOAM's own values. A temperature that is the same everywhere then iterates on round-off, for as many iterations as `max_iterations` allows, until the first exchange changes it. Only the solve of a step that stands is judged and recorded.
- **Implicit Euler and BDF2,** as in a run alone.

### Benchmarks

Five in `benchmarks/coupled/`, with exact solutions, OpenFOAM for the fluid and FEniCSx for the solid:

| Benchmark | What it checks |
|---|---|
| developed flow over a heated slab, strong | the sign and size of both fields, with a flow |
| the same, one way, heat flux from the slab | each field alone |
| the same, one way, temperature from the flow | |
| a fluid and a solid that cool together, implicit Euler | the order in time under a strong coupling |
| the same, BDF2 | that repeating a step keeps the two steps before it |

The bound on the temperature over the slab is omsys's own, 0.05 K, set after the error had been seen: 0.009 K. With the conductivity of the fluid or the slab, or the specific heat of the fluid, 10 % off, the benchmark fails, and with a mesh twice as coarse it passes, at 0.023 K. The bound for BDF2 is that of [0093](0093-thermal-flow.md): implicit Euler, off by 0.078 K in the fluid, fails it.

No engine solves these alone, so the tests name the two that do, and check that every shipped benchmark passes on some engine or pair.

### In CI

Both tiers build the libraries and keep them in a cache. The nightly jobs on new engine versions leave the coupled benchmarks out: preCICE and the adapter are built for the pinned versions. This changes [0086](0086-nightly-ci.md).

## Alternatives rejected

- **An image of omsys's own, with preCICE in it.** It would have to be built, published and kept up to date, and it would distribute the GPL adapter.
- **A network for the container,** or a published port. Either gives the solver more than the one connection it needs.
- **A socket in a shared folder.** preCICE connects over TCP or MPI only.
- **An adapter of omsys's own.** It would need the same build, and the existing one is maintained with preCICE.

## Consequences

- The first build takes some minutes, and needs a network.
- A move of OpenFOAM's pin moves the development image too. A test checks that the release is the same.
- Two OpenFOAM blocks cannot be coupled: both would listen, and neither takes a temperature.
