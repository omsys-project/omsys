# 0059. The run report, generated from `run.json`

- Status: Accepted
- Date: 2026-12-14
- Amended by: [0104](0104-the-problem-in-words.md) (the problem in words)
- Refines: [0039](0039-run-report-and-diagnostics.md)
- Amends: [0058](0058-run-directory-and-record.md) (`run.json` gains `formulation` and `checks`)

## Context

[0039](0039-run-report-and-diagnostics.md) asks for a report of every run, in Markdown and HTML. It should cover the formulation, the mathematical character, inputs with units, the backend and methods with the reasons for them, solver settings, convergence, and checks and warnings. [0058](0058-run-directory-and-record.md) made `run.json` the full record of a run and said the report is generated from it (issue #20).

`run.json` held each physics block's character, but not the equation, summary or assumptions. A report generated later from the current catalog could then show a different equation from the one solved.

## Decision

- **The record holds the formulation.** `run.json` gains `formulation`: for each physics block, the catalog entry's name, summary, equation and assumptions, as the catalog states them when the run starts. The report prints them as written and derives nothing from them.
- **The record holds the checks made.** `run.json` gains `checks`: the checks omsys made, in order. They are `case` (validation), `before_run` (limits, the backend's capabilities and its own checks), `mesh` (the mesh against the backend's capabilities) and `results` (result files exist and use catalog field names). The report lists them from the record instead of inferring them from other keys.
- **No version bump.** `omsys-run/v1` has not been released, so the schema keeps its version.
- **The report is a pure function of the record.** `render_report(record)` in `omsys.pipeline.internal.report` gives the Markdown and the HTML. It reads no clock, environment or other file, so the same `run.json` always gives the same bytes. Values that differ between runs of the same case are kept to the last section, *Timing*.
- **Every outcome has a report.** `run_case` writes `report.md` and `report.html` beside `run.json`, after the record, for every status, including interrupted runs and unexpected errors.
  - If the report cannot be written, the run removes any report files, half-written ones included, records `run.report_failed`, a warning, and writes `run.json` again. The status is unchanged and the record is never lost.
  - `write_run_report(directory)` writes the report again from a run directory. It first checks that `run.json` is an `omsys-run/v1` record (`run.record_unreadable`). The CLI and the MCP server will call it.
- **What it shows**, in order:
  1. a summary: status and what it means, analysis, case file and digests, versions, and how many errors and warnings;
  2. issues, with codes, pointers, expected and found values and fixes;
  3. the formulation and the mathematical character;
  4. inputs: every value as written, its SI value and unit, its conversion and dimension, and the files the case names, with digests;
  5. the mesh and its regions;
  6. the backend, its methods and the settings it applied. These are listed generically as the backend names them, so the core knows no backend's keys. `chosen_by` shows where the backend recorded who chose a setting;
  7. convergence: whether it converged, the history, and engine messages;
  8. which checks were made, from `checks`, and that there are no post-solve checks yet;
  9. results, environments and steps;
  10. timing.
- **Only the record's numbers.** Numbers are written in their shortest exact form. A null residual is written "not finite", and a convergence that was not reported says so. The report states no reason that the record does not hold, so automatic backend selection ([0037](0037-automatic-backend-and-solver-selection.md)) and post-solve checks will appear once they are recorded.
- **Long histories are cut visibly.** A convergence history of more than 200 rows shows its first and last 100, with a row that says how many are not shown and points to `run.json`.
- **Escaping.** Every string from the case, the backend or the engine is escaped for its format:
  - in Markdown: table pipes, backticks, angle brackets and newlines;
  - in HTML: `html.escape`.

  The HTML page is self-contained, with no scripts, external stylesheets or fonts.
- **No new dependency.** A small document model (headings, paragraphs, lists, tables, code) has a Markdown renderer and an HTML renderer.

## Alternatives rejected

- **Reading the catalog when the report is generated.** A newer omsys could show another equation than the one solved.
- **A Markdown library, or a template engine.** That adds a runtime dependency, and escaping would be spread across templates.
- **Writing the report before `run.json`.** A failing report would then cost the record.

## Consequences

- `omsys run` (issue #21) and the MCP server (issue #22) return the report's paths and can write it again.
- PDF reports and plots come later, as [0039](0039-run-report-and-diagnostics.md) says.
- Post-solve checks (issue #35) add a section to the report when they are recorded.
