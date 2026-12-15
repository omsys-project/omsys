# 0073. Comparing backends on one benchmark, side by side

- Status: Accepted
- Date: 2026-12-15
- Refines: [0032](0032-benchmark-tolerances.md)

## Context

ADR 0032 says results from different backends are reported side by side but do not fail CI on their own, because each engine has its own discretisation error. Milestone task M2-7 asks for that report, showing both engines' NAFEMS LE1 results.

`omsys verify` runs a benchmark on one backend and does not keep its result on disk. So a report built later from two verify directories would have nothing to read. The backend's name and version are only in each level's `run.json`.

## Decision

- **One command:** `omsys compare BENCHMARK [--backend NAME]...` and the MCP tool `compare`. It runs the benchmark through the harness on each backend named, into `<directory>/<backend>/`. By default it uses every installed backend. Two or more are needed, each named once; otherwise the command refuses with `compare.backends_required`. An invalid benchmark runs on no backend.
- **Each backend judged alone:** each backend's verification result is the one `omsys verify` gives, by the benchmark's own rules. Its issues are reported with the backend's name in front.
- **The spread is reported, never judged.** For each rule, the comparison lists what each backend measured: the values, errors or rates of its rule result. It adds the spread, the largest value less the smallest, at each level or between each two levels for a rate. The spread is derived from the backends' numbers, labelled as such, and never raises an issue or changes the exit code.
- **Status:** a comparison passes when every backend passes the benchmark. A backend that fails a rule, or refuses the case as MFEM refuses a transient one, fails the comparison, as it fails `omsys verify`. The user names the backends that can run it.
- **A record and its report:** the directory holds `comparison.json`, the command's result with its published shape in the output schema, and `comparison.md` and `comparison.html`, generated from it alone with the run report's renderer (ADR 0059). Numbers are written in their shortest exact form, so a spread of 10⁻⁶ Pa between two engines shows as itself, not as 0.
- **Each backend's engine and cells:** the record names each backend's engine, from its first run that recorded one, and each level's cells. It does not assume that the backends meshed alike.

## Consequences

- NAFEMS LE1 runs on FEniCSx and MFEM in one call, which the milestone's acceptance case (M2-8) uses through the command line and MCP.
- A comparison of field values node by node, beyond the rules' measurements, would need both results on the same nodes, which this does not assume.
- Regression against a backend's own stored results, the third kind of rule in ADR 0032, is not part of this decision.
