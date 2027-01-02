# 0047. Physics section and the `heat_transfer` catalog entry

- Status: Accepted
- Date: 2026-12-13
- Amended by: [0105](0105-checking-the-models-assumptions.md) (assumptions checked in the results)
- Refined by: [0056](0056-expression-parser-and-tree.md) (expression parser and tree)

## Context

[0011](0011-physics-catalog.md) makes physics named catalog entries that are part of the schema, each declaring its fields, parameters, boundary condition types and coupling fields. [0036](0036-mathematical-characterisation.md) adds a mathematical character to each entry, and [0039](0039-run-report-and-diagnostics.md) needs the equations and assumptions for the run report. [0046](0046-schema-v0-1-part-1.md) fixed the rest of the `omsys/v0.1` schema and left `physics` out. The first milestone's acceptance case is a manufactured solution for heat conduction, which needs a source term and boundary values that vary in space. This ADR adds the `physics` section, the first catalog entry and expressions (milestone task M1-2).

## Decision

### One source: the schema

The catalog lives in the schema ([0005](0005-yaml-and-json-schema.md) keeps the schema the single source of truth). Each catalog entry is a definition in the schema's `$defs`, named after the entry, that:

- states the shape of a physics block in the usual JSON Schema keywords, and
- carries the entry's catalog data in an annotation, `x-omsys-catalog`: summary, governing equation, assumptions, result fields, material properties, boundary condition types, coupling fields and mathematical character.

The catalog documentation pages are rendered from the schema by a function in `omsys.model`, so the same text can be served by `omsys catalog` and the MCP server. The rendered pages are committed under `docs/reference/catalog/`, and a test fails if they differ from a fresh rendering.

Dimension names used in `x-omsys-dimension` and in the catalog come from one closed list in `omsys.model`, which the units module (M1-4) maps to pint dimensions. A test checks every name the schema uses is on the list.

### Physics section

`physics` is required. It maps a name of your choice to one physics block, selected by `type`:

```yaml
physics:
  plate:
    type: heat_transfer
    region: domain                 # a domain region
    material: steel
    source: 1e4 W/m^3              # optional; default 0
    initial_temperature: 20 degC   # used by transient runs
    boundary_conditions:
      - { boundary: xmin, type: temperature, value: 100 degC }
      - { boundary: xmax, type: heat_flux, value: 500 W/m^2 }
      - { boundary: ymax, type: convection, coefficient: 10 W/(m^2*K), ambient: 20 degC }
```

In `omsys/v0.1` the section holds exactly one physics block. Several blocks come with coupling (milestone M5).

### The `heat_transfer` entry

Heat conduction in a solid, for the temperature `T`:

```text
ρ c_p ∂T/∂t − ∇·(k ∇T) = Q
```

- **Material properties:** `conductivity` `k` (always), `density` `ρ` and `specific_heat` `c_p` (transient runs only).
- **Parameters:** `source` `Q`, a volumetric heat source; `initial_temperature` `T₀` for transient runs.
- **Boundary conditions:**
  - `temperature`: `T = value`;
  - `heat_flux`: heat flowing **into** the domain per unit area, `k ∇T·n = value`, with `n` the outward normal;
  - `convection`: `−k ∇T·n = h (T − T∞)` with `coefficient` `h` and `ambient` `T∞`.
  - Boundaries with no condition are insulated (zero heat flux).
- **Result fields:** `temperature` (scalar) and `heat_flux` (vector, `−k ∇T`).
- **Coupling fields:** `temperature` and `heat_flux`.
- **Mathematical character:** linear, symmetric; steady runs are elliptic and positive definite when at least one boundary has a `temperature` or `convection` condition (positive semi-definite, and singular, otherwise); transient runs are parabolic.

Whether a run is steady or transient follows from the time settings of the `solver` section ([0022](0022-solver-settings.md), issue #63): with no time settings it is steady. Computing the character of a whole model ([0036](0036-mathematical-characterisation.md)) from these declarations is done by the pipeline and recorded in `run.json` (M1-11).

### Expressions

`source`, `initial_temperature` and the `value` and `ambient` of boundary conditions take either a quantity ([0046](0046-schema-v0-1-part-1.md)) or an expression:

```yaml
source: { expression: "2*pi^2*sin(pi*x)*sin(pi*y)", unit: W/m^3 }
```

- An expression is a formula in the coordinates `x`, `y`, `z` (metres) and time `t` (seconds). `unit` is the unit of the result; without it, the result is SI.
- The grammar is fixed and small: numbers, the names above and `pi`, the operators `+ - * / ^` and parentheses, and the functions `sin cos tan asin acos atan sinh cosh tanh exp log sqrt abs`.
- Expressions are **data**. omsys parses them into a tree with its own parser and hands that tree to backends; an expression is never passed to `eval` or to an engine as source code ([0028](0028-resource-limits-and-no-command-execution.md)). Each backend translates the tree into its own form, so expressions work for FEM and FVM engines alike.
- The schema checks the character set only; it cannot reject a string such as `os.system(x)`. The parser checks the grammar and names, and produces the tree (issue #64).
- Material properties and the convection `coefficient` stay constants in v0.1; property tables and expressions in temperature follow [0023](0023-materials.md) later, and make the problem nonlinear.

### Rules checked after the schema

These relate parts of a file, and the validator checks them with coded errors and JSON pointers (M1-5, issue #13): referenced regions and materials exist; `region` is a domain region and each `boundary` a boundary region; the material has every property the physics needs; a material property that no physics using the material knows is an error, which catches typos; expressions parse (issue #64).

## Alternatives rejected

- **A separate catalog file from which the schema is generated.** It would make the catalog, not the schema, the source of truth, against [0005](0005-yaml-and-json-schema.md).
- **Expressions as Python or UFL source.** They would have to be evaluated, which case files must never cause ([0028](0028-resource-limits-and-no-command-execution.md)), and FVM engines cannot use UFL ([0011](0011-physics-catalog.md)).
- **Boundary values as constants only.** A manufactured solution, the first acceptance case, needs values that vary in space.

## Consequences

- `omsys/v0.1` is still open ([0046](0046-schema-v0-1-part-1.md)); adding `physics` needs no version bump.
- Adding a physics means adding a `$defs` entry with its `x-omsys-catalog` annotation, a branch of the `physics` block's `oneOf`, its rendered documentation page, at least one backend mapping and benchmarks.
- Backend adapters receive expressions as parsed trees and must translate or reject them; support for expressions is declared in the capability manifest ([0008](0008-capability-manifests-fail-fast.md)).
