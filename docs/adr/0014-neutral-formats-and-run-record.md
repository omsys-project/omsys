# 0014. Neutral mesh/result formats, named regions, run record

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0058](0058-run-directory-and-record.md) (the run directory and `run.json`)

## Decision

- **Mesh input:** anything meshio or Gmsh can read. The internal standard is Gmsh `.msh` v4 or XDMF/HDF5, with **named physical groups** for regions and boundaries.
- **Results:** VTKHDF or XDMF/HDF5, opening directly in ParaView, with field names from the physics catalog ([0011](0011-physics-catalog.md)).
- **Run record:** a `run.json` per run, holding the schema version, a hash of the model, backend names and versions, and each backend's environment lockfile or image digest ([0012](0012-isolated-backend-runners.md)).
- **Boundary conditions, materials and coupling interfaces refer to named regions** (`boundary: inlet`), never to node or element IDs.

## Consequences

- The same model runs on any mesh and any backend, as long as the mesh carries the named regions.
- Adapters translate named regions to the engine's own notion (patches in OpenFOAM, tags in dolfinx, attributes in MFEM).
- The run record makes results traceable and enables later restart and sweep features ([0025](0025-deferred-features.md)).
