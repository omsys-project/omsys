# `weak_form`

<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->

An equation of the user's own for one scalar unknown, stated as a weak form.

## Equation

```text
Σ ∫ f(u, ∇u, v, ∇v, x) = 0 for every test function v
```

## Assumptions

- One scalar unknown u on one domain region, at rest: no time term.
- The form is the whole statement: omsys checks its units and its shape, not whether it describes the problem meant.
- The form has one solution, which omsys cannot tell in general.

## Example

```yaml
physics:
  body:
    type: weak_form
    region: domain
    quantity: temperature
    coefficients: {k: 45 W/(m*K), h: 10 W/(m^2*K), u_air: 293.15 K}
    integrals:
    - {over: domain, integrand: 'k*dot(grad(u), grad(v))'}
    - {over: xmax, integrand: h*(u - u_air)*v}
    boundary_conditions:
    - {boundary: xmin, type: value, value: 100 degC}
```

## Material properties

| Property | Symbol | SI unit | Needed for | Allowed values | May vary with |
|---|---|---|---|---|---|

## Boundary conditions

| `type` | Condition | Description |
|---|---|---|
| `value` | `u = value` | Prescribed value of the unknown (Dirichlet). The test function is zero there. |

## Result fields

| Field | Symbol | Rank | SI unit | Description |
|---|---|---|---|---|
| `solution` | u | scalar | that of `quantity` | The unknown. |

## Coupling fields



## Mathematical character

| Run | Type | Linearity | Symmetric | Definiteness | Notes |
|---|---|---|---|---|---|
| steady | unclassified | linear | no | unknown | Omsys finds from the form whether it is linear in u. It does not classify the equation. |
