# 0125. A flow with a solid that deforms

- Status: Accepted
- Date: 2027-01-02
- Amends: [0089](0089-coupling-section.md), [0090](0090-precice-configuration.md), [0094](0094-openfoam-in-a-coupled-run.md)

## Context

Coupled blocks could exchange heat only. A flow that bends a solid, and the solid that moves the flow's boundary, could not be posed ([#163](https://github.com/omsys-project/omsys/issues/163)).

## Decision

- **Two more coupling fields, `force` and `displacement`.** The flow gives its force and the solid its displacement. Both are lists of vectors at points of the interface. `linear_elasticity` and `incompressible_flow` have them, and lose the coupling fields the catalog had listed for them and nothing used.
- **The force is summed, the displacement is interpolated.** preCICE maps the force so that its total is kept, and the displacement so that a uniform one stays uniform. The displacement has points of its own, the corners of the flow's cells, in a second preCICE mesh.
- **The flow goes first in a serial scheme,** and `strong` repeats a step until the displacement no longer changes. `one_way`, `two_way` and `strong` are all allowed.
- **The coupling stands for any condition of the receiving block on the interface,** not a thermal one only. The fluid on it moves with the solid.
- **The flow needs a boundary with a `pressure` condition,** `coupling.closed_flow` otherwise. Without one, the level of the pressure is not known, and nor is the force; and the solid has no room to move. OpenFOAM does not shift the pressure in such a run, since its level loads the solid.
- **OpenFOAM moves its mesh.** The displacement of the interface is spread over the fluid by a Laplace equation whose diffusivity falls with the square of the distance from it. The other boundaries stay where they are, and the mesh slides along those with `slip`.
- **Results are given at the places the case draws.** A flow beside a solid that moves has one more, `mesh_displacement`. The balances of the flow are judged on the mesh as moved, with the velocity relative to it.
- **Where the solid moves the end of another boundary out of its line,** the flow is solved in a domain that differs there. The run warns, with the distance.
- **The solid is undeformed on the interface at the start,** `backend.start_conflict` otherwise, when it moves a flow.
- **`implicit_euler` only for a flow that a solid moves.** OpenFOAM gives the fluid on a moving wall the mean velocity of the step, which is of order 1 in time. With `bdf2`, a mesh twice as fine and half the step lowered the error of the displacement by a third only. The order would be lost without a word, so the backend refuses it.
- **The flow in 2D, the solid with small displacements,** as both backends have them.

## Alternatives rejected

- **Exchanging a stress instead of a force.** The two meshes differ, so its total would not be kept.
- **Results at the moved places.** Values at a point, along a line and against a reference would then need the displacement first.
- **Accepting a closed flow with a reference pressure.** The force would depend on a number the user may not know it does.

## Verification

`sheared_layers` has an exact solution in time, with a solid as light as the fluid. `one_way_force` checks the force alone against another. `elastic_flag` is the steady test FSI1 of Turek and Hron; the law of the solid differs from theirs, and the page says by how much that changes the value.

## Consequences

- Their tests that vibrate, FSI2 and FSI3, need a solid with large displacements in time, which no backend solves yet.
