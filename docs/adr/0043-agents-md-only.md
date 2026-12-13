# 0043. AGENTS.md is the only agent instructions file

- Status: Accepted
- Date: 2026-12-13
- Amends: [0020](0020-agent-rules.md)

## Context

[0020](0020-agent-rules.md) had `CLAUDE.md` import `AGENTS.md` so that one tool would load the shared rules automatically. The project wants a single, tool-neutral file instead of per-tool files.

## Decision

- **`AGENTS.md` is the only agent instructions file** in the repository. There is no `CLAUDE.md` or other per-tool file.
- All rules in [0020](0020-agent-rules.md), starting with no agent attribution anywhere, stay in force and live in `AGENTS.md`.

## Consequences

- Tools that do not read `AGENTS.md` on their own must be pointed at it by whoever runs them.
- Adding a per-tool file later needs a new ADR.
