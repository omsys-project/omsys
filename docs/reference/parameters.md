# Parameters

A case file can name values once, under `parameters`, and use them as `${name}` placeholders ([ADR 0063](../adr/0063-parameters-and-placeholders.md)):

```yaml
schema: omsys/v0.1
parameters:
  side: 10 cm
  size: 5 mm
  t_wall: 100 degC
problem: {kind: field}
geometry:
  shape: rectangle
  min: [0, 0]
  max: ["${side}", "${side}"]
mesh:
  generator: gmsh
  size: ${size}
materials:
  steel: {conductivity: 45 W/(m*K)}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
    boundary_conditions:
      - { boundary: xmin, type: temperature, value: "${t_wall}" }
```

## Rules

- **Parameters:** a parameter's name follows the rule for region and material names. Its value is a number or a string, such as a quantity with its unit. It holds no placeholder.
- **Whole values:** a placeholder is a string that is exactly `${name}`. It is replaced by the parameter's whole value, with its type: a number stays a number, and `5 mm` stays a quantity with its unit.
- **Where a quantity goes:** sizes, coordinates, material properties, boundary and initial values, and times. Not in ranks, element orders, tolerances, iteration counts, tags, names, file paths, `backend_options` or expressions.
- **Quoting:** quote a placeholder inside `{ }` or `[ ]`, where YAML would read the braces as a mapping: `["${side}", "${side}"]`.
- **When it happens:** placeholders are replaced after the file as written passes the schema, and before anything else is checked. Units, dimensions and every other rule apply to the resolved values, and an issue at a replaced value names its parameter.
- **What the rest of omsys sees:** the SI case, the backends, the values in [`run.json`](run-record.md) and the case hash see only resolved values: a parameterised case hashes like its literal twin. The run directory keeps the case file as written.

## Several values

[`omsys sweep`](cli.md#sweeps) solves the case for several values of its parameters, [`omsys uncertainty`](cli.md#uncertainty) for samples of their distributions, and [`omsys optimise`](cli.md#optimisation) searches for their best values.

## Errors

| Code | When |
|---|---|
| `parameter.undefined` | A placeholder names no parameter; the defined names are the alternatives |
| `parameter.misplaced` | A placeholder is part of a longer string, stands where no quantity goes, is unquoted inside `{ }` or `[ ]`, or is in a parameter's value |
| `parameter.unused` | A parameter is defined but not used (a warning) |

See [error codes](errors.md).
