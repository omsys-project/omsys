# 0120. Output times and time steps that adapt

- Status: Accepted
- Date: 2027-01-02
- Amends: [0055](0055-solver-section.md) (fixed steps, all written), [0077](0077-checks-after-the-solve.md) (where the last steps are read)

## Context

Every run in time took steps of one length and wrote each of them, so long runs cost more time and disk space than they need ([#143](https://github.com/omsys-project/omsys/issues/143)).

## Decision

- **`solver.time.output` chooses what is written:** `every: 10 min` or `times: [1 s, 1 min, 1 h]`. The start and the end are always written. Results are never interpolated: with a fixed step, an output time between two steps is `model.invalid_output_time`, and adaptive steps stop at each.
- **`solver.time.adaptive` chooses each step from its error.** `tolerance` is the largest error of one step at any mesh node, in kelvin. `step` is the first step; `min_step` and `max_step` bound the others.
- **The error is estimated by step doubling.** Each step is taken whole and in two halves. For a scheme of order $p$, the difference over $2^p - 1$ estimates the error of the halves, which are kept. A step over the tolerance is taken again shorter. One that would have to be shorter than `min_step` ends the run with `backend.step_too_short`.
- **The tolerance is for one step.** The errors of the steps may add up, so the error at the end can be larger. The documentation says so.
- **The run record has every step,** with its length, its error and whether it was accepted, under `diagnostics.steps`.
- **The checks after the solve read the last steps from a file of their own,** since the energy and force balances need two or three steps in a row that the results may leave out. `diagnostics.last_steps` names it.
- **A backend says in its manifest what it offers,** in `time_stepping`. FEniCSx offers both for heat conduction and output times for elasticity. Anything else is `backend.unsupported_time_stepping`: OpenFOAM, and every coupled run, whose solvers meet at each step.
- **BDF2 cannot adapt** (`model.scheme_needs_equal_steps`): it needs the steps before it to be as long as the new one.

## Alternatives rejected

- **A tolerance relative to the solution.** At the start of a run nothing has changed yet, so a relative error demands needlessly short steps. And a temperature in kelvin is large next to the changes that matter.
- **An estimate from a lower-order scheme.** It costs less, but is an estimate of that scheme's error and needs a pair for every scheme.
- **Adaptive steps for elasticity.** A wave needs short steps all through the run, so there is little to gain, and every new length costs a factorisation.
- **Interpolating to the output times.** It adds an error that no check would show.

## Verification

The benchmark *a burst of heat* has a source that lasts a tenth of the run. The temperature must stay within 0.02 K at an output time in the middle of the burst and at the end. With fixed steps of the longest length the case allows, the error is over 1 K.

## Consequences

- Each adaptive step costs three solves.
- A source so short that no step sees it goes unnoticed, by the estimate too. `max_step` guards against that.
- The assumptions of a run are judged at the times written.
