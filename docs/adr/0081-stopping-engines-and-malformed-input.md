# 0081. Stopping a run stops its engine; malformed input is refused by name

- Status: Accepted
- Date: 2026-12-29
- Amends: [0052](0052-isolated-runner.md) (how a step is stopped), [0056](0056-expression-parser-and-tree.md) (a limit on the tree's height), [0074](0074-no-condition-is-dropped.md) (domains without physics)
- Refines: [0046](0046-schema-v0-1-part-1.md), [0050](0050-validation-errors.md), [0053](0053-limits-configuration.md), [0057](0057-fenicsx-backend.md)
- Amended by: [0097](0097-engines-end-with-omsys.md) (what stops a step)

## Context

A review before milestone M4 found these faults, on both engines unless said otherwise:

- The disk limit and an interrupt killed the worker, but not the solver. The solver runs in a session of its own ([0057](0057-fenicsx-backend.md)), and a killed worker cannot stop it, so it went on writing after the run had ended.
- With physics on one of two named domains, a direct solve failed as singular, and an iterative one succeeded with 0 K in the other domain.
- `0100` was read as 64, `1:30` as 90 and `1_000` as 1000, although [0046](0046-schema-v0-1-part-1.md) promises YAML 1.2 numbers.
- An impossible date, a very long integer or very deep nesting ended the validator with a Python exception. `"1e999 m"` was accepted as infinity.
- A sum of a few hundred terms passed `check` and then stopped the run with `run.unexpected_error`.
- A mesh size of 0 or less, or a shape without extent, passed `check`.
- Constants such as `1/0` or `(-1)^0.5`, and in MFEM any source that is not finite, gave `backend.run_failed` without saying which value was at fault.

## Decision

- **A step is asked to stop before it is killed.** The runner sends SIGTERM to the worker's process group. The worker turns it into an exception, so the backend's own clean-up stops the engine's session. What is left of the group after 5 s is killed. A backend must stop its engine when `run` ends by any exception.
- **Every named domain needs physics.** The mesher refuses a case with `mesh.domain_without_physics` when a named domain would be in the mesh with nothing to solve on it. A part of the geometry without a name is not meshed into the file, so solving on a part stays possible.
- **Numbers follow the YAML 1.2 core schema:** decimal integers, `0o` octal, `0x` hexadecimal, and floats. Dates, `1:30` and `1_000` are text, which the schema then refuses where a number goes.
- **The case reader refuses** lists and mappings nested more than 100 levels deep (`file.invalid_yaml`), and numbers no float can hold, before or after conversion to SI (`file.non_finite_number`).
- **An expression's tree is at most 160 levels tall** (`expression.too_complex`). `a + b + c` nests to the left, one level per operator, and the messages between processes hold fewer than 200 levels. Parentheses, as in `(a + b) + (c + d)`, make a long sum fit.
- **`check` refuses** a mesh size that is not positive (`schema.out_of_range`) and a shape without extent (`mesh.empty_shape`, until now found by the mesher).
- **Constant parts of an expression are computed in real arithmetic** before they reach the engine. A value that is not finite gives `backend.non_finite_value` with the value's own pointer.

## Alternatives rejected

- **Running the engine in the worker's process group.** MPI launchers and engines signal their own group, and the wall-time stop needs a session it can stop without stopping the worker.
- **Dropping a domain without physics from the mesh.** The run would leave out a part the case names, without the user having said so.
- **Balancing long sums while parsing.** It would change the order of floating-point additions the user wrote.

## Consequences

- A stopped run may take up to 5 s longer to end.
- Cases that wrote `0100` for 64 or `1_000` for 1000 change meaning or are refused.
- A geometry file with several named domains cannot be solved on one of them until the physics can cover several domains or the case can say that a part is left out.
- An engine is still left running when the worker itself is killed, as by `kill -9` or a lack of memory.
