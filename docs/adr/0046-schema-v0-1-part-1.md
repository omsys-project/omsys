# 0046. Schema `omsys/v0.1`, part 1: top level, geometry, mesh, regions, materials, resources

- Status: Accepted
- Date: 2026-12-13
- Amends: [0024](0024-geometry.md) (an existing mesh is given under `mesh`, not `geometry`)
- Refined by: [0063](0063-parameters-and-placeholders.md), [0064](0064-material-files.md), [0081](0081-stopping-engines-and-malformed-input.md)

## Context

[0005](0005-yaml-and-json-schema.md) makes a published JSON Schema the single source of truth for case files. Earlier ADRs fix what the schema must be able to say ([0009](0009-mpi-from-first-release.md), [0013](0013-units.md), [0014](0014-neutral-formats-and-run-record.md), [0023](0023-materials.md), [0024](0024-geometry.md), [0025](0025-deferred-features.md), [0035](0035-problem-kinds.md)), but not its concrete shape. This ADR fixes the shape of the parts needed before physics can be added (milestone task M1-1). The `heat_transfer` catalog entry and the `physics` section follow in a separate ADR (M1-2).

## Decision

### File and identity

- The schema is JSON Schema draft 2020-12, shipped inside the Python package at `omsys/model/schemas/omsys-v0.1.schema.json`, so it can be served by `omsys schema` and the MCP server.
- `$id`: `https://omsys-project.github.io/omsys/schemas/omsys-v0.1.schema.json`.
- `omsys/v0.1` stays open for additions (physics, solver settings) until the first release that reads it ships. After that, any change needs a new schema version.
- Every object sets `additionalProperties: false`. Unknown keys are errors, never ignored ([0008](0008-capability-manifests-fail-fast.md)). Until M1-2 lands, `physics` is therefore rejected.

### Top level

```yaml
schema: omsys/v0.1        # required, constant
problem:
  kind: field             # required; only `field` in v0.1
geometry: ...             # required when the mesh is generated
mesh: ...                 # required
regions: ...              # optional
materials: ...            # optional
resources: ...            # optional
```

`problem.kind` accepts only `field`. `dynamic_system`, `algebraic` and `optimisation` are reserved names ([0035](0035-problem-kinds.md)) and are listed in the schema's description, not its enum, so a file using them is rejected.

### Quantities

One shared definition, `$defs/quantity`, accepts:

- a number, meaning SI;
- a string of a number followed by a unit, e.g. `"2 mm"`, `"2mm"`, `"20 degC"`. The unit must not start with a digit, sign or point, so a string without a unit (`"45"`, `"1e5"`) is rejected; write `"5 /s"` or `"5 s^-1"`, not `"5 1/s"`;
- an object `{value: <number>, unit: <string>}`.

Each property that holds a quantity carries an annotation `x-omsys-dimension` naming its expected dimension (`length`, `temperature`, `temperature_difference`, `thermal_conductivity`, ...). The schema only checks the form; dimension checks and conversion to SI are done by the units module with pint (M1-4). Absolute temperature and temperature difference are distinct dimensions ([0013](0013-units.md)).

Case files are read with YAML 1.2 number rules, as in JSON: `210e9` is a number. (PyYAML follows YAML 1.1 and would read it as the string `"210e9"`.) The schema's regular expressions use only syntax shared by ECMA-262 and Python, so any JSON Schema validator can check a case file ([0005](0005-yaml-and-json-schema.md)).

### Geometry

What Gmsh meshes. Exactly one of:

- **file:** `{file: <path>}`, a `.step`/`.stp` or `.geo` file (extension in any case).
- **built-in shape:** `{shape: rectangle, min: [x, y], max: [x, y]}` or `{shape: box, min: [x, y, z], max: [x, y, z]}`, with coordinates as length quantities.

Cylinders, boolean operations and spline (NURBS) geometry are reserved for later versions ([0024](0024-geometry.md)); the `shape` discriminator leaves room for them.

### Mesh

`mesh` is required and is exactly one of:

```yaml
mesh:                    # generate a mesh from `geometry`
  generator: gmsh        # only gmsh in v0.1
  size: 2 mm             # target element size, a length
  order: 1               # element order, 1 or 2; default 1
```

```yaml
mesh:                    # use an existing mesh; no `geometry`
  file: plate.msh        # Gmsh .msh, or any format meshio reads
```

`geometry` must be present with a generated mesh and absent with a mesh file. Rules that relate two parts of a file, like this one or "a referenced region exists", cannot be stated cleanly in JSON Schema; the validator checks them after the schema, with the same coded errors and JSON pointers (M1-5).

### Named regions

Boundary conditions, materials and coupling refer to regions by name, never by node or element ID ([0014](0014-neutral-formats-and-run-record.md)). Names come from:

- **built-in shapes**, which name their parts automatically: the domain is `domain`; the boundaries are `xmin`, `xmax`, `ymin`, `ymax` (and `zmin`, `zmax` for a box);
- **physical groups** in a mesh or `.geo` file, used by their names;
- the **`regions`** section, which defines further names:

```yaml
regions:
  hot_wall:
    dim: boundary                         # boundary or domain
    select: { physical_group: wall_a }    # or { tags: [3, 4] },
                                          # or { box: { min: [...], max: [...] } },
                                          # or { plane: { point: [...], normal: [...] } }
```

Region names match `^[A-Za-z_][A-Za-z0-9_]*$`.

### Materials

```yaml
materials:
  steel:
    conductivity: 45 W/(m*K)
    density: 7850 kg/m^3
```

In v0.1 part 1, a material is defined inline as a map from property name to a constant quantity. Which properties are required, and their dimensions, come from the physics catalog (M1-2). Reuse from files with `{$ref: path}`, tables and expressions ([0023](0023-materials.md)) are later additions; `$ref` comes with the case-file loader that resolves it. Materials are assigned to regions by the physics section.

### Resources

```yaml
resources:
  ranks: 4      # MPI ranks, integer >= 1, default 1
  gpu: false    # default false
```

Partitioning preferences ([0009](0009-mpi-from-first-release.md)) are added when a backend can use them. Limits on what a run may request are user configuration, not part of the case file ([0028](0028-resource-limits-and-no-command-execution.md)).

### Deferred

- **`${name}` placeholders and `parameters`** ([0025](0025-deferred-features.md) asks for them from the start). They are left out of part 1 and added as their own task before the first release reads `omsys/v0.1`, so the schema version that ships has them. Added by [0063](0063-parameters-and-placeholders.md).
- **Material files by `$ref`**, tables and expressions (see above). Material files are added by [0064](0064-material-files.md); tables and expressions stay deferred.

## Alternatives rejected

- **Ignoring unknown keys.** A typo would silently drop a setting.
- **Listing the reserved problem kinds in the enum.** The file would validate and fail later; rejecting it at validation is clearer.
- **A dimension check inside JSON Schema** (for example a regular expression per unit). Units cannot be checked that way; pint does it.

## Consequences

- The schema is a package data file; tests validate example case files against it, both valid ones and invalid ones that each break exactly one rule.
- Python classes are generated from this file (M1-3), so the constructs used are ones datamodel-code-generator maps to Pydantic v2: `oneOf` of alternatives told apart by a `const` discriminator or by their required keys, no `if`/`then`/`else`. A trial generation gave one class per definition and union types for each `oneOf`.
- With a generated mesh and no `geometry`, a file passes the schema; the validator rejects it (M1-5).
