# 0056. The expression parser and the tree backends receive

- Status: Accepted
- Date: 2026-12-13
- Refines: [0047](0047-physics-section-and-heat-transfer.md)
- Amended by: [0081](0081-stopping-engines-and-malformed-input.md) (the tree's height is limited)
- Amends: [0051](0051-backend-contract-v1.md) (expression entries carry the formula and tree)

## Context

[0047](0047-physics-section-and-heat-transfer.md) allows expressions in space and time, parsed by omsys into a tree and never evaluated as code ([0028](0028-resource-limits-and-no-command-execution.md)). The schema checks only their characters. This ADR fixes the grammar, the tree and the errors (issue #64).

## Decision

- **Parser:** a hand-written recursive-descent parser in `omsys.model.expressions` for the grammar in the schema. `^` binds tighter than unary minus and is right-associative; multiplication is never implied. Names outside `x y z t pi` and functions outside the listed thirteen are errors. Nothing is looked up in Python, so no attribute, import or call can be reached.
- **Limits:** at most 2000 characters and 64 levels of nesting (`expression.too_complex`). This bounds the parser's recursion on untrusted input.
- **Errors:** `expression.syntax_error`, `expression.unknown_name` and `expression.unknown_function`. Each carries the column, what was found, and the allowed names or functions as alternatives. The pointer is that of the formula.
- **Time:** a formula using `t` in a steady run is an error (`expression.time_in_steady_run`), since no time can be assumed.
- **The tree:** frozen Pydantic nodes discriminated by `kind`: `number`, `variable`, `constant`, `negate`, `binary` and `call`. They serialize to JSON and back unchanged. The format is documented in the expression reference page.
- **Backends receive** each expression in `SICase.expressions` with its `formula` (for reports), its `tree`, its dimension and its conversion to SI. This amends [0051](0051-backend-contract-v1.md) before its first release. Backends translate the tree into their own form; they never parse the formula.
- **Negative absolute temperature in an expression** ([0049](0049-unit-conversion-rules.md)) can only be found where the expression is evaluated. The core cannot know where that is, so backends check it where they evaluate, such as at mesh nodes, and report `units.below_absolute_zero` with the expression's pointer.
- `evaluate()` computes a tree at one point in plain floating point. It is for checks and tests, never for results.

## Alternatives rejected

- **Python's `ast` with a whitelist.** It accepts Python's grammar (`**`, attributes, keywords), which the whitelist would have to undo, and its error messages are Python's.
- **A parser library** (Lark, pyparsing). A dependency for a grammar of five rules.

## Consequences

- Backends declare expression support in their manifest when one cannot translate a tree. The first backends can translate every node.
- New functions or names change the grammar, the schema description and this format together.
