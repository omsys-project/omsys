# 0060. The first CLI commands and their JSON output

- Status: Accepted
- Date: 2026-12-14
- Refines: [0027](0027-ai-agents-first-class.md), [0044](0044-simulator-for-agents.md), [0050](0050-validation-errors.md)
- Amended by: [0070](0070-mfem-backend.md) (automatic ranking does not come with the second backend), [0100](0100-schema-parts-and-examples.md) (parts of a schema, and `omsys examples`), [0103](0103-inspect-a-geometry.md) (`omsys inspect`)

## Context

[0044](0044-simulator-for-agents.md) makes every capability reachable through `--json` and the MCP server, with stable error codes. It also names the self-describing commands `omsys schema`, `omsys catalog`, `omsys backends` and `omsys errors`. [0050](0050-validation-errors.md) published the output envelope `omsys-output/v1`, with only `omsys errors` behind it. Issue #21 adds `check`, `run`, `schema`, `catalog` and `backends`, whose JSON output must validate against published output schemas.

## Decision

- **Commands are functions returning data.** `omsys.cli.commands` holds one function per command. Each returns an `Outcome`: the `result` and the `issues` of an `omsys-output/v1` document. `main` only parses the command line, calls the function and prints the outcome, so the MCP server (issue #22) calls the same functions and cannot drift from the CLI ([0027](0027-ai-agents-first-class.md)).
- **The commands:**

  | Command | Does |
  |---|---|
  | `omsys check CASE [--backend NAME] [--strict]` | Validates the case. With `--backend`, it also checks the case against the limits, the backend's manifest and its `validate`. Nothing is meshed or solved. |
  | `omsys run CASE [--backend NAME] [--output DIR]` | Runs the case through `run_case` ([0058](0058-run-directory-and-record.md)) and returns the status, the run directory as an absolute path, and the paths of `run.json` and the report within it. |
  | `omsys report DIR` | Writes a run's report again from its `run.json` ([0059](0059-run-report.md)). |
  | `omsys schema [case\|run\|output]` | Returns a published schema: case files, run records or this command output. |
  | `omsys catalog [NAME]` | Lists the physics catalog, or gives one entry with its examples and documentation page. |
  | `omsys backends` | Lists the installed backends and the mesher, each with its manifest and whether its environment starts. |
  | `omsys errors` | Lists every error code. |

- **The output schema is closed per command.** `command` is an enum and each command has its own `result` definition, so a document with the wrong shape fails validation. `result` is null when the command could not produce one, for example when the case file is missing. A command line that does not parse is reported as command `omsys` with `cli.usage`.
- **Under `--json`, standard output holds only the document,** for success and failure alike. An error omsys did not expect is reported as `cli.unexpected_error`, never as a traceback. Text for people goes to standard output and issues to standard error.
- **Unknown names are answered by the commands, not the parser,** so `omsys schema mesh` and `omsys catalog heat` give `cli.unknown_schema` and `cli.unknown_physics` with the accepted names as `alternatives`.
- **Exit codes:**
  - 0: no issue is an error;
  - 1: an issue is an error, including a run that did not succeed;
  - 2: the command line is not valid;
  - 130: interrupted. A run's `run.json` already records the interrupt.
- **Choosing a backend.** `--backend` names one. When it is left out and exactly one backend is installed, that one is used. When several are installed, the command fails with `cli.backend_required` and lists them. Unknown names fail with `cli.unknown_backend`. Automatic ranking ([0037](0037-automatic-backend-and-solver-selection.md)) comes with a second backend.
- **Where backends run.** Backends are found through the `omsys.backends` entry-point group. A backend omsys ships with, FEniCSx, runs in its own environment. Any other runs in a separate process of omsys's own Python. Gmsh is the mesher. `omsys backends` starts each backend's environment, and the mesher's, to ask for its manifest. One whose environment does not start is listed as unavailable with the warning `cli.backend_unavailable`. That code is an error when a command needed the backend.
- **The run directory.** A run never overwrites another. Without `--output`, `omsys run` uses `runs/<case name>-<n>` under the current folder, with the smallest `n` not yet taken, rather than a timestamp, so the same sequence of commands gives the same directories.
- **The limits** come from the user's configuration ([0053](0053-limits-configuration.md)). An invalid configuration file is reported with its `config.*` codes, and nothing runs.
- **New codes:**
  - `cli.file_not_found`;
  - `cli.unknown_backend`;
  - `cli.backend_required`;
  - `cli.backend_unavailable`;
  - `cli.unknown_physics`;
  - `cli.unknown_schema`;
  - `cli.unexpected_error`;
  - `cli.usage`.

## Alternatives rejected

- **A default run directory named by time.** Two runs in the same second would collide, and scripts could not predict the path.
- **Embedding `run.json` in the output of `omsys run`.** `run.json` has its own published schema and can be large. The output gives its path, and agents read it or ask `omsys schema run`.
- **Choosing a backend silently when several are installed.** It breaks the "nothing silent" rule of [0008](0008-capability-manifests-fail-fast.md) until ranking rules exist.

## Consequences

- The MCP server wraps `omsys.cli.commands`.
- The output schema is a versioned public interface ([0044](0044-simulator-for-agents.md)). New commands add an enum value and a `result` definition.
- **Every valid example case runs through the real backend** in the tests. Each ends with a result or a coded refusal or failure, never an engine crash.
- Writing the CLI tests found two bugs, both fixed:
  - `run_case` now makes its paths absolute, because a relative run directory broke the engine, which runs from another folder.
  - The FEniCSx backend now solves cases with no source and no flux or convection boundary, whose right-hand side is empty.
