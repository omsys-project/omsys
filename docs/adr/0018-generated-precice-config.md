# 0018. Generate the preCICE configuration from the model

- Status: Accepted
- Date: 2026-12-13

## Context

preCICE needs an XML configuration: participants, meshes, exchanged data, mapping between meshes, and the coupling scheme. The omsys model already holds most of this: which physics are coupled, at which named interfaces, which fields, one-way or two-way ([0006](0006-partitioned-coupling-precice.md)).

## Decision

- omsys **generates the preCICE configuration** from the model; users never write it by hand.
- Defaults are chosen automatically, e.g. serial-implicit coupling with quasi-Newton acceleration for two-way coupling, and radial-basis-function mapping between non-matching meshes.
- Any default can be overridden in an `advanced:` block of the coupling section.

## Consequences

- The generated XML is written next to the native cases so it can be inspected.
- The defaults themselves need verification on the coupled benchmark ([0019](0019-first-release-backends-and-benchmarks.md)).
