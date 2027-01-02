# 0129. An equation of the user's own, as a weak form

- Status: Accepted
- Date: 2027-01-02
- Amends: [0011](0011-physics-catalog.md), [0036](0036-mathematical-characterisation.md), [0047](0047-physics-section-and-heat-transfer.md)

## Context

[0011](0011-physics-catalog.md) chose named physics first and raw weak forms later, as an optional capability that a backend declares ([#147](https://github.com/omsys-project/omsys/issues/147)). Without it, a problem that differs from the catalog by one term, such as a wall that radiates, cannot be stated at all. What is written there must be data, never code ([0028](0028-resource-limits-and-no-command-execution.md)), and omsys must still be able to say what is wrong with it.

## Decision

- **A catalog entry, `weak_form`**, with a page and examples like the others. It states an equation as a list of `integrals` whose sum is zero for every test function: each has `over`, the block's domain or a boundary, and an `integrand`.
- **One scalar unknown `u`, at rest, on one domain.** The result field is `solution`. `quantity` says what `u` is, by the name of a dimension, and so gives its unit and those of the conditions.
- **The grammar is that of expressions** ([0056](0056-expression-parser-and-tree.md)) with `u`, the test function `v`, `grad(u)`, `grad(v)`, `dot(a, b)`, `vector(a, b[, c])`, on a boundary its outward normal `n`, and the `coefficients` the block names. omsys parses it with its own parser; no part of it is run as code.
- **Coefficients carry units**, whatever they are. A unit with an offset, such as degC, is refused, since nothing says whether a temperature or a difference is meant.
- **The form is checked before anything runs**: each integrand is a scalar, with `v` or `grad(v)` once in every term; vectors have as many components as the mesh has dimensions; what is added up has one dimension, and the integrals over domain and boundary fit together; some integral over the domain has `u`; and something other than its gradient determines `u`. Each has a code, `weak_form.*`.
- **The only condition is `value`.** A flux, convection or radiation is an integral over a boundary. A boundary with neither has what the form implies there.
- **omsys finds whether the form is linear in `u`** from its structure, and the FEniCSx backend solves it once or with Newton's iteration, from `initial_guess`. The character's type is `unclassified`, a new value in the manifest: omsys does not say whether the equation is elliptic. The linear solver is direct by default, and an iterative one is GMRES, since a form need not be symmetric.
- **FEniCSx solves it**, with UFL built from the tree. MFEM and OpenFOAM refuse it through their manifests.
- **A system without a single solution ends with `backend.not_well_posed`**: when the direct solver cannot solve it, or leaves a relative residual above 1e-6.

## Alternatives considered

- **UFL text**, as FEniCSx takes it. It is Python, so reading it means running it, and it belongs to one engine.
- **Strong forms.** They read as textbooks write them, but the boundary terms would have to be derived, and a wrong sign there is hard to see. The weak form says everything that is solved.
- **Dimensionless coefficients only.** Simpler, but a missing factor or a wrong unit is the most likely mistake in a hand-written equation, and the dimensions find it.
- **Time and several unknowns.** Both are useful, and need initial values, schemes and a way to name more fields. They can be added without changing what is here.

## Consequences

- omsys checks units and shape, not meaning: a form with a wrong sign may pass every check. The problem statement of a run says the form back.
- There is no balance check, since omsys does not know what the equation conserves. The record says so, and names it among what was not checked.
- A nonlinear form may have several solutions. Newton's iteration finds one, which depends on `initial_guess`.
- Three benchmarks: the form of heat conduction with convection gives the same exact solution as the `heat_transfer` benchmark; a radiating wall, which is nonlinear, gives its exact solution; and transport with diffusion and decay converges at second order.
