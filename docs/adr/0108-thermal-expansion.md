# 0108. Thermal expansion in `linear_elasticity`, and optional parts of a physics

- Status: Accepted
- Date: 2027-01-02
- Amends: [0066](0066-linear-elasticity.md) (the equation), [0008](0008-capability-manifests-fail-fast.md) and [0067](0067-capability-manifest-platforms-and-characters.md) (the manifest gains `features`), [0049](0049-unit-conversion-rules.md) (units that start with `1/`)

## Context

A part that is heated unevenly, or held while it is heated, has stress without any load. `linear_elasticity` had no thermal strain, so the case could not be written ([#162](https://github.com/omsys-project/omsys/issues/162)).

## Decision

```yaml
materials:
  steel: { youngs_modulus: 200 GPa, poisson_ratio: 0.3, thermal_expansion: 12e-6 1/K }
physics:
  wall:
    type: linear_elasticity
    temperature: { expression: "20 + 100*x", unit: degC }   # or one value
    reference_temperature: 20 degC
```

- **The stress is that of the strain less the expansion:** σ = λ tr(ε) I + 2μ ε − (3λ + 2μ) α (T − T_ref) I. In plane stress the thickness expands freely, so the last factor is multiplied by 2μ / (λ + 2μ); in plane strain it is held, and σzz = ν(σxx + σyy) − E α (T − T_ref).
- **`temperature` is a value or an expression** in x, y and z. **`reference_temperature` has no default:** a body whose temperature is given and whose stress-free temperature is not would silently get a guess. Each of the two without the other is an error, as is a material without `thermal_expansion`.
- **The catalog entry lists `features`,** optional parts of a physics: the input that uses the part, and what else it needs. A backend's manifest names those it solves. A case that uses another is refused with `backend.unsupported_feature`, so a backend written before never drops a term silently.
- **FEniCSx and MFEM solve it,** with the temperature taken at the quadrature points.
- **The assumption `small_strain` counts the expansion** ([0105](0105-checking-the-models-assumptions.md)): the strain from the stress plus α (T − T_ref).
- **A unit may start with `1/`,** as in `12e-6 1/K`, which is how the coefficient is written in handbooks. A space goes before it.

## Alternatives rejected

- **A temperature difference in place of two temperatures.** The temperature is what is known, and what another solve gives.
- **A physics of its own, `thermoelasticity`.** It would repeat all of `linear_elasticity`, and its checks, for one term.
- **A new contract version.** The new list is optional and empty by default, and an old backend is refused rather than misread.

## Consequences

- The temperature of a `heat_transfer` block in the same case cannot be used yet; that needs one result passed on through the volume.
- `thermal_expansion` is one number: the mean coefficient between the reference and the temperature, for an isotropic material.
- The force balance is unchanged: the expansion adds no outer force.
