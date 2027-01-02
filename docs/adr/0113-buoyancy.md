# 0113. Buoyancy in a flow that carries heat

- Status: Accepted
- Date: 2027-01-02
- Amends: [0093](0093-thermal-flow.md) (the temperature did not act on the flow), [0105](0105-checking-the-models-assumptions.md) (one more assumption checked)

## Context

In `thermal_flow` the temperature was carried by the flow and did not act on it, so natural convection could not be solved ([#138](https://github.com/omsys-project/omsys/issues/138)). [0093](0093-thermal-flow.md) left buoyancy to a benchmark that depends on it.

## Decision

```yaml
materials:
  air: { ..., volumetric_expansion: 3.4e-3 1/K }
physics:
  room:
    type: thermal_flow
    gravity: { y: -9.81 m/s^2 }
    reference_temperature: 20 degC
```

- **The Boussinesq approximation.** The density is constant but for the fluid's weight, which adds the force −ρ β (T − T_ref) g to the momentum equation.
- **It is an optional feature, `buoyancy`.** `gravity` turns it on, and then `reference_temperature` and the material's `volumetric_expansion` are needed. Without `gravity` the temperature does not act on the flow, as before. Nothing is taken as a default: not 9.81, not a direction, not a reference temperature.
- **`gravity` is a constant vector,** so it may be at an angle to the axes.
- **`volumetric_expansion` is its own property.** `thermal_expansion` is the linear coefficient of a solid, a third of the volumetric one. One name for both would invite an error of a factor of 3. It may be negative, as for water below 4 °C.
- **The pressure leaves out the weight of the fluid at rest at T_ref,** ρ g·x. Prescribed pressures are meant that way too, so `0 Pa` on an open side says that the fluid outside is at rest at T_ref.
- **The approximation is checked after the run:** `assumption.small_density_change` warns where β |T − T_ref| is above 0.1, the limit Gray and Giorgini (1976) give for errors of up to 10 %. It is checked with `gravity` only.
- **On OpenFOAM,** `buoyantBoussinesqPimpleFoam` is given the gravity. Its own pressure leaves out the weight at the local temperature instead, so the backend converts it at the open boundaries and in the results. Walls then have the condition `fixedFluxPressure`.

## Alternatives rejected

- **The whole pressure in the results.** The weight of the fluid would hide the small differences that drive the flow.
- **The ideal gas law.** It needs a compressible model and a pressure level, and covers gases only.

## Verification

| Benchmark | What it shows |
|---|---|
| warm and cold plate | the force along and across the plates, with gravity at an angle, and the order in space |
| warm riser | an open boundary where the fluid is not at the reference temperature |
| de Vahl Davis' cavity at Ra = 10⁴ | the flow and the heat acting on each other, against published velocities |

## Consequences

- A steady natural convection is still reached by running in time ([0093](0093-thermal-flow.md)).
