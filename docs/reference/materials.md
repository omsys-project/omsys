# Materials

A material is a map from property names to quantities. Which properties a physics needs, and their dimensions, come from the [physics catalog](catalog/index.md). A material is written inline in the case, or read from a file ([ADR 0023](../adr/0023-materials.md), [ADR 0064](../adr/0064-material-files.md)).

## Inline

```yaml
materials:
  steel:
    conductivity: 45 W/(m*K)
```

### Properties that vary

A property is a constant, a formula or a table ([ADR 0110](../adr/0110-varying-material-properties.md)):

```yaml
materials:
  graded: { youngs_modulus: { expression: "200 - 500*x", unit: GPa }, poisson_ratio: 0.3 }
  alloy:
    conductivity: { expression: "45 - 0.03*T", unit: W/(m*K), temperature_unit: degC }
  steel:
    conductivity:
      table:
        - [20 degC, 52 W/(m*K)]
        - [400 degC, 42 W/(m*K)]
        - [800 degC, 27 W/(m*K)]
```

- **A formula** is an [expression](expressions.md) in `x`, `y`, `z` in metres, and in the temperature `T`. One with `T` must say which unit `T` has, in `temperature_unit`.
- **A table** is linear between its rows. Nothing is taken beyond its ends: a solution that leaves it stops the run with `backend.outside_table`.
- **What may vary:** `conductivity` and `specific_heat` with the position and the temperature; `density`, `youngs_modulus`, `poisson_ratio` and `thermal_expansion` with the position. The [catalog](catalog/index.md) lists it for each physics. A time `t` is never allowed.
- **Who solves it:** FEniCSx and MFEM take properties that vary with the position, and FEniCSx those that vary with the temperature. Any other backend refuses with `backend.unsupported_property`.
- **A property of the temperature makes the problem nonlinear.** `solver.nonlinear` then sets when Newton's iteration stops.

### Several materials in one physics

A solid may have several domains, each with its material ([ADR 0111](../adr/0111-several-domains-in-one-physics.md)). `materials` then takes the place of `region` and `material`:

```yaml
mesh: { generator: gmsh, size: 20 mm, leave_out: [air] }
physics:
  wall:
    type: heat_transfer
    materials: { brick: masonry, insulation: foam }
```

- **The contact is perfect:** the temperature and the heat flux, or the displacement and the traction, are continuous from one domain to the next.
- **The domains must share the boundary between them.** Parts of a CAD file that only touch are refused with `mesh.domains_not_joined`; join them in the geometry first.
- **Every domain of the geometry is solved on or left out on purpose,** with `mesh.leave_out`.
- **A stress is averaged at an interface,** and the run warns of it with `backend.stress_smoothed`. Read it a few elements away.
- **Who solves it:** FEniCSx and MFEM, for heat conduction and linear elasticity.

### Optional properties

`linear_elasticity` takes an optional `thermal_expansion`, such as `12e-6 1/K`, for a body whose `temperature` the case gives ([ADR 0108](../adr/0108-thermal-expansion.md)). Without a `temperature` it changes nothing.

A material may also say how far its model holds: `yield_strength` for `linear_elasticity`, and `lowest_temperature` and `highest_temperature`, the range its properties are given for, for heat. They do not change the solve. omsys compares the results with them and warns when they are passed ([ADR 0105](../adr/0105-checking-the-models-assumptions.md)).

## From a file

```yaml
materials:
  steel: { $ref: lib/steel.yaml }
```

```yaml
# lib/steel.yaml, beside the case file
conductivity: 45 W/(m*K)
```

### The reference

- **Path:** relative to the case file; it may also be absolute or go up with `..`, to any file you can read ([ADR 0065](../adr/0065-trusted-input-files-and-whole-run-limits.md)). The file ends in `.yaml`, `.yml` or `.json`. It is read as data, never run, and its values are written to the run record.
- **Local only:** never a URL, and no `#` fragment.
- **Nothing beside `$ref`:** `{ $ref: lib/steel.yaml, density: 7850 kg/m^3 }` is refused. Properties are not merged.
- **No placeholder:** a `${name}` cannot name the file ([parameters](parameters.md)).

### The file

The file holds what an inline material holds, and nothing else:

- **No `$ref` of its own:** a file never refers to another file, so there are no chains or loops.
- **No placeholders:** the case's parameters do not reach material files, so one file always means one material. A material that varies with the case is written inline.
- **Extra properties are fine:** a file may hold properties the case's physics does not use, such as `density` for a steady case, so one file can serve many cases.

The file is read when the case is checked, after its placeholders are replaced. Everything after that sees the material in place:

- **The SI case and its hash:** the same as for the inline twin.
- **Value pointers:** the values in `omsys check` and `run.json` point into the resolved case, such as `/materials/steel/conductivity`.
- **The run record:** each file read is listed under `case.inputs`, with the SHA-256 of the bytes read ([run record](run-record.md)).

## Issues

| Code | When |
|---|---|
| `material.file_not_found` | The file does not exist, is a folder, or cannot be read. Also when the case was checked as text, with no folder to find the file in |
| `material.invalid_file` | The file is not valid YAML or JSON, is not a map of properties, or holds a `$ref` or a placeholder |

Issues about the file's properties keep their usual codes, such as `units.wrong_dimension`. They point at the case's `$ref` and name the property and the file:

```console
$ omsys check material_file_wrong_dimension.yaml
error: units.wrong_dimension /materials/steel/$ref: 'kg' is not a unit of thermal conductivity (expected e.g. 'W/(m*K)') (at /conductivity in the material file ../materials/wrong_dimension.yaml)
```

Issues that a backend raises later about such a property point at the `$ref` in the same way.
