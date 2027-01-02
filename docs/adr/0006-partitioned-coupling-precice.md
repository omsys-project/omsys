# 0006. Partitioned coupling through preCICE first

- Status: Accepted; the second strategy is in [0124](0124-monolithic-coupling.md)
- Date: 2026-12-13

## Context

Coupling is either **partitioned** (each physics in its own solver, possibly different methods and backends, exchanging data at interfaces) or **monolithic** (one combined system, more robust for strongly coupled problems, but only possible inside a single engine). The project's point is mixing methods and backends.

## Decision

- The schema describes coupling **independently of strategy**: which physics are coupled, at which named interfaces, which fields are exchanged, and whether the coupling is one-way, two-way or strong.
- **Partitioned coupling through preCICE** is the first strategy implemented.
- **Monolithic coupling within a single backend** (e.g. FEniCSx or MOOSE) is a planned second strategy, selectable per coupling.

## Alternatives rejected

- **Monolithic only.** Can't mix FVM fluid with FEM solid across engines.
- **A home-grown coupling library.** preCICE already provides data mapping, coupling schemes and acceleration.

## Consequences

- The preCICE configuration is generated from the model ([0018](0018-generated-precice-config.md)).
- Each backend that takes part in coupling needs a preCICE adapter, or omsys must provide one.
- Strongly coupled problems may converge poorly under partitioned coupling until the monolithic strategy lands.
