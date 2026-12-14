# 0028. Resource limits; case files cannot run commands

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0053](0053-limits-configuration.md) (configuration file, defaults, enforcement), [0065](0065-trusted-input-files-and-whole-run-limits.md) (Gmsh files a case names are trusted input)

## Context

Agents can start runs on their own ([0027](0027-ai-agents-first-class.md)), and case files may come from untrusted sources.

## Decision

- A user-level **`limits` configuration** sets maximum MPI ranks, wall time, disk use and concurrent jobs. The CLI, the Python API's job runner and the MCP server all enforce it.
- **No case file can execute shell commands or hooks.**
- **`backend_options` values are passed to engines as data only**, never interpolated into a command line.

## Consequences

- Adapters must build engine command lines from validated values, never from free text in the model.
- A run that would exceed a limit is rejected before it starts, with an error saying which limit.
