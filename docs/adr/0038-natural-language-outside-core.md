# 0038. Natural-language input stays outside the core

- Status: Accepted
- Date: 2026-12-13

## Decision

- **omsys itself never calls an LLM.** AI agents turn natural language (and drawings, PDFs, data) into case YAML and drive omsys through the MCP server and JSON interface ([0027](0027-ai-agents-first-class.md)).
- Schema validation and `omsys check` are what keep agent-written models honest.
- Principle, written into [AGENTS.md](https://github.com/omsys-project/omsys/blob/main/AGENTS.md): **AI formulates; numerical solvers calculate; omsys never reports a number it did not compute.**

## Alternatives rejected

- **A built-in natural-language engine.** Ties the core to one AI provider, makes it nondeterministic and hard to test.

## Consequences

- The core stays deterministic and testable, and works with any AI agent.
- Help for agents goes into the discoverability commands and documentation, not into the core.
