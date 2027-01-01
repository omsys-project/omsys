# 0090. The generated preCICE configuration, and where preCICE comes from

- Status: Accepted
- Date: 2027-01-01
- Refines: [0018](0018-generated-precice-config.md), [0089](0089-coupling-section.md)

## Context

[0018](0018-generated-precice-config.md) has omsys write preCICE's XML from the model, with defaults a case can override. Milestone task M5-2 writes the generator and asks that preCICE itself validates what it writes, so CI needs preCICE.

Found before this was written, with preCICE 3.5.0:

- conda-forge has no preCICE for macOS or for Linux on Arm. Its Linux x86_64 build did not solve together with dolfinx. Built from source in the `fenicsx` environment, it works.
- On the heated-plate tutorial, with OpenFOAM and FEniCSx, 100 time steps to a tolerance of 1e-5 took 215 iterations with Aitken's acceleration and 214 with quasi-Newton.
- Mapping with radial basis functions stops with an error when points of an interface mesh coincide. preCICE's FEniCSx adapter gives such points: 907 on the tutorial's interface, 603 of them distinct. With distinct points the mapping works on that interface and on the straight lines and the flat square tried. On a smooth field given at 41 points of a line, its largest error was about 30 times smaller than the nearest neighbour's.
- The configuration this generator writes ran the tutorial, with names changed to match and distinct points: 305 iterations to 1e-6 in a serial scheme, 218 in a parallel one. With the two mappings the interface temperatures agree to 1e-4 of the 10 K difference in the middle of the plate, and differ by up to 2e-3 of it within 1 % of its ends, where the heat flux is steepest.
- A preconditioner named for Aitken acceleration stops preCICE with an internal error. Without one, preCICE uses the same as for quasi-Newton.

## Decision

### The configuration

- **The generator is in the core,** in `omsys.pipeline.internal.coupling`. It uses only the SI case and the dimension of the mesh. No adapter knows preCICE's XML.
- **Each physics block is a participant,** under its own name, with one mesh: the points of the interface at which its solver knows the fields. An adapter must give distinct points.
- **The block that gives the temperature goes first** in a serial scheme, and the heat flux of the other is accelerated. In a parallel scheme both fields are.
- **The first guess** is the initial state: each block gives its field before the first step, except the one that goes first in a serial scheme, whose field is not needed earlier.
- **A step is done** when the temperature changes by no more than the tolerance. The heat flux is not measured: where the blocks are in equilibrium it is zero, and its relative change is only round-off.
- **A step that needs more than `max_iterations` ends the run** (`strict` in preCICE). It is not accepted with a warning.
- **One TCP connection,** between the first processes of the two solvers. It also passes where many connections cannot, as into a container without a network.

### Defaults

| Setting | Default |
|---|---|
| `scheme` | `serial` |
| `mapping` | `rbf`: thin-plate splines with a partition of unity, which have no radius to choose |
| `relative_tolerance` | 1e-6 |
| `max_iterations` | 50 |
| `acceleration` | `quasi_newton` (IQN-ILS) |
| `relaxation` | 0.5 |

They follow 0018. They are checked again on the coupled benchmarks, when coupled runs exist.

### preCICE itself

- **`pixi run precice` builds the pinned release, 3.5.0, and its Python bindings** into the `fenicsx` environment. The sources are fetched by commit, which git verifies. What is built is kept in `.cache/precice`, and CI caches that folder.
- **It is optional.** Nothing but a coupled run needs it.
- preCICE is under the LGPL. Like dolfinx it runs only in a solver's process, never in omsys's ([0003](0003-license-apache-2-and-dco.md)).

### Verification

Every combination of strength, scheme, mapping and acceleration, in 2D and in 3D, is given to preCICE's own `precice-config-validate`, in CI on every pull request.

## Alternatives rejected

- **Radial basis functions with compact support.** They need a radius in terms of the mesh size, and a poor one gives a poor mapping without a message.
- **A separate environment for preCICE.** The solver process loads dolfinx and preCICE together.
- **Publishing preCICE packages.** omsys would have to maintain them, for what conda-forge may come to offer.

## Consequences

- Building takes about a minute on a laptop, once per change of the environment.
- No command uses the generator until the coupled launch (M5-3). `omsys run` will write the configuration next to the native cases.
