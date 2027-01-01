"""User-level resource limits, enforced before and during a run (ADR 0028, ADR 0053).

Limits are read from the ``[limits]`` table of the user's configuration file:
``$OMSYS_CONFIG`` if set, else ``$XDG_CONFIG_HOME/omsys/config.toml`` (by default
``~/.config/omsys/config.toml``). Missing keys take the defaults below.

.. code-block:: toml

    [limits]
    ranks = 8            # MPI ranks per run
    wall_time = "2 h"    # per run; a number is seconds
    disk = "20 GB"       # written by one run; a number is bytes
    jobs = 1             # runs at the same time
"""

from __future__ import annotations

import fcntl
import math
import os
import re
import tomllib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.units import UnitError, quantity_to_si
from omsys.pipeline.interfaces import Resources

DEFAULT_WALL_TIME = 24 * 3600.0
"""Seconds; a run that has not finished in a day is stopped unless the user says so."""


@dataclass(frozen=True)
class Limits:
    """The limits that apply to every run started by this user."""

    ranks: int
    wall_time: float
    """Seconds."""
    disk: int | None
    """Bytes a run may write; None for no limit."""
    jobs: int

    @classmethod
    def defaults(cls) -> Limits:
        """Return the limits used when the configuration says nothing."""
        return cls(ranks=os.cpu_count() or 1, wall_time=DEFAULT_WALL_TIME, disk=None, jobs=1)


class ConfigError(Exception):
    """The configuration file is invalid; ``issues`` say where."""

    def __init__(self, issues: list[Issue]) -> None:
        """Keep the issues found."""
        super().__init__("; ".join(issue.message for issue in issues))
        self.issues = issues


def config_path() -> Path:
    """Return the path of the user's configuration file, which need not exist."""
    explicit = os.environ.get("OMSYS_CONFIG")
    if explicit:
        return Path(explicit)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "omsys" / "config.toml"


def state_dir() -> Path:
    """Return the directory where omsys keeps per-user state, such as running jobs."""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "omsys"


_BYTE_UNITS = {"B": 1} | {
    unit: base**power
    for power, (si, iec) in enumerate(zip("kMGT", "KMGT", strict=True), start=1)
    for unit, base in ((f"{si}B", 1000), (f"{iec}iB", 1024))
}
"""SI sizes (kB, MB, GB, TB) and IEC sizes (KiB, MiB, GiB, TiB), as documented."""
_BYTES = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(" + "|".join(_BYTE_UNITS) + r")\s*$")


def _invalid(key: str, message: str, expected: str, found: Any) -> Issue:
    return Issue(
        "config.invalid_value",
        f"/limits/{key}",
        f"limits.{key}: {message}",
        expected=expected,
        found=repr(found),
    )


def _bytes(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return int(value)
    if isinstance(value, str) and (match := _BYTES.match(value)):
        number, unit = match.groups()
        result: float = float(number) * _BYTE_UNITS[unit]
        if result >= 1:
            return math.floor(result)
    raise ValueError(value)


def parse_limits(table: Any) -> Limits:
    """Read a ``[limits]`` table; ConfigError lists every invalid value."""
    defaults = Limits.defaults()
    if table is None:
        return defaults
    if not isinstance(table, dict):
        raise ConfigError(
            [Issue("config.invalid_value", "/limits", "limits must be a table", expected="table")]
        )
    issues: list[Issue] = []
    for key in sorted(set(table) - {"ranks", "wall_time", "disk", "jobs"}):
        issues.append(
            Issue(
                "config.unknown_key",
                f"/limits/{key}",
                f"limits has no setting {key!r}",
                found=key,
                alternatives=("disk", "jobs", "ranks", "wall_time"),
            )
        )

    def positive_int(key: str, default: int) -> int:
        value = table.get(key, default)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            return value
        issues.append(_invalid(key, "must be a whole number of at least 1", "integer ≥ 1", value))
        return default

    ranks = positive_int("ranks", defaults.ranks)
    jobs = positive_int("jobs", defaults.jobs)
    wall_time = defaults.wall_time
    if "wall_time" in table:
        try:
            wall_time = quantity_to_si(table["wall_time"], "time")
            if not wall_time > 0 or not math.isfinite(wall_time):
                raise ValueError(wall_time)
        except (UnitError, TypeError, ValueError):
            issues.append(
                _invalid("wall_time", "must be a positive time", 'e.g. "2 h"', table["wall_time"])
            )
    disk = defaults.disk
    if "disk" in table:
        try:
            disk = _bytes(table["disk"])
        except ValueError:
            issues.append(
                _invalid("disk", "must be a positive size", 'e.g. "20 GB"', table["disk"])
            )
    if issues:
        raise ConfigError(issues)
    return Limits(ranks=ranks, wall_time=wall_time, disk=disk, jobs=jobs)


def load_limits(path: Path | None = None) -> Limits:
    """Read the limits from the configuration file; defaults if it does not exist."""
    path = path or config_path()
    try:
        text = path.read_text("utf-8")
    except FileNotFoundError:
        return Limits.defaults()
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise ConfigError(
            [Issue("config.invalid_toml", "", f"{path}: {err}", fix="fix the TOML syntax")]
        ) from None
    return parse_limits(data.get("limits"))


def check_resources(
    requested: Resources,
    limits: Limits,
    *,
    requested_wall_time: float | None = None,
    solvers: int = 1,
) -> tuple[Resources, list[Issue]]:
    """Check a run's resources against the limits; return what the run gets.

    A coupled run has two ``solvers`` at once, each on the ranks the case asks for.
    """
    issues: list[Issue] = []
    ranks = requested.ranks * solvers
    if ranks > limits.ranks:
        issues.append(
            Issue(
                "limits.ranks_exceeded",
                "/resources/ranks",
                f"the case asks for {requested.ranks} MPI ranks"
                + (f" for each of its {solvers} solvers" if solvers > 1 else "")
                + f"; the limit is {limits.ranks}",
                expected=f"at most {limits.ranks}",
                found=str(ranks),
            )
        )
    wall_time = limits.wall_time
    if requested_wall_time is not None:
        if requested_wall_time > limits.wall_time:
            issues.append(
                Issue(
                    "limits.wall_time_exceeded",
                    "",
                    f"a wall time of {requested_wall_time:g} s was asked for; "
                    f"the limit is {limits.wall_time:g} s",
                    expected=f"at most {limits.wall_time:g} s",
                    found=f"{requested_wall_time:g} s",
                )
            )
        wall_time = min(requested_wall_time, limits.wall_time)
    return requested.model_copy(update={"wall_time": wall_time}), issues


def directory_size(path: Path) -> int:
    """Return the bytes in the files under ``path``, without following links."""
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).lstat().st_size
            except FileNotFoundError:
                continue
    return total


