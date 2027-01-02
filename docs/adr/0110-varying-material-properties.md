# 0110. Material properties that vary with the position or the temperature

- Status: Accepted
- Date: 2027-01-02
- Amends: [0023](0023-materials.md) (properties were constants), [0047](0047-physics-section-and-heat-transfer.md) and [0056](0056-expression-parser-and-tree.md) (the variable `T`), [0067](0067-capability-manifest-platforms-and-characters.md) (the manifest gains `properties`), [0057](0057-fenicsx-backend.md) and [0069](0069-fenicsx-linear-elasticity.md) (the equations)

## Context

Every material property was one number. The conductivity of steel falls by half between room temperature and 800 °C, and a graded or composite part has other properties at each place, so such cases could not be written ([#133](https://github.com/omsys-project/omsys/issues/133)).

## Decision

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

- **A property is a constant, a formula or a table.** A formula uses `x`, `y`, `z` and the temperature `T`, never the time `t`. A table holds rows of a temperature and a value, and is linear between them.
- **A formula with `T` must say in which unit `T` is,** with `temperature_unit`. 45 − 0.03 T is another material in kelvins than in degrees Celsius, and a default would be a silent guess. The core rewrites the formula, so backends always get `T` in kelvins.
- **The catalog says what each property may vary with,** in `varies_with`: the position and the temperature for `conductivity` and `specific_heat`; the position for `density`, `youngs_modulus`, `poisson_ratio` and `thermal_expansion`. Limits such as `yield_strength` stay constants. Anything else is refused with `material.unsupported_variation`. `density` does not take the temperature, as the mesh does not move and mass would not be conserved.
- **A property that depends on the temperature makes heat conduction nonlinear,** and the recorded character says so. Newton's iteration solves it, from the solution with the properties held at the middle of the temperatures of the conditions, or from the last time step. `solver.nonlinear` sets when it stops; the relative tolerance is 1e-10 and the limit 50 iterations when left out. The convergence record holds the number of iterations and the nonlinear residual ‖r‖ / ‖J u − r‖, with J the Jacobian and r the residual, which for a linear problem is the measure of [0076](0076-diagnostics-measured-alike.md).
- **In time, the specific heat is that of the new time,** and for Crank–Nicolson that of the middle of the step, which keeps the scheme's order.
- **Nothing is extrapolated.** While iterating, a table's end value holds beyond its ends. A solution outside the table is refused with `backend.outside_table`, and its results are not reported as a success.
- **The range is checked where the property is used.** A conductivity that is not above zero at a mesh node, at the temperature there, stops the run with `material.out_of_range`.
- **A manifest lists the `properties` its physics takes:** `constant`, `position`, `temperature`. Only `constant` when left out, so a backend written before refuses with `backend.unsupported_property` instead of misreading. FEniCSx takes all three for heat, and FEniCSx and MFEM the first two for both physics. OpenFOAM takes constants. In a coupled run a property may vary with the position only.
- **The checks follow.** The heat balance stores heat with the varying density and specific heat, its round-off uses the largest stiffness on the mesh, and `small_strain` takes Hooke's law at each node.

## Alternatives rejected

- **Extrapolating a table,** or holding its end values in the result. Both invent data the case does not have.
- **Smooth curves through a table's rows.** They overshoot, and the reader of the case cannot see it.
- **Fixed-point iteration in place of Newton's.** It needs more steps and stops converging where the property changes quickly.
- **A name such as `steel` in the formula's place,** from a library of materials. It is a separate matter, as are its sources.

## Consequences

- Elastic properties that depend on a temperature need the temperature field at hand, and come later if asked for.
- MFEM refuses a property that depends on the temperature until it has a nonlinear solve.
- The linear systems of Newton's iteration are not symmetric, so `method: iterative` uses GMRES for them.
