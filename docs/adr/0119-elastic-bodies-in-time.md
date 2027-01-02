# 0119. Elastic bodies in time

- Status: Accepted
- Date: 2027-01-02
- Amends: [0066](0066-linear-elasticity.md) (static only), [0077](0077-checks-after-the-solve.md) (the force balance), [0080](0080-solver-choices-and-retries.md) (the choice of a time scheme)

## Context

`linear_elasticity` was static, so vibration and impact could not be solved ([#140](https://github.com/omsys-project/omsys/issues/140)). [0066](0066-linear-elasticity.md) left it for later, with a `density` and an initial state.

## Decision

- **With `solver.time`, an elastic body moves:** $\rho\,\ddot{\mathbf u} - \nabla\cdot\sigma(\mathbf u) = \mathbf f$. It needs the material's `density`, and `initial_displacement` and `initial_velocity`, which have no default. Loads, prescribed displacements and the temperature may vary with `t`.
- **The three time schemes of the case file apply to displacement and velocity alike.** omsys chooses Crank-Nicolson for a hyperbolic problem when the case names none. It is of order 2 and takes no energy from a wave. For this problem it is the same as Newmark's method with $\beta = 1/4$, $\gamma = 1/2$. `bdf2` and `implicit_euler` damp fast vibrations, which helps after an impact and is wrong for a vibration that should last.
- **The body starts where its conditions hold.** An initial displacement away from a displacement condition is `backend.start_conflict`: the body would jump, with forces that grow without limit as the step shrinks. A velocity may differ, as in an impact: on a held boundary the condition's own velocity holds from the start.
- **No boundary has to hold the body,** since its inertia does. The check of the supports applies to steady runs only.
- **The results are the steady ones and `velocity`,** each at every time step.
- **The force balance has an inertia term,** the mass times the acceleration over the last step by the scheme's own formula. The assumptions of small displacement, small strain and no yielding are judged over every step.
- **A temperature taken from another block is refused in time** with `model.unsupported_analysis`. MFEM refuses a run in time, as for heat.

## Alternatives rejected

- **A default of rest for the initial state.** A forgotten initial velocity would give a plausible wrong answer.
- **Newmark's method with its own parameters in the case.** They mean nothing for the other physics, and the three schemes cover no damping and damping.
- **Explicit time steps.** They suit short, violent events, but need a limit on the step that depends on the smallest element.

## Verification

| Benchmark | What it shows |
|---|---|
| stretching block, one for each scheme | the order in time, with no error in space |
| free vibration of a bar | the speed of a wave and the order in space, with the scheme omsys chooses |

## Consequences

- Nothing damps the motion but the time scheme. Material damping can be added as a property.
- The stress is computed at every step, which takes about as long as the solve.
