# 0054. The Gmsh mesher: its own environment, named regions as physical groups

- Status: Accepted
- Amended by: [0084](0084-openfoam-backend.md) (a backend's solver process reads meshes with Gmsh), [0100](0100-schema-parts-and-examples.md) (STEP files are converted to metres), [0101](0101-finer-mesh-near-regions.md) (smaller elements near named regions), [0102](0102-what-the-mesh-turned-out-to-be.md) (region sizes and element quality), [0103](0103-inspect-a-geometry.md) (a step that lists the geometry)
- Date: 2026-12-13
- Refines: [0033](0033-gmsh-out-of-process.md), [0024](0024-geometry.md)
- Refined by: [0065](0065-trusted-input-files-and-whole-run-limits.md), [0074](0074-no-condition-is-dropped.md)

## Context

Gmsh builds every mesh ([0007](0007-pre-and-post-processing-scope.md), [0024](0024-geometry.md)) and always runs out of process ([0033](0033-gmsh-out-of-process.md)). This ADR fixes how the mesher runs, how named regions become physical groups, and what it reports (milestone task M1-9).

## Decision

- **Its own environment.** Gmsh is installed only in the pixi environment `gmsh`. The mesher (`omsys.adapters.gmsh:GmshMesher`) runs there through the isolated runner ([0052](0052-isolated-runner.md)), which gains a mesher role next to the backend role. It imports `gmsh` inside its methods, so importing omsys never loads Gmsh. An import-linter contract forbids `gmsh` in the model, pipeline and CLI. The environment is found from `OMSYS_GMSH_PYTHON`, then the checkout's `.pixi/envs/gmsh`, then the current interpreter (still a separate process).
- **Geometry:**
  - built-in rectangles and boxes go through the OpenCASCADE kernel;
  - STEP files are imported into OpenCASCADE;
  - `.geo` files are opened as Gmsh scripts;
  - an existing mesh file is read and written again, without new meshing.

  File paths are relative to the case file. `SICase` gains the optional `source_directory` for this; under [0051](0051-backend-contract-v1.md), adding an optional field needs no new contract version.
- **Named regions** come from three places, in this order; a later name replaces an earlier one:
  1. **Physical groups of a file.** A group of the top dimension is a domain, one dimension lower a boundary; other groups are ignored.
  2. **Built-in names of a shape:** `domain`, and `xmin` to `zmax`. These are found by bounding box, with a tolerance above OpenCASCADE's padding of bounding boxes.
  3. **The `regions` section:**
     - a physical group, by name;
     - entity tags;
     - a box, selecting entities lying entirely inside it;
     - a plane, selecting entities whose vertices all lie in it.
- **Physical groups are rebuilt.** Every named region becomes one physical group, with tags numbered 1, 2, ... in name order, unique across dimensions. Groups and names from the file are removed first. Only elements in a physical group are written, in Gmsh `.msh` 4.1.
- **References are checked here.** A physics region or a boundary that is not a named region gives `reference.unknown_region`, with the known names as alternatives. One of the wrong kind gives `reference.wrong_region_kind`. Both point to where the name is used. This completes the check validation cannot do for files ([0050](0050-validation-errors.md)).
- **Mesh problems get `mesh.*` codes:**
  - `mesh.file_not_found`, a missing file;
  - `mesh.no_domain`, a geometry with no surface or volume;
  - `mesh.empty_shape`, a shape with no extent;
  - `mesh.empty_selection`, a box or plane that selects nothing;
  - `mesh.unknown_tag`, unknown entity tags.

  The mesher then returns no mesh.
- **Size and order:** `mesh.size` sets Gmsh's largest element size, with size from curvature turned off. The points of a shape or STEP file get the same size, since Gmsh would otherwise give them sizes of its own that cap the element size; a `.geo` file keeps the point sizes it sets, and its other points get `mesh.size` too ([0106](0106-mesh-studies.md)). `order: 2` raises the elements to second order after meshing.

## Alternatives rejected

- **Gmsh in the main environment, called in-process.** It would load GPL code into the Apache-2.0 process, which [0033](0033-gmsh-out-of-process.md) rules out.
- **Keeping the file's own physical-group tags.** Tags from files and from `regions` could clash; renumbering gives each name one tag.

## Consequences

- Development and CI install two environments: `pixi install -e gmsh`.
- Mesher tests run in CI; locally they are skipped when the `gmsh` environment is missing.
- A plane selection of a curved face whose vertices all lie in the plane would select it. Such faces are rare; a stricter test can come when needed.
