# 0033. Gmsh always out-of-process

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0054](0054-gmsh-mesher.md) (its own environment, named regions as physical groups)
- Refines: [0003](0003-license-apache-2-and-dco.md), [0007](0007-pre-and-post-processing-scope.md)

## Decision

Gmsh (GPL-2.0-or-later with a linking exception) **always runs out-of-process**, through the same isolated-runner mechanism as the backends ([0012](0012-isolated-backend-runners.md)). No legal review of its linking exception is needed.

## Consequences

- Meshing runs once per case, so the extra process costs almost nothing.
- The Apache-2.0 core never loads `libgmsh`.
