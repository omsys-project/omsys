# 0049. Unit conversion rules

- Status: Accepted
- Date: 2026-12-13
- Refines: [0013](0013-units.md)
- Amended by: [0051](0051-backend-contract-v1.md) (expression conversions kept beside the SI case, not in it)

## Context

[0013](0013-units.md) decides that quantities may carry units, that the core converts them to SI with pint, and that backends only see SI. Implementing it (milestone task M1-4) needs rules for temperature offsets, expressions, material properties and errors.

## Decision

- **Where dimensions come from.** Each quantity's expected dimension comes from the schema annotation `x-omsys-dimension`, or for a material property from the physics catalog entry of the physics that uses the material ([0047](0047-physics-section-and-heat-transfer.md)). Dimension names come from one closed list, in which each dimension says whether it is an absolute temperature.
- **Absolute temperature and differences.** For an absolute temperature, `degC` and `degF` are converted with their offset (`20 degC` is 293.15 K). Everywhere else an offset unit means a difference (`5 degC` of temperature difference is 5 K; `W/(m*degC)` equals `W/(m*K)`). A difference unit such as `delta_degC` for an absolute temperature is an error, and so is an absolute temperature below 0 K: temperatures in case files are physical, and non-dimensional verification cases give temperatures in kelvin with an offset that keeps them positive. An expression for an absolute temperature is held to the same rule when it is evaluated (issue #64).
- **Expressions** keep their formula. Their unit becomes an affine conversion, so the SI form of `{expression: "20 + 5*x", unit: degC}` is `{expression: "20 + 5*x", si_scale: 1, si_offset: 273.15}`, with SI = `si_scale` × result + `si_offset`. The expression parser and backends apply it (issue #64).
- **Material properties** that no physics using the material knows, and materials no physics uses, are errors: their dimension is unknown, so they can be neither checked nor converted. This also catches typos.
- **Unit strings** are checked before pint parses them: at most 64 characters from a fixed set, and each power (`^` or `**`) one integer of at most two digits, since pint evaluates chained powers such as `m^9^9^9` with unbounded integers ([0028](0028-resource-limits-and-no-command-execution.md)). Parsing uses a private unit registry that case files cannot change. A unit starting with `/` means `1/…`, so `"5 /s"` works as [0046](0046-schema-v0-1-part-1.md) says.
- **Strict mode** reports each plain number, and each expression without a unit, as a warning (not an error), because plain numbers are valid SI ([0013](0013-units.md)).
- **Results.** Conversion returns the SI data, every issue found (each with a stable kind, a JSON pointer, the expected and found unit or dimension) and a record of each conversion with its original text, for the run record and report ([0039](0039-run-report-and-diagnostics.md)). All errors are collected, not only the first. Stable error codes over these kinds are assigned with the other validation errors (issue #13).

## Alternatives rejected

- **Requiring SI units in expressions.** Simpler for backends, but a case written in `degC` or `mm` could not use expressions.
- **Passing unknown material properties through unconverted.** An unconverted value could reach a backend.

## Consequences

- The SI form of a case is the pipeline's internal form, not a case file: it has numbers where the file had quantities, and `si_scale`/`si_offset` on expressions.
- The strict flag reaches users through the CLI and MCP server (issues #21, #22).
