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
| `check` | `case`, `backend`, `strict`, `wall_time` | Validates a case file without meshing or solving; with `backend`, also checks it against that backend and the limits, or, with `"auto"`, returns the backend a run would choose and why |
| `run` | `case`, `output`, `backend`, `wall_time`, `retry_alternatives` | Runs a case into a new run directory, with `run.json` and the report, and returns the backend, how [`"auto"`](cli.md#examples) chose it, and the verdict of each check after the solve |
| `dry_run` | `case`, `backend`, `wall_time` | [Counts a case's unknowns](cli.md#examples) without solving: the mesh's dimension, nodes and cells and the unknowns of each system, as the run would record them; leaves no run directory |
| `report` | `directory` | Writes a run's report again from its `run.json` |
| `query` | `run`, `kind`, `field`, `region`, `point`, `time` | [Queries a run's results](cli.md#querying-results): contents, statistics, a probe at a point, integrals, the convergence history and the checks after the solve |
| `verify` | `benchmark`, `output`, `backend`, `wall_time` | Runs a [verification benchmark](verification.md) and reports each rule as passed or failed, with the errors and rates measured |
| `compare` | `benchmark`, `output`, `backends`, `wall_time` | Runs a [verification benchmark](verification.md#comparing-backends) on two backends or more and reports what each measured side by side, with the spread between them |
| `schema` | `name`: `case`, `run`, `output`, `benchmark` or `manifest` | Returns a published schema |
| `catalog` | `name` | Lists the physics catalog, or returns one entry |
| `backends` | | Lists the backends and the mesher, with their manifests |
| `errors` | | Lists every error code, with how to fix it |

Each tool returns the same `omsys-output/v1` document as the matching [command](cli.md) with `--json`:

- `ok`;
- the command's `result`;
- `issues`, each with a stable [error code](errors.md).

A failed command is still a document, with `ok: false`, so the codes, pointers and fixes reach the agent. An error omsys did not expect is a document too, with `cli.unexpected_error`.

## Paths and limits

Paths are files on the machine running omsys; give absolute paths. Every run is bounded by the same [limits](configuration.md) as the command line. `wall_time`, such as `"10 min"` or a number of seconds, asks for less time than the limit; for `verify` and `compare` it bounds each level's run.

An agent's case file can name any file the user can read: a [material file](materials.md) by `$ref` is read as data, and a `.geo` geometry or `mesh.file` is opened by Gmsh, which runs the Gmsh script in it, including commands, with the user's rights ([ADR 0065](../adr/0065-trusted-input-files-and-whole-run-limits.md)). Give an agent this server only where it may read those files and run Gmsh scripts, or run omsys inside a container.
