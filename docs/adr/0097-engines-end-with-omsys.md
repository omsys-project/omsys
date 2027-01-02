# 0097. An engine ends when omsys ends, however it ends

- Status: Accepted
- Date: 2027-01-02
- Amends: [0052](0052-isolated-runner.md) (the worker's standard input), [0081](0081-stopping-engines-and-malformed-input.md) (what stops a step)
- Refines: [0060](0060-cli-commands.md), [0061](0061-mcp-server.md), [0084](0084-openfoam-backend.md)

## Context

[0081](0081-stopping-engines-and-malformed-input.md) has the runner stop the engine when a run is interrupted, and `omsys cancel` uses the same way. Both depend on omsys being there to do it. It was not in these cases ([#156](https://github.com/omsys-project/omsys/issues/156)):

- SIGTERM to `omsys run` ended the process at once. The worker and its engine went on, for OpenFOAM in a container, and `run.json` was not written.
- SIGKILL cannot be caught, so the same happened.
- The MCP server runs a tool in a thread, which no signal reaches. When its client closed the connection, the server waited for the solver; when it was told to end, the solver went on.

## Decision

- **SIGTERM is an interrupt.** Every command treats it as Ctrl-C: it stops the engine, writes `run.json` with `run.interrupted` and exits with 130. A job did so already.
- **The worker notices that omsys is gone.** Its standard input is a pipe which the runner holds open and never writes to. The system closes it however the runner ends. The worker then ends its step as if it had been sent SIGTERM, which stops the engine, and kills its own process group if that takes more than 5 s.
- **The MCP server stops its commands when it ends,** because the client closed the connection or because of SIGTERM. Every running step is interrupted in its own thread, and the server waits at most 10 s for the records to be written. A job started with `start` goes on, as [0087](0087-asynchronous-jobs.md) says.

## Alternatives rejected

- **Asking for the parent's process id at intervals.** The worker may be started through `pixi run`, so its parent is not omsys.
- **A signal from the system when the parent dies.** Linux has one and macOS does not.
- **Only catching SIGTERM.** A killed omsys, or one that runs out of memory, would still leave the engine running.

## Consequences

- After SIGKILL there is no `run.json`, since nothing is left to write it. The engine still stops.
- omsys looks at a running step every second, also when there is no disk limit to check, so an MCP server may take a second longer to end.
- An MCP client that closes the connection loses a run it was waiting for. A long run belongs in a job.
- A backend has nothing new to do: its `run` must stop its engine when it ends by any exception, as before.
