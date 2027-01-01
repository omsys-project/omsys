# Configuration

omsys reads a user-level configuration file in TOML. It is the first of these that is set:

1. the file named by the environment variable `OMSYS_CONFIG`;
2. `$XDG_CONFIG_HOME/omsys/config.toml`;
3. `~/.config/omsys/config.toml`.

A missing file means every setting takes its default. An invalid file stops omsys with `config.*` [error codes](errors.md) that name each wrong setting.

## Limits

The `[limits]` table bounds every run this user starts, whether from the command line, the Python API or the MCP server ([ADR 0028](../adr/0028-resource-limits-and-no-command-execution.md), [ADR 0053](../adr/0053-limits-configuration.md), [ADR 0065](../adr/0065-trusted-input-files-and-whole-run-limits.md)).

```toml
[limits]
ranks = 8            # MPI ranks per run
wall_time = "2 h"    # per run; a plain number is seconds
disk = "20 GB"       # written by one run; a plain number is bytes
jobs = 1             # runs going at the same time
```

| Setting | Default | Enforced |
|---|---|---|
| `ranks` | the number of CPUs | Before the run: a case asking for more ranks is rejected (`limits.ranks_exceeded`). A [coupled](coupling.md) case asks for them twice, once for each solver. |
| `wall_time` | `"24 h"` | From the start of the run, over every step: meshing, the engine and the steps around it. A step still going when the time is up is stopped (`runner.timeout`). A run may ask for less with `--wall-time`; asking for more is rejected before the run (`limits.wall_time_exceeded`). |
| `disk` | no limit | Everything in the run directory, measured about once a second while each step runs and after it ends: a step that passes the limit is stopped (`limits.disk_exceeded`). |
| `jobs` | `1` | Before the run: when as many runs are already going, it is rejected (`limits.too_many_jobs`). |

Sizes take the units `B`, `kB`, `MB`, `GB`, `TB` (powers of 1000) and `KiB`, `MiB`, `GiB`, `TiB` (powers of 1024). Times take any time unit, such as `s`, `min` or `h`.

[Asynchronous jobs](cli.md#jobs) count like any run, and a job takes one slot for its whole life, also a verification with several levels. A job over the limit is refused, not queued ([ADR 0087](../adr/0087-asynchronous-jobs.md)).

Running jobs are counted with lock files in `$XDG_STATE_HOME/omsys/jobs` (by default `~/.local/state/omsys/jobs`). A job that ends without cleaning up frees its slot. The jobs started with `omsys start` are described in `omsys/started` beside it.
