# Configuration

omsys reads a user-level configuration file in TOML. It is the first of these that is set:

1. the file named by the environment variable `OMSYS_CONFIG`;
2. `$XDG_CONFIG_HOME/omsys/config.toml`;
3. `~/.config/omsys/config.toml`.

A missing file means every setting takes its default. An invalid file stops omsys with `config.*` [error codes](errors.md) that name each wrong setting.

## Limits

The `[limits]` table bounds every run this user starts, whether from the command line, the Python API or the MCP server ([ADR 0028](../adr/0028-resource-limits-and-no-command-execution.md), [ADR 0053](../adr/0053-limits-configuration.md)).

```toml
[limits]
ranks = 8            # MPI ranks per run
wall_time = "2 h"    # per run; a plain number is seconds
disk = "20 GB"       # written by one run; a plain number is bytes
jobs = 1             # runs going at the same time
```

| Setting | Default | Enforced |
|---|---|---|
| `ranks` | the number of CPUs | Before the run: a case asking for more ranks is rejected (`limits.ranks_exceeded`). |
| `wall_time` | `"24 h"` | The engine run is stopped when it passes the limit (`runner.timeout`). Asking for more is rejected before the run (`limits.wall_time_exceeded`). |
| `disk` | no limit | After each step: a run that has written more is stopped (`limits.disk_exceeded`). |
| `jobs` | `1` | Before the run: when as many runs are already going, it is rejected (`limits.too_many_jobs`). |

Sizes take the units `B`, `kB`, `MB`, `GB`, `TB` (powers of 1000) and `KiB`, `MiB`, `GiB`, `TiB` (powers of 1024). Times take any time unit, such as `s`, `min` or `h`.

Running jobs are counted with lock files in `$XDG_STATE_HOME/omsys/jobs` (by default `~/.local/state/omsys/jobs`). A job that ends without cleaning up frees its slot.
