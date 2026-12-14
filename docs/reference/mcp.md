# MCP server

`omsys mcp` serves the omsys commands as MCP tools over standard input and output, for AI agents ([ADR 0061](../adr/0061-mcp-server.md)). It needs the `mcp` extra: `pip install 'omsys[mcp]'`, which the pixi development environment already includes.

## Connecting a client

Configure your MCP client to start the server, for example:

```json
{
  "mcpServers": {
    "omsys": {"command": "omsys", "args": ["mcp"]}
  }
}
```

From a source checkout, use `pixi run omsys mcp` as the command and set its working folder to the checkout. Runs started without an `output` directory are written to `runs/` under the server's working folder.

## Tools

| Tool | Arguments | Does |
|---|---|---|
| `check` | `case`, `backend`, `strict` | Validates a case file without meshing or solving; with `backend`, also checks it against that backend and the limits |
| `run` | `case`, `output`, `backend` | Runs a case into a new run directory, with `run.json` and the report |
| `report` | `directory` | Writes a run's report again from its `run.json` |
| `verify` | `benchmark`, `output`, `backend` | Runs a [verification benchmark](verification.md) and reports each rule as passed or failed, with the errors and rates measured |
| `schema` | `name`: `case`, `run`, `output` or `benchmark` | Returns a published schema |
| `catalog` | `name` | Lists the physics catalog, or returns one entry |
| `backends` | | Lists the backends and the mesher, with their manifests |
| `errors` | | Lists every error code, with how to fix it |

Each tool returns the same `omsys-output/v1` document as the matching [command](cli.md) with `--json`:

- `ok`;
- the command's `result`;
- `issues`, each with a stable [error code](errors.md).

A failed command is still a document, with `ok: false`, so the codes, pointers and fixes reach the agent.

## Paths and limits

Paths are files on the machine running omsys; give absolute paths. Every run is bounded by the same [limits](configuration.md) as the command line.
