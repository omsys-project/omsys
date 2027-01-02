# 0107. Say what is known of a result, and what was not checked

- Status: Accepted
- Date: 2027-01-02
- Amends: [0058](0058-run-directory-and-record.md) (`run.json` gains `credibility`), [0073](0073-comparing-backends.md) and [0106](0106-mesh-studies.md) (they write into the runs they make)
- Refines: [0044](0044-simulator-for-agents.md), [0077](0077-checks-after-the-solve.md), [0105](0105-checking-the-models-assumptions.md)

## Context

For a new problem nobody can say from the computation alone that a result is right. What omsys can do is collect the evidence and say plainly which checks were made and which were not. That evidence was spread over the checks after the solve, the assumptions, the mesh, `omsys study`, `omsys compare` and the benchmarks ([#120](https://github.com/omsys-project/omsys/issues/120)).

## Decision

- **Every run that solved something has `credibility`,** a list with one line per check: its name, what it is of, its status, the reason, and for evidence added later the file with the figures.
- **A status is `passed`, `warning`, `failed` or `not_evaluated`.** What was not done is listed like the rest.

| Check | From |
|---|---|
| `convergence`, `balance` | the checks after the solve |
| `small_strain` and the like | the assumptions of the physics; one that may not hold is a `warning` |
| `mesh_quality` | each domain's elements; any poor one is a `warning` |
| `mesh_study` | `omsys study`, per quantity; no estimate is a `warning` |
| `other_engine` | `omsys compare` |
| `benchmarks` | the shipped benchmarks of the same physics and analysis on the same backend |
| `validation` | always `not_evaluated` |

- **It is derived from the record,** so the report and the command line read one list. `omsys study` and `omsys compare` put what they found into the runs they made, and write their reports again: a study into its finest run, which is the case's own, a comparison into every run.
- **The benchmarks that cover a backend** are in `coverage.json`, in the package. `pixi run reference-docs` writes it from what the tests require to pass, and a test fails when it is out of date.
- **No score, and never the word "correct".** The report says that the checks are of the solve, and that whether the model fits the real object is another question.
- **Where it is given:** `run.json`, the report's second section, the result of `omsys run`, as names by status, and `omsys query … checks`, with the reasons.

## Alternatives rejected

- **A single score or a grade.** It hides which check is missing, and weighs things that do not compare.
- **Leaving out what was not done.** A short list of passed checks reads as a complete one.
- **Judging the measures of the regions.** Only the user knows the size that was meant; the report gives them beside the mesh.

## Consequences

- A run made by `omsys run` has `mesh_study` and `other_engine` as `not_evaluated`, also when a study of the same case was made elsewhere.
- `benchmarks` is about the releases omsys tests: another version of an engine may behave otherwise.