def check_disk(directory: Path, limits: Limits) -> list[Issue]:
    """Check what a run has written so far against the disk limit."""
    if limits.disk is None:
        return []
    used = directory_size(directory)
    if used <= limits.disk:
        return []
    return [
        Issue(
            "limits.disk_exceeded",
            "",
            f"the run wrote {used} bytes in {directory}; the limit is {limits.disk}",
            expected=f"at most {limits.disk} bytes",
            found=str(used),
        )
    ]


class TooManyJobs(Exception):
    """No job slot is free; ``issue`` has the code ``limits.too_many_jobs``."""

    def __init__(self, issue: Issue) -> None:
        """Keep the issue."""
        super().__init__(issue.message)
        self.issue = issue


def _held(lock: Path) -> bool:
    """Return whether another process holds the lock file; remove it if not."""
    try:
        handle = lock.open("a")
    except FileNotFoundError:
        return False
    with handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        lock.unlink(missing_ok=True)  # left by a job that ended without cleaning up
        return False


_HELD: ContextVar[Path | None] = ContextVar("held job slot", default=None)
"""The slot :func:`holding_slot` holds for the runs started inside it."""


@contextmanager
def holding_slot(limits: Limits, directory: Path | None = None) -> Iterator[Path]:
    """Hold one slot for everything in the block: runs inside it take no other (ADR 0087)."""
    with job_slot(limits, directory) as slot:
        token = _HELD.set(slot)
        try:
            yield slot
        finally:
            _HELD.reset(token)


@contextmanager
def job_slot(limits: Limits, directory: Path | None = None) -> Iterator[Path]:
    """Hold one of the ``limits.jobs`` slots while the block runs.

    A slot is a lock file held by this process, so a job that dies frees its slot.
    Inside :func:`holding_slot`, the slot is the one already held.
    """
    held = _HELD.get()
    if held is not None:
        yield held
        return
    directory = directory or state_dir() / "jobs"
    directory.mkdir(parents=True, exist_ok=True)
    guard_path = directory / ".guard"
    with guard_path.open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)  # count and claim atomically
        running = sum(_held(lock) for lock in directory.glob("job-*.lock"))
        if running >= limits.jobs:
            raise TooManyJobs(
                Issue(
                    "limits.too_many_jobs",
                    "",
                    f"{running} runs are already going; the limit is {limits.jobs}",
                    expected=f"at most {limits.jobs}",
                    found=str(running + 1),
                    fix="wait for a run to finish, or raise `jobs` under [limits]",
                )
            )
        lock = directory / f"job-{os.getpid()}-{uuid.uuid4().hex}.lock"
        handle: IO[str] = lock.open("w")
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        yield lock
    finally:
        lock.unlink(missing_ok=True)
        handle.close()


register(
    ErrorCode(
        "limits.ranks_exceeded",
        "error",
        "The case asks for more MPI ranks than the user's limits allow.",
        "Lower `resources.ranks`, or raise `ranks` under [limits] in the configuration.",
    ),
    ErrorCode(
        "limits.wall_time_exceeded",
        "error",
        "The wall time asked for is above the user's limit.",
        "Ask for less, or raise `wall_time` under [limits] in the configuration.",
    ),
    ErrorCode(
        "limits.disk_exceeded",
        "error",
        "The run wrote more to disk than the user's limit allows, and was stopped.",
        "Make the case smaller, or raise `disk` under [limits] in the configuration.",
    ),
    ErrorCode(
        "limits.too_many_jobs",
        "error",
        "As many runs as the user's limit allows are already going.",
        "Wait for a run to finish, or raise `jobs` under [limits] in the configuration.",
    ),
    ErrorCode(
        "config.invalid_toml",
        "error",
        "The omsys configuration file is not valid TOML.",
        "Fix the syntax; the message gives the line.",
    ),
    ErrorCode(
        "config.invalid_value",
        "error",
        "A setting in the omsys configuration file has an invalid value.",
        "Give a value of the kind in `expected`.",
    ),
    ErrorCode(
        "config.unknown_key",
        "error",
        "The omsys configuration file has a setting omsys does not know.",
        "Remove it, or correct its name (see `alternatives`).",
    ),
)
