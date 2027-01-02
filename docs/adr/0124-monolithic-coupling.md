# 0124. Two blocks solved as one system

- Status: Accepted
- Date: 2027-01-02
- Amends: [0006](0006-partitioned-coupling-precice.md), [0089](0089-coupling-section.md)

## Context

Coupled blocks are solved by two solvers that exchange fields through preCICE. They repeat each time step until they agree, which may take many repeats or never end when the coupling is strong, and they cannot solve a steady case. ADR 0006 planned a second strategy, one system within one backend ([#146](https://github.com/omsys-project/omsys/issues/146)).

## Decision

- **`strategy: partitioned | monolithic`** in the `coupling` section chooses, per coupling; `partitioned` is the default. Nothing else in the case changes, so a case runs both ways with one line.
- **For two `heat_transfer` blocks, with `strength: strong`.** One system is always fully coupled, so a weaker strength is an error, `coupling.not_monolithic`. So is another physics.
- **A backend says it can with `monolithic` in its manifest.** It gets a case with both blocks and the `coupling` section; `SICase.monolithic` tells. FEniCSx can; the others refuse.
- **The run is a plain one:** one mesh, one result for each field, one balance over both blocks. `run.json` names the strategy under `coupling`, and its counts of exchanges are null.
- **A steady case is allowed,** since nothing has to step towards agreement.
- **The blocks may touch on the interface only.** One system joins cells that share nodes, and with two solvers any other contact is insulated. A case where that differs is refused, `mesh.blocks_do_not_fit`, and so is a condition on a boundary of the other block.
- **Where the initial temperatures differ on the interface,** the nodes there start at the mean, with a warning.

## Alternatives rejected

- **Choosing the strategy for the user.** The two give different run directories and need different backends, so the case should say it.
- **A fourth `strength`.** Strength says what acts on what, and strategy how it is solved.
- **Splitting the result into one for each block.** It would copy every file to say what the regions already tell.
- **One block over several domains instead** ([0111](0111-several-domains-in-one-physics.md)). It has one source and one initial state for all its domains, and a case written for two solvers would have to be rewritten.

## Verification

`joined_slabs` is the case of `strong_slabs` with the one line added. Both are held to the same exact solution: the two solvers within 1e-3 K, set by the coupling's tolerance, and the one system within 1e-8 K. `joined_curved_slabs` converges at order 2 with a flux that varies along the interface. `joined_steady` has conductivities 5000 apart and a block no one could solve alone.

## Consequences

- Elastic blocks, and heat with flow in one system, can follow behind the same key.
