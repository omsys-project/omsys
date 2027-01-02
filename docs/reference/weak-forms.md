# Weak forms

When no physics of the [catalog](catalog/index.md) states the equation you need, a block of type [`weak_form`](catalog/weak_form.md) can state it itself ([ADR 0129](../adr/0129-weak-forms.md)). Use a named physics where there is one: omsys knows what it assumes and conserves, and checks both.

This wall conducts heat and radiates on its right side, which `heat_transfer` cannot do:

```yaml
physics:
  wall:
    type: weak_form
    region: domain
    quantity: temperature
    coefficients:
      k: 20 W/(m*K)
      emissivity: 0.8
      sigma: 5.670374419e-8 W/(m^2*K^4)
      u_sky: 300 K
    integrals:
      - {over: domain, integrand: "k*dot(grad(u), grad(v))"}
      - {over: xmax, integrand: "emissivity*sigma*(u^4 - u_sky^4)*v"}
    initial_guess: 400 K
    boundary_conditions:
      - {boundary: xmin, type: value, value: 500 K}
```

The sum of the integrals is zero for every test function `v`. `u` is the unknown, a scalar; `quantity` says what it is and so its unit. The result field is called `solution`.

## What an integrand may hold

The [grammar of expressions](expressions.md#grammar), without `t`, and:

| Written | Is |
|---|---|
| `u`, `v` | The unknown and the test function |
| `grad(u)`, `grad(v)` | Their gradients, which are vectors |
| `dot(a, b)` | The product of two vectors |
| `vector(a, b)`, `vector(a, b, c)` | A vector from its components, as many as the mesh has dimensions |
| `n` | The outward unit normal, in an integral over a boundary |
| a name in `coefficients` | A constant with its own unit |

`x`, `y` and `z` are lengths, so a function such as `sin` needs them divided by one: `sin(pi*x/L)`. A number without a unit has no dimension. Give temperatures among the coefficients in K.

## What omsys checks

- Every term has `v` or `grad(v)` once, and the integrand is a scalar.
- What is added up has the same dimension, and the integrals over the domain and over boundaries fit together.
- `u` is in an integral over the domain, and not only through its gradient unless a `value` condition holds it somewhere.
- After a direct solve, that the system had a single solution.

It does not check that the form is the equation you meant: a wrong sign can pass. `omsys dry-run` says the form back with its values. There is no balance check either, and the run's record says so.

## Conditions

`value` prescribes `u` on a boundary. Everything else is an integral over that boundary. For conduction, `k*dot(grad(u), grad(v))`, a flux `q` into the body is `-q*v`, and convection is `h*(u - u_air)*v`. A boundary with neither is insulated there.

## Solving it

omsys sees from the form whether it is linear in `u`. If it is not, Newton's iteration solves it from `initial_guess`, 0 by default, with the settings of `solver.nonlinear`. A form that is not linear may have several solutions, and which one is found depends on the guess.

FEniCSx solves weak forms. Other backends refuse them.
