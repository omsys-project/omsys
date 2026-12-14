# 0061. The MCP server

- Status: Accepted
- Date: 2026-12-14
- Refines: [0027](0027-ai-agents-first-class.md), [0044](0044-simulator-for-agents.md), [0060](0060-cli-commands.md)

## Context

[0044](0044-simulator-for-agents.md) starts the MCP server in M1, as a thin server over the first commands. Every milestone's acceptance case runs as a scripted MCP session in CI. [0027](0027-ai-agents-first-class.md) says the server holds no logic of its own, so it cannot drift from the CLI. [0060](0060-cli-commands.md) made each command a function that returns data. Issue #22 asks for tools for check, run, schema, catalog, backends and errors, called in CI by a scripted session.

## Decision

- **`omsys mcp`** serves MCP over standard input and output. It is started by an MCP client, such as an agent's host application.
- **One tool per command:** `check`, `run`, `report`, `schema`, `catalog`, `backends` and `errors`. Their arguments mirror the command-line options.
- **The CLI's output as the tool result.** Each tool calls the same function in `omsys.cli.commands` as the CLI. It returns the same `omsys-output/v1` document as `--json`, as structured content and as its JSON text. Failures are documents with `ok: false` and coded issues, not MCP tool errors, so an agent always gets the codes, pointers, alternatives and fixes.
- **Tool annotations** say that `check`, `schema`, `catalog`, `backends` and `errors` only read. `run` and `report` write into a run directory and never overwrite a run.
- **The server's instructions** tell the agent:
  - read the schema and catalog before writing a case;
  - check a case before running it;
  - give absolute paths, which are paths on the machine running omsys;
  - omsys reports only numbers its solvers computed ([0038](0038-natural-language-outside-core.md)).
- **The same limits** as the CLI apply to every run ([0053](0053-limits-configuration.md)).
- **The official `mcp` package** (MIT) implements the protocol. omsys keeps up with protocol versions through it instead of maintaining its own implementation.
  - It is an optional extra, `omsys[mcp]`, and only `omsys.cli.mcp` imports it; an import-linter contract enforces this.
  - Without it, `omsys mcp` fails with `cli.mcp_unavailable`.
  - Long tools (`check`, `run`, `report`, `backends`) run in a worker thread, so the server keeps answering the protocol.
- **Tests:**
  - every tool in-process, with the fake backend, checked against the output schema and against the CLI's document;
  - a scripted session over standard input and output, which starts `omsys mcp`, lists the tools and calls every one, including a real run through Gmsh and FEniCSx. It runs in CI.

## Alternatives rejected

- **Writing the JSON-RPC and MCP protocol by hand.** It avoids a dependency, but every protocol revision would be ours to follow, and only real clients would find mistakes.
- **Returning MCP tool errors for failed commands.** The client would see only a message, without the codes and pointers an agent acts on.
- **Asynchronous jobs** (start, status, logs, cancel) in M1. `run` blocks until the run ends, as in the CLI. Jobs come with [0027](0027-ai-agents-first-class.md)'s job handles.

## Consequences

- A new command needs a tool, an output-schema entry and tests through both interfaces.
- The scripted session is the pattern for each milestone's acceptance case (issue #24).
