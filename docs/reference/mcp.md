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
| `dry_run` | `case`, `backend`, `wall_time` | [Counts a case's unknowns](cli.md#examples) without solving: the mesh's dimension, nodes and cells and the unknowns of each system, as the run would record them; also gives the `problem` in plain words with the total of each load, to compare with what was asked; leaves no run directory |
| `picture` | `run`, `field`, `block`, `component`, `time`, `view` | [Draws a result field](cli.md#pictures) and returns the PNG image beside the document |
| `report` | `directory` | Writes a run's report again from its `run.json` |
| `query` | `run`, `kind`, `block`, `field`, `region`, `point`, `points`, `start`, `end`, `samples`, `time` | [Queries a run's results](cli.md#querying-results): contents, statistics, values at points and along a line, integrals, the convergence history and the checks after the solve |
| `study` | `case`, `quantities`, `levels`, `ratio`, `output`, `backend`, `wall_time` | [Estimates the error of a case's mesh](cli.md#mesh-studies): solves it on coarser meshes too and returns, per quantity, the observed order, the extrapolated value and the grid convergence index, or why there is none |
| `sweep` | `case`, `vary`, `quantities`, `output`, `backend`, `wall_time` | [Solves a case for several values of its parameters](cli.md#sweeps) and returns each quantity at each point |
| `uncertainty` | `case`, `vary`, `quantities`, `samples`, `seed`, `output`, `backend`, `wall_time` | [Solves a case for samples of its uncertain parameters](cli.md#uncertainty) and returns the mean, spread, percentiles and correlations of each quantity |
| `optimise` | `case`, `vary`, `minimise`, `maximise`, `subject_to`, `runs`, `tolerance`, `output`, `backend`, `wall_time` | [Searches the parameters' values that make a result best](cli.md#optimisation) and returns the best point and every point solved |
| `verify` | `benchmark`, `output`, `backend`, `wall_time` | Runs a [verification benchmark](verification.md) and reports each rule as passed or failed, with the errors and rates measured |
| `compare` | `benchmark`, `output`, `backends`, `wall_time` | Runs a [verification benchmark](verification.md#comparing-backends) on two backends or more and reports what each measured side by side, with the spread between them |
| `start` | `file`, `command`, `output`, `backend`, `wall_time`, `retry_alternatives`, `quantities`, `levels`, `ratio`, `vary`, `samples`, `seed`, `minimise`, `maximise`, `subject_to`, `runs`, `tolerance` | Starts `run`, `verify`, `study`, `sweep`, `uncertainty` or `optimise` as a [job](cli.md#jobs) and returns at once with its name and directory |
| `status` | `job`, `wait` | Returns a job's state, step and, once it ended, its `outcome`, the document the command would have returned; `wait` returns as soon as the job ends. Without `job`, lists them all |
| `logs` | `job`, `file`, `lines` | Returns the end of one of a job's logs |
| `cancel` | `job` | Stops a job and its engines; the run directory stays |
| `schema` | `name`: `case`, `run`, `output`, `benchmark` or `manifest`; `at` | Returns a published schema, or the part at the JSON pointer `at`, such as `/geometry` |
| `inspect` | `file` | Lists the [domains and boundaries of a geometry](cli.md#examples): tags, sizes, extents, normals, and the regions that hold them |
| `examples` | `name`, `output` | Lists the [complete cases that ship with omsys](cli.md#examples), returns one, or writes its files into the folder `output` |
| `catalog` | `name` | Lists the physics catalog, or returns one entry |
| `backends` | | Lists the backends and the mesher, with their manifests |
| `errors` | | Lists every error code, with how to fix it |

Each tool returns the same `omsys-output/v1` document as the matching [command](cli.md) with `--json`:

- `ok`;
- the command's `result`;
- `issues`, each with a stable [error code](errors.md).

A failed command is still a document, with `ok: false`, so the codes, pointers and fixes reach the agent. An error omsys did not expect is a document too, with `cli.unexpected_error`.

Every argument is described in the tool's input schema. The schema lists the values of `query`'s `kind` and `schema`'s `name`. They are shown, not enforced: another value reaches omsys and is answered with a document and its code, such as `query.invalid_request` with the kinds there are.

## The agent loop

The server's instructions, which a client receives when it connects, give an agent this loop, which [omsys for AI agents](../agents/index.md) explains with worked transcripts:

1. Read `schema` and `catalog` before writing a case.
2. `check` the case, and fix each issue at its JSON pointer, using its alternatives.
3. `dry_run` the case to see its size.
4. `run` it. `backend` `"auto"` has omsys choose the backend, and `retry_alternatives` tries again after a failed solve.
5. `query` the run directory, starting with `checks`. Take numbers only from a run whose checks passed, and say which were not checked. Then ask for `stats`, `probe`, `line` or `integral`, or for the `history` of a state of a dynamic system, rather than estimating anything.

The tests run this loop as a scripted session: an in-process one with fake backends on every change, and one over standard input and output with the real engines on NAFEMS LE1.

## Long runs

A client stops waiting for a tool after a time of its own, often a minute or a few. For a `run` or `verify` that may take longer:

1. `start` it, with the same arguments, and keep the job's name.
2. Call `status` with a `wait` shorter than the client's own limit, such as `"45 s"`, until the state is no longer `running`. `logs` shows what the engine is writing; `cancel` stops it.
3. Read the job's `outcome` as the document of the command. `ok` at the top of a `status` document says only that the question was answered.

A `run` or `verify` still going when the client closes the connection, or when the server is told to end, is stopped with its engine, and its `run.json` says it was interrupted ([ADR 0097](../adr/0097-engines-end-with-omsys.md)). A run in time that kept a checkpoint can go on from there, with `continues` ([ADR 0134](../adr/0134-continuing-a-run.md)). A job outlives the server and the session that started it: another session finds it with `status` and no `job`.

## Paths and limits

Paths are files on the machine running omsys; give absolute paths. Every run is bounded by the same [limits](configuration.md) as the command line. `wall_time`, such as `"10 min"` or a number of seconds, asks for less time than the limit; for `verify` and `compare` it bounds each level's run.

An agent's case file can name any file the user can read: a [material file](materials.md) by `$ref` is read as data, and a `.geo` geometry or `mesh.file` is opened by Gmsh, which runs the Gmsh script in it, including commands, with the user's rights ([ADR 0065](../adr/0065-trusted-input-files-and-whole-run-limits.md)). Give an agent this server only where it may read those files and run Gmsh scripts, or run omsys inside a container.
