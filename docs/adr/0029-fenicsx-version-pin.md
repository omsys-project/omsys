# 0029. One pinned FEniCSx version per release

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0057](0057-fenicsx-backend.md) (the FEniCSx backend on dolfinx 0.10), [0088](0088-dolfinx-0-11.md) (the pin moves to 0.11)

## Context

As of 2026-12-13, the preCICE FEniCSx adapter (v1.0.2) targets dolfinx 0.10. conda-forge has dolfinx 0.11, and upstream released 0.12 on 2026-12-11. dolfinx's interfaces change between releases.

## Decision

- Each omsys release supports **one pinned dolfinx version**: the newest one the preCICE FEniCSx adapter supports (currently 0.10).
- The pin is re-checked every release, and recorded in the FEniCSx backend's lockfile and in each `run.json`.
- During M4 (coupling), check whether the adapter already works with 0.11, and move the pin up if it does.

## Alternatives rejected

- **Newest dolfinx for single-physics runs, older for coupled runs.** Isolated runners make it possible, but the adapter code would have to handle two dolfinx interfaces.
- **Always the newest dolfinx, waiting for the preCICE adapter before shipping coupling.** Puts the first release's coupling milestone at the mercy of another project's schedule.

## Consequences

- One version to test and maintain.
- omsys's FEniCSx backend may lag upstream dolfinx by a release or two.
