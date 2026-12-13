# 0027. AI agents as first-class users

- Status: Accepted
- Date: 2026-12-13
- Amended by: [0044](0044-simulator-for-agents.md) (agents are the primary audience; MCP server from M1)

## Context

The core design already suits AI agents: text case files with a JSON Schema they can validate against, fail-fast errors that name alternatives ([0008](0008-capability-manifests-fail-fast.md)), no silent substitution, named regions and units, inspectable native cases and run records. What agents lack is a feedback loop: they cannot look at ParaView output, parse human-oriented messages, wait on multi-hour runs, or tell a model that runs from a model that is right.

## Decision

AI agents are a first-class user, alongside people at the CLI and in Python. The following live in the outer layers (CLI and public API, [0021](0021-layered-architecture.md)); the core design does not change.

**In the first release**

- **Machine-readable output:** every command supports `--json`, with stable, documented error codes.
- **Discoverability:** commands that list the physics catalog, the schema and the installed backends with their capabilities (e.g. `omsys catalog`, `omsys schema`, `omsys backends`).
- **Asynchronous jobs:** start a run and get a job handle; status, logs and cancel.
- **Result queries (`omsys query`):** summary statistics per field and region, probe at a point, integrals over a region or boundary, convergence history.
- **Automatic post-solve checks:** solver convergence, and energy or flux balance where the physics defines one, reported in the run result.
- **Dry run:** reports mesh size and degrees of freedom before solving.
- **MCP server (`omsys mcp`):** a thin wrapper over the JSON interface exposing check, run, job status/logs/cancel, query, and catalog/schema/backend listing. It contains no logic of its own, so it cannot drift from the CLI and API. Built in the last milestone, once the JSON interface is stable.

**Deferred**

Rendered PNG images of results, runtime estimates, a mesh-convergence helper.

## Consequences

- JSON output and error codes become part of the public, versioned interface.
- These features also serve people and CI.
- Agent-started runs are bounded by [0028](0028-resource-limits-and-no-command-execution.md).
