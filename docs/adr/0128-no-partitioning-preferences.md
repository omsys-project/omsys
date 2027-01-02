# 0128. No partitioning preferences in a case

- Status: Accepted
- Date: 2027-01-02
- Amends: [0009](0009-mpi-from-first-release.md)

## Context

[0009](0009-mpi-from-first-release.md) says that the schema carries partitioning preferences: how the mesh is divided among the processes of a parallel run. `resources` has only ever had `ranks` and `gpu` ([#150](https://github.com/omsys-project/omsys/issues/150)).

## Decision

- **A case does not say how its mesh is partitioned.** `resources` keeps `ranks` and `gpu`, and any other key stays an error.
- **Each backend divides the mesh as it sees fit.** That is a choice of how to compute, as the order of the unknowns is, and the answer does not depend on it beyond what the solver's tolerance leaves.

## Why

- Each engine has methods and settings of its own, which one neutral key cannot describe. A key that most backends must refuse is worth little.
- Nobody has asked for it, and no run of omsys has been limited by it.
- It can be added later without breaking a case. That was the reason to put resources into the schema early, and it holds for this key too.

## Consequences

- Of the three parts of #150, this one is dropped. MFEM on several processes ([#200](https://github.com/omsys-project/omsys/issues/200)) and schedulers ([#201](https://github.com/omsys-project/omsys/issues/201)) have issues of their own.
