# omsys for AI agents

omsys gives an agent a way to answer engineering questions with numbers that solvers computed, not numbers the agent estimated. The agent formulates: it writes the case file and reads the results. The engines calculate. Every tool returns a document with stable error codes, so an agent can find and fix its own mistakes without a person in between ([ADR 0044](../adr/0044-simulator-for-agents.md)).

This page walks through the loop. Two worked transcripts show it end to end, recorded from real sessions:

- [From a question to a checked answer](transcripts/plate.md): a heat conduction case written from scratch, a mistake fixed from `check`, then a dry run, a run and queries.
- [A refusal, a choice and a verification](transcripts/le1.md): NAFEMS LE1 asked of an engine that cannot run it, then run on the backend omsys chooses, and verified against its published value.

## Connect

Start the MCP server with `omsys mcp`, as the [MCP server page](../reference/mcp.md) shows. When an agent connects, the server sends instructions that summarise this page. Every tool describes its arguments in its input schema. An agent without MCP can use the [command line](../reference/cli.md) with `--json`: each command prints the same document as its tool returns.

## Discover

- `backends` lists the installed engines, with what each can do (its capability manifest), and whether its environment starts.
- `examples` lists complete cases, one for each way of giving a geometry: a built-in shape, shapes combined, a `.geo` file and a STEP file. With a `name`, it returns one; with `output`, it writes its files, ready to run.
- `schema` returns the case-file schema, `omsys/v0.1`, with a description of each part. It is long: give `at`, a JSON pointer such as `/geometry`, for one part.
- `catalog` lists the physics. With a `name`, it returns one entry: its equation, assumptions, parameters, boundary conditions, result fields and examples. The [physics catalog](../reference/catalog/index.md) shows the same entries.
- `errors` lists every error code, with how to fix it.

Start from an example, and read the catalog entry and the parts of the schema you need before writing a case. The shipped [benchmarks](../reference/benchmarks/index.md) are working cases to start from.

## Write

A case file is YAML (or JSON) following the schema. Write every quantity with its unit, such as `10 cm`, `20 degC` or `210 GPa`; omsys converts them to SI and checks each against the dimension its place needs. A bare number is read as SI, and `check` with `strict` warns about each one. A load or a condition may be a formula in space and time ([expressions](../reference/expressions.md)), and a material may be read from a file ([materials](../reference/materials.md)). Name regions and boundaries as the geometry defines them: a rectangle's edges are `xmin`, `xmax`, `ymin` and `ymax`, and a `.geo` file names its own physical groups. A STEP file names nothing: `inspect` it to see its faces, with their tags, sizes and normals, and select them under `regions`. `inspect` the case then, to see that each region holds the faces you meant. Lengths in a `.geo` file are in metres; a STEP file states its own unit, which omsys converts.

Make the mesh fine only where the solution changes quickly, such as at a hole, a wall or a clamped edge:

```yaml
mesh:
  generator: gmsh
  size: 10 mm
  refine:
    - {near: hole, size: 1 mm, distance: 20 mm}
```

The size is 1 mm on the region `hole` and grows evenly to 10 mm at 20 mm from it ([ADR 0101](../adr/0101-finer-mesh-near-regions.md)).

## Check and fix

`check` validates the case without meshing or solving. With `backend`, it also checks the case against that engine and the user's limits; with `"auto"`, it returns the backend a run would choose, and why. Each issue has:

- `code`, stable across versions, listed by `errors`;
- `pointer`, a JSON pointer to the place in the case file;
- `found` and `alternatives` where there were choices, such as the region names that exist;
- `fix`, what to change.

Fix each error at its pointer and check again until `ok` is true. Warnings do not stop a run, but read them: one such as `model.not_portable` means the case will not run elsewhere unchanged.

A refusal from a backend names the installed backends that can run the case. Use one of them, or `"auto"`.

## Size and run

`dry_run` meshes the case and has the backend count the unknowns of each system, without solving. It shows whether a refinement is affordable before paying for it.

`run` validates, meshes, solves and writes a run directory with `run.json` and a report ([run directory](../reference/run-record.md)). Useful arguments:

- `backend`: `"auto"` chooses by explicit rules recorded in `run.json`.
- `wall_time`: ask for less than the user's limit.
- `retry_alternatives`: after a failed solve, try the solver settings the case leaves open, then, with `"auto"`, the other backends. Every attempt is recorded.
- `continues`: the directory of an earlier run of this case in time, to go on from its latest checkpoint. Give a long case `checkpoints: { every: ... }` under `solver.time`, so that a run stopped at its wall time is not lost.

A solve may outlast the time your client waits for a tool. `start` runs `run` or `verify` as a job and returns at once; `status` with a `wait` follows it, `logs` shows what the engine writes, and `cancel` stops it ([long runs](../reference/mcp.md#long-runs)). The finished job's `outcome` is the document `run` would have returned.

Limits on processes, wall time and disk come from the user's [configuration](../reference/configuration.md), not from the agent. A run over them is refused with its own code.

## Read the answer

`query` answers questions about a run directory from omsys's own reading of the result files:

- `checks`: did the solver converge, and do the balances close (energy, force, or the mass and momentum of a flow)? Ask this first. Take numbers only from a run whose checks passed, and say which checks were not made.
- `contents`: the fields, their components and times, and the mesh's regions.
- `stats`, `probe`, `line` and `integral`: the minimum and maximum with where they are, the value at points, the values along a line, and integrals over a region or boundary.
- `convergence`: the solver's history, also for a failed run.

Report the numbers as the documents give them, with their units and the run directory. Never round them into something else, and never present a number of your own as a result.

## Verify

A run answers the question asked. A benchmark says whether the engine is right. `verify` runs a [verification benchmark](../reference/verification.md) and judges each of its rules against the exact solution or the published values, at every refinement level. `compare` runs a benchmark on several engines and reports their results side by side, with the spread between them. When a question resembles a shipped benchmark, verifying it first shows how far the engines can be trusted for it.

## Recording the transcripts

`pixi run agent-transcripts` records both transcripts again, from real sessions with `omsys mcp` on the installed engines; it needs the `gmsh`, `fenicsx` and `mfem` environments. The script sets the calls and the words between them; the documents are what the tools returned. The tests check that each recorded call and document still follows the published schemas.
