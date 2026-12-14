# 0063. Parameters and `${name}` placeholders

- Status: Accepted
- Date: 2026-12-14
- Refines: [0025](0025-deferred-features.md), [0046](0046-schema-v0-1-part-1.md)
- Refined by: [0064](0064-material-files.md)

## Context

[0025](0025-deferred-features.md) keeps sweeps and optimisation out of the first release. It asks that models be parameterisable with `${name}` placeholders from the start, so a sweep can be built on top later. [0046](0046-schema-v0-1-part-1.md) deferred them to their own task, to land before the first release that reads `omsys/v0.1` (issue #61).

Three constraints shape them:

- **One published schema.** Editors and agents validate files as written. omsys validates the case it solves. The one schema must accept both.
- **Types reach the backends.** The Python classes generated from the schema are what backends receive ([0048](0048-generated-python-classes.md)). A placeholder type widened into every number would reach code that can never see a placeholder.
- **No silent substitution** ([0008](0008-capability-manifests-fail-fast.md)). A placeholder that is not replaced must not travel on as literal text.

## Decision

### Syntax

- **`parameters`:** an optional top-level map from names (the same pattern as region and material names) to values. A value is a number or a string, such as a quantity with its unit (`10 cm`). It holds no placeholder, so parameters do not refer to each other.
- **A placeholder** is a string that is exactly `${name}`. It stands for the whole value of parameter `name`, with that value's type: `size: ${h}` with `h: 0.1` becomes `size: 0.1`, and with `h: 2 mm` it becomes `size: 2 mm`.
- **Inside `{ }` or `[ ]`** YAML reads `${h}` as the start of a mapping, so a placeholder there is quoted: `max: ["${side}", "${side}"]`. An unquoted one gives `parameter.misplaced`, with that fix.
- **Placeholders stand only where a quantity goes**, the positions the schema types as `quantity`: sizes, coordinates, material properties, boundary and initial values, times. The schema's `quantity` gains a `placeholder` branch, so files as written validate. The other numbers (ranks, element order, tolerances, iteration counts, tags), names, file paths, `backend_options` and expressions cannot hold one.

### Substitution

Validation runs in this order:

1. **The file as written** is checked against the schema. A placeholder the schema refuses gives `parameter.misplaced` rather than a schema mismatch: one inside a longer string (`"${h} m"`, or inside an expression), or one where no quantity goes.
2. **Placeholders are replaced.**
   - **Undefined names:** a placeholder naming no parameter is an error, `parameter.undefined`, at the placeholder, with the defined names as alternatives.
   - **Unused parameters:** a parameter no placeholder uses gives a warning, `parameter.unused`.
   - **Free-text positions:** a placeholder in a position that takes any text, such as a file path, is also replaced, then refused once the quantities are known (step 3).
3. **The resolved case** is checked against the schema again, then the checks that follow it run as before: cross-field rules, units, expressions and time.
   - **Naming the parameter:** an issue at a replaced value names the parameter it came from, since the file shows `${name}` there.
   - **Free-text positions:** a placeholder that stood anywhere but a quantity is refused with `parameter.misplaced`.

Everything after validation sees only the resolved case, without `parameters`:

- the SI case and its conversions;
- the backends;
- the values in `run.json` and the report, as resolved;
- the case hash.

So `size: ${h}` with `h: 0.1` hashes like `size: 0.1`: the hash identifies the problem solved, whatever text wrote it. The run directory keeps the case file as written, parameters included ([0058](0058-run-directory-and-record.md)). `ValidationResult.parameters` keeps them as written for tools.

### Scope

- **Case files only:** substitution covers the case file. A material file read by `$ref` holds no placeholders ([0064](0064-material-files.md)).
- **No value from outside yet:** nothing sets a parameter from the command line or the API. A sweep can write a case per value, or change `parameters` in the parsed data. Overrides come with the first feature that needs them.
- **No escape:** a string in a case file cannot contain a literal `${`. No current string position needs one.

## Consequences

- **Codes:** `parameter.undefined`, `parameter.misplaced` and `parameter.unused` join the error codes.
- **Generated classes:** the generated `Quantity` gains a `Placeholder` branch. Backends still receive resolved SI data only.
- **Example cases:** a parameterised copy of a valid case gives the same SI case and hash as the original. Rejected and warning examples cover each code. The parameterised copy runs for real in the FEniCSx sweep.
- **More positions:** widening placeholders beyond quantities needs a new decision. Each new position widens the types the backends see.

## Alternatives rejected

- **Text substitution before parsing:** a placeholder could then change the structure of the file, its pointers would not match the file, and a value's type would depend on how its text happens to parse.
- **Placeholders inside expressions and longer strings:** `"${h} m"` and `"300 + ${a}*x"` need rules for formatting and parenthesising values, and expressions already take constants written out. Whole values cover sweeps of quantities, the use [0025](0025-deferred-features.md) names.
- **Placeholders in every number:** the generated types of ranks, orders and tolerances would widen for every backend, for values no sweep in the first release needs.
