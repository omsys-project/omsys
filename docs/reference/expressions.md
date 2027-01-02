# Expressions

Sources, initial values and boundary values can be formulas in space and time instead of constants ([ADR 0047](../adr/0047-physics-section-and-heat-transfer.md), [ADR 0056](../adr/0056-expression-parser-and-tree.md)):

```yaml
source: { expression: "2*pi^2*sin(pi*x)*cos(pi*y)", unit: W/m^3 }
initial_temperature: { expression: "20 + 5*x", unit: degC }
```

A material property can be a formula too, in the position and the temperature ([materials](materials.md#properties-that-vary)).

`x`, `y` and `z` are in metres and `t` in seconds. `unit` is the unit of the result; without it, the result is in SI units. omsys parses each formula with its own parser and never runs it as code.

## Grammar

| Element | Written |
|---|---|
| Numbers | `2`, `0.5`, `.5`, `1e3`, `2.5E-1` |
| Coordinates and time | `x`, `y`, `z`, `t` |
| Temperature, in material properties only | `T` |
| Constant | `pi` |
| Operators | `+`, `-`, `*`, `/`, `^` (power) |
| Functions of one argument | `sin cos tan asin acos atan sinh cosh tanh exp log sqrt abs` |
| Grouping | `( ... )` |

- `^` binds tighter than a minus sign and groups to the right: `-2^2` is −4 and `2^3^2` is 512.
- Multiplication is always written: `2*x`, not `2x`.
- `log` is the natural logarithm.
- An expression may be at most 2000 characters long and nested at most 64 levels deep, and at most 160 operations may build on one another: write a longer sum in groups, `(a + b) + (c + d)`.
- `t` may appear only in transient runs, that is, cases with `solver.time`, and never in a material property.
- `T` needs `temperature_unit` beside the formula: the unit it has there. Backends receive the formula with `T` in kelvins.

Problems are reported with `expression.*` [error codes](errors.md), with the column of the problem.

## The tree backends receive

Backends receive each expression as a tree, in `SICase.expressions`, keyed by the JSON pointer of the expression. Each entry also holds the dimension of the result and its conversion to SI: SI = `scale` × value + `offset` ([ADR 0051](../adr/0051-backend-contract-v1.md)). Each node is a JSON object with a `kind`:

| `kind` | Other keys |
|---|---|
| `number` | `value`: a number |
| `variable` | `name`: `x`, `y`, `z` or `t`, and `T` in a material property |
| `constant` | `name`: `pi` |
| `negate` | `operand`: a node |
| `binary` | `op`: `+`, `-`, `*`, `/` or `^`; `left` and `right`: nodes |
| `call` | `function`: a function name; `argument`: a node |

For example, `1 + sin(pi*x)` is:

```json
{"kind": "binary", "op": "+",
 "left": {"kind": "number", "value": 1.0},
 "right": {"kind": "call", "function": "sin",
           "argument": {"kind": "binary", "op": "*",
                        "left": {"kind": "constant", "name": "pi"},
                        "right": {"kind": "variable", "name": "x"}}}}
```
