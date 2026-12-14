# 0065. Gmsh files and material paths are trusted input; limits bound the whole run

- Status: Accepted
- Date: 2026-12-14
- Refines: [0028](0028-resource-limits-and-no-command-execution.md), [0051](0051-backend-contract-v1.md), [0053](0053-limits-configuration.md), [0054](0054-gmsh-mesher.md), [0064](0064-material-files.md)

## Context

The review of milestone M1 found four places where the code and the decisions did not say the same thing.

- **Gmsh files can run commands.** [0028](0028-resource-limits-and-no-command-execution.md) says no case file can execute shell commands. [0054](0054-gmsh-mesher.md) opens `.geo` geometry with Gmsh, and opens `mesh.file` with Gmsh too. A Gmsh script can call `SystemCall`, and Gmsh reads any file it is given as a script when it does not know the format. So a case that names a `.geo` file, or a mesh file with a script in it, can run a command.
- **Material files can be anywhere.** [0064](0064-material-files.md) lets `$ref` be absolute or go up with `..`. Through the MCP server, an agent can name any YAML or JSON file the user can read.
- **Limits stopped only the engine.** [0053](0053-limits-configuration.md) bounds a run's wall time, but only the engine's `run` step had a time limit: meshing, and the steps around `run`, could take as long as they liked. Disk use was measured after each step, in the step's own directory, so a step could fill the disk before it ended.
- **Backend error codes had to be registered in the core.** [0051](0051-backend-contract-v1.md) lets backends report issues with their own codes, but the core looked every code up in its registry and failed on a code it did not know.

## Decision

### Gmsh files are trusted input

`.geo` files and `mesh.file` stay, and Gmsh opens them as before. They are kept because `.geo` is how many Gmsh users describe geometry, and scanning scripts for commands cannot be made complete. This amends [0028](0028-resource-limits-and-no-command-execution.md): the case file itself still cannot run commands, but a Gmsh file it names is run by Gmsh with the user's rights, like a script the user runs. A `.geo` file or a mesh file is trusted input: whatever Gmsh script it holds runs. The [command line](../reference/cli.md) and [MCP](../reference/mcp.md) pages say so. When the run's wall time is up, omsys stops the mesher's process group; a command that Gmsh started in that group stops with it, but one that leaves the group, for example by running in the background under a new session, is not stopped. The disk limit counts only the run directory, so it does not bound what such a command writes elsewhere, and the operating system allows it whatever the user's own rights allow.

### Material paths may leave the case's folder

[0064](0064-material-files.md) stands: a material file may be absolute or go up with `..`. The file is read as data and never run. A case can read any YAML or JSON file the user can read, and its values can appear in the run record and in errors. The [materials](../reference/materials.md) and [MCP](../reference/mcp.md) pages say so.

### Limits bound the whole run

- **Wall time:** a run's wall time, the limit or the shorter time asked for, runs from the moment the run starts. Every step gets what is left of it, with a short grace for the steps that only read files. The engine's `run` step gets what is left when it starts. A step still going when the time is up is stopped (`runner.timeout`). A run with no time left for the engine stops with `backend.timed_out`.
- **Requested wall time:** a run may ask for less time than the limit, as [0053](0053-limits-configuration.md) allows. `omsys run`, `omsys verify` and `omsys check --backend` take `--wall-time`, and the MCP `run`, `verify` and `check` tools take `wall_time`: a time such as `"10 min"`, or a number of seconds. For `verify` it bounds each level's run. More than the limit is refused (`limits.wall_time_exceeded`); a value that is not a positive time is `cli.invalid_wall_time`.
- **Disk:** the disk limit counts every file in the run directory. It is checked while each step runs, about once a second, and after it ends. A step that passes the limit is stopped (`limits.disk_exceeded`).
- A step stopped by omsys has no exit status in `run.json`; its issues say why.

### Backend codes need not be registered

An issue whose code the core does not know is accepted when it carries its severity, which every issue from a backend does. The code must still be of the form `area.name`. Codes from omsys itself are still looked up in the registry, so a misspelt code in omsys fails in its tests.

### Smaller changes to published surfaces

- **Contract:** `SICase.analysis` gives `steady` or `transient`, so the core and backends read the analysis from one place ([0051](0051-backend-contract-v1.md)).
- **Output schema:** `omsys-output/v1` allows a null `result` for `errors`, as for every other command, so an unexpected error in it is a valid document.
- **Case schema:** the description of `mesh.file` says Gmsh opens it, in place of "any format meshio reads", which omsys never did. No schema version change: the rules are the same.

## Consequences

- People and agents are told which inputs are trusted, instead of reading a rule the code does not keep.
- A run cannot pass its wall time or disk limit in any step, not only in the engine.
- A backend can add error codes without a change to the core.
- Case files from untrusted sources that name Gmsh files must be run inside a sandbox around omsys, such as a container. omsys does not provide one; backend container images are planned for M6.
