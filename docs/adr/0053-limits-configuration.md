# 0053. The limits configuration

- Status: Accepted
- Date: 2026-12-13
- Refines: [0028](0028-resource-limits-and-no-command-execution.md)
- Refined by: [0065](0065-trusted-input-files-and-whole-run-limits.md), [0081](0081-stopping-engines-and-malformed-input.md)

## Context

[0028](0028-resource-limits-and-no-command-execution.md) bounds every run by a user-level limits configuration: MPI ranks, wall time, disk use and concurrent jobs. This ADR fixes where it lives, its defaults and how each limit is enforced (milestone task M1-8).

## Decision

- **File:** the user's TOML configuration file, the first of `$OMSYS_CONFIG`, `$XDG_CONFIG_HOME/omsys/config.toml` and `~/.config/omsys/config.toml`, under a `[limits]` table. TOML is read with the standard library. A missing file means defaults. An invalid file is an error that lists every invalid setting with `config.*` codes and a pointer such as `/limits/ranks`; omsys never falls back to defaults silently.
- **Values:** `wall_time` is a time with a unit, read by the same unit rules as case files ([0049](0049-unit-conversion-rules.md)); a plain number is seconds. `disk` is a size with SI or IEC prefixes; a plain number is bytes.
- **Defaults:**
  - `ranks`: the number of CPUs;
  - `wall_time`: 24 hours, so a runaway run stops;
  - `disk`: no limit, since its use cannot be predicted;
  - `jobs`: 1, until asynchronous jobs exist (issue #51). Kept at 1 by [0087](0087-asynchronous-jobs.md).
- **Enforcement:**
  - **Before the run:** ranks, an explicitly requested wall time, and job slots. A run over a limit is rejected before any step that writes files, with a `limits.*` code.
  - **During the run:** the wall time stops the engine run, through the runner's time limit ([0052](0052-isolated-runner.md)). The disk limit is checked after each step that writes, and the run stops when it is exceeded.
- **Job slots:** each running job holds an exclusive lock on its own file in `$XDG_STATE_HOME/omsys/jobs`. Counting and claiming happen under a lock, and a lock file whose process has died is removed. Slots therefore survive crashes and need no daemon.

## Alternatives rejected

- **Limits in the case file.** A case file may come from an untrusted source ([0028](0028-resource-limits-and-no-command-execution.md)); it can ask for resources, but only the user's own configuration sets the bounds.
- **Predicting disk use before the run.** It cannot be done reliably for every engine. The limit is checked as the run writes.
- **A process ID file per job.** PIDs are reused, so a stale file can look alive; a held lock cannot.

## Consequences

- The CLI and MCP server (issues #21 and #22) load the limits and pass them to every run.
- Disk use is checked between steps, so one step can overshoot before the run stops.
- File locks need a local file system for the state directory; locks on network file systems may not be reliable.
