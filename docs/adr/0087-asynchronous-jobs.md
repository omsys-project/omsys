# 0087. Asynchronous jobs

- Status: Accepted
- Date: 2027-01-01
- Refines: [0027](0027-ai-agents-first-class.md), [0053](0053-limits-configuration.md), [0060](0060-cli-commands.md), [0061](0061-mcp-server.md)

## Context

`omsys run` and the MCP tool `run` return when the solve ends. An MCP client stops waiting for a tool after a time of its own, and a run that outlasts it is lost to the agent. [0027](0027-ai-agents-first-class.md) promises a job handle with status, logs and cancel; milestone task M5-5 adds it. The coupled acceptance case of M5 is a benchmark, started and followed as a job.

[0053](0053-limits-configuration.md) set the default number of concurrent runs to 1 "until asynchronous jobs exist".

## Decision

Four commands, each with `--json` and an MCP tool of the same name:

- **`start COMMAND FILE`** starts `run` or `verify`, with that command's own options, and returns the job's name and the directory it writes into.
- **`status [JOB] [--wait TIME]`** returns the job's state, the step it is at and, once it ended, its `outcome`: the whole document the command would have returned. `--wait` returns as soon as the job ends, or after the time given, at most an hour. Without a job, it lists them all.
- **`logs JOB [--file NAME] [--lines N]`** returns the end of one of the job's logs, by default the one written to last, and the names of the others.
- **`cancel JOB`** stops the job and its engines, and returns once it has stopped.

**A job is a process, not a thread of the server.** It runs the same function as the command line, in a session of its own, so it outlives the client, the server or the terminal that started it. There is no daemon.

**A job is a folder** in `$XDG_STATE_HOME/omsys/started`. The process holds a lock there for as long as it lives. A process that was killed has freed it, so its job is reported as `lost` and never as running. The process id is used only to send the signal of `cancel`, and only while the lock is held.

**The states** are `running`, `finished`, `cancelled` and `lost`. A run that failed is `finished`: its outcome has `ok: false` and the issues. `status` itself succeeds, since it answered the question. The two are kept apart so an agent does not take a failed run for a failed query.

**`start` returns once the job holds one of the user's job slots.** A job over `limits.jobs` is refused at once with `limits.too_many_jobs` and leaves nothing behind. Jobs are not queued. A job holds one slot for its whole life, also a verification that runs one case per refinement level.

**`limits.jobs` stays 1 by default.** A solve may take every core and most of the memory, and omsys does not yet know how much. Whoever wants more sets it in the configuration.

**`cancel` interrupts the job as Ctrl-C would**, so it stops its engines and writes its `run.json` ([0081](0081-stopping-engines-and-malformed-input.md)). The run directory stays. Cancelling a job that has ended is a warning.

## Alternatives rejected

- **The tasks of the MCP protocol.** They would serve MCP clients only, and the same capability has to be reachable through the command line.
- **Jobs as threads of the MCP server.** They would die with the client's session.
- **A queue.** It needs a process that outlives every command, and an agent can start the next job itself when `status` says the first has ended.
- **`start` for every command.** The others answer in seconds. `compare` may be added when someone needs it.

## Consequences

- An agent can start a solve, do something else, and come back to it from another session.
- Job folders are small and are not deleted by omsys. Removing one that is not running loses nothing but the job's entry; the run directory is elsewhere.
- A job runs on the machine where it was started. Schedulers stay out of scope ([0040](0040-out-of-scope-platform-services.md)).
