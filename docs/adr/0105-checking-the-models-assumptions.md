# 0105. Check the model's assumptions in the results

- Status: Accepted
- Date: 2027-01-02
- Amends: [0047](0047-physics-section-and-heat-transfer.md) (catalog entries gain `assumption_checks`), [0058](0058-run-directory-and-record.md) (`run.json` gains `assumptions`)
- Refines: [0011](0011-physics-catalog.md), [0077](0077-checks-after-the-solve.md)

## Context

A run can converge, balance and still be of a model that does not fit: displacements of the order of the body's size, or stresses far above yield, look plausible. The checks of [0077](0077-checks-after-the-solve.md) judge the solve. Nothing said that the model may be wrong ([#116](https://github.com/omsys-project/omsys/issues/116)).

## Decision

- **Each catalog entry lists `assumption_checks`:** the assumption, what is measured in the results, the limit or the material property that gives it, and the limit's source. They are evaluated after every solve.

| Physics | Check | Measured | Limit |
|---|---|---|---|
| `linear_elasticity` | `small_displacement` | range of the displacement over the body's size | 0.1 |
| `linear_elasticity` | `small_strain` | largest principal strain | 0.01 |
| `linear_elasticity` | `below_yield` | largest von Mises stress | the material's `yield_strength` |
| `heat_transfer`, `thermal_flow` | `below_highest_temperature`, `above_lowest_temperature` | extreme temperatures over every step written | the material's `highest_temperature`, `lowest_temperature` |

- **The two fixed limits** are where linear theory is about one per cent off. For a cantilever with a load at its tip, the theory of large deflections (K. E. Bisshopp and D. C. Drucker, Quarterly of Applied Mathematics 3 (1945) 272-275) gives 0.0990 of the length where the linear one gives 0.1. A bar stretched by 0.01 has a Green-Lagrange strain 0.5 % larger.
- **The displacement is taken as its range,** so a body that is only moved is not reported.
- **The strain comes from the stress** by Hooke's law, since backends write the stress.
- **The three material properties are optional** and may be in a material file ([0064](0064-material-files.md)). A material without one gets `not_evaluated` with the reason, and no warning.
- **A status is `holds`, `may_not_hold` or `not_evaluated`.** `may_not_hold` is a warning, `assumption.<check>`. The run still succeeds and its results stand.
- **They are apart from the checks of the solve,** as `assumptions` in `run.json`, the report, the result of `omsys run` and `omsys query … checks`. `passed` there is about the solve alone.

## Alternatives rejected

- **Failing the run.** The solve is right for the model asked for, and a stress above yield at a sharp corner is common in sound work.
- **Counting `not_evaluated` as not passed.** Most materials are given without a yield strength; every run would look unsure.

## Consequences

- The schema `omsys/v0.1` takes three more material properties. Cases written before stay valid.
- **Not seen:** a thin plate held at its edges stiffens once it bends by about its thickness, far below 0.1 of its size. The catalog's other assumptions have no check either: isotropy, static loads, laminar flow.
- A stress or strain at a sharp corner grows with a finer mesh, so it can pass any limit there.
