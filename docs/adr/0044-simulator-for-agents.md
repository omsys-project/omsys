# 0044. omsys is the simulation tool for AI agents

- Status: Accepted
- Date: 2026-12-13
- Amends: [0027](0027-ai-agents-first-class.md)

## Context

[0027](0027-ai-agents-first-class.md) made AI agents first-class users alongside people, and built the MCP server last, once the JSON interface was stable. Being usable by agents is one of the most important features of omsys: it is positioned as **the simulation tool for agents**. Agents need to discover what omsys can do, write a case, check it, run it, and get checked numbers back, without a person in between.

## Decision

- **Positioning:** omsys is the simulation tool for AI agents. People use the same interfaces (CLI and Python API), but when an agent's needs and a person's convenience conflict, the agent interface is designed first.
- **Every capability is reachable through the agent interface.** A feature is not done until it works through `--json` and the MCP server, with stable error codes, and is tested that way.
- **The MCP server starts in M1**, as a thin server over the first commands, and grows with every milestone. It is no longer deferred to the last milestone.
- **Every milestone's acceptance case also runs as a scripted MCP session** in CI (a fixed sequence of tool calls; no LLM in CI).
- **Errors are actionable by a program:** each error has a stable code, the location in the case file (a JSON pointer), and where possible a suggested fix or the alternatives (e.g. backends that can run the model, [0008](0008-capability-manifests-fail-fast.md)).
- **Self-description:** the schema, the physics catalog with documentation and examples, backend capabilities and the error-code list are all retrievable through the interface (`omsys schema`, `omsys catalog`, `omsys backends`, `omsys errors`), so an agent never has to rely on what it remembers.
- **Determinism:** the same case file and environment give the same result and the same `run.json`, so agents can compare runs and retry safely.
- The principles of [0038](0038-natural-language-outside-core.md) and the limits of [0028](0028-resource-limits-and-no-command-execution.md) are unchanged: omsys never calls an LLM, never reports a number it did not compute, and bounds what agent-started runs can do.

## Consequences

- The agent loop is tested from the first milestone, while there is little code, instead of being retrofitted.
- JSON output, error codes and MCP tool definitions are versioned public interfaces; breaking them follows the same rules as breaking the schema ([0042](0042-versioning-and-releases.md)).
- The pull request template asks whether agent-facing behaviour changed.
- The milestone plan is revised accordingly ([roadmap](../roadmap.md)).
