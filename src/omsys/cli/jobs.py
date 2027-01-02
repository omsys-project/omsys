"""Asynchronous jobs: a run or a verification in a process of its own (ADR 0027, ADR 0087).

``start`` launches ``python -m omsys.cli.jobs FOLDER LOCK``, which calls the same command
function as the CLI and outlives the process that started it. A job is a folder in the
user's state directory::

    JOB/
      job.json       what was asked, and where it writes; written by ``start``
      lock           held by the job's process for as long as it lives
      ready.json     its process id, once it holds a job slot
      cancel         there once the job was asked to stop
      outcome.json   the command's ``omsys-output/v1`` document, once it ended
      log.txt        the process's own output

A process that dies frees its lock, so a job that was killed is told from one that runs
without a daemon and without trusting a process id.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

from omsys.model.errors import ErrorCode, Issue, register
from omsys.pipeline.internal.limits import TooManyJobs, holding_slot, load_limits, state_dir

from .stopping import interrupt

State = Literal["running", "finished", "cancelled", "lost"]
"""``finished``: the command ended and its document is the job's ``outcome``, whatever it
says. ``lost``: the process ended without leaving one."""

WORKER: tuple[str, ...] = (sys.executable, "-m", "omsys.cli.jobs")
"""The command a job's process is started with; the job's folder follows."""

START_TIMEOUT = 60.0
"""Seconds a job's process may take to claim its slot."""
CANCEL_TIMEOUT = 30.0
"""Seconds ``cancel`` waits for a job to stop its engines and write its record."""
POLL = 0.1
"""Seconds between two looks at a job."""
MAX_WAIT = 3600.0
"""The longest ``status`` waits for a job to end, in seconds."""
TAIL = 1_000_000
"""The most bytes read from the end of a log."""
MAX_LINES = 1000

_ID = re.compile(r"^[A-Za-z0-9_.-]+$")


class JobError(Exception):
    """A job could not be started or found; ``issue`` says why."""

    def __init__(self, issue: Issue) -> None:
        """Keep the issue."""
        super().__init__(issue.message)
        self.issue = issue


def jobs_dir() -> Path:
    """Return the folder that holds the user's jobs."""
    return state_dir() / "started"


def _write(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _read(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


# --- start -------------------------------------------------------------------------------


def start(command: str, file: Path, directory: Path, options: dict[str, Any]) -> dict[str, Any]:
    """Start ``command`` on ``file`` into ``directory``; return the job's status.

    Returns once the job's process holds one of the user's job slots, so a job over the
    limit is refused here with ``limits.too_many_jobs`` and leaves nothing behind.
    """
    name = f"{re.sub(r'[^A-Za-z0-9_-]', '_', file.stem)}-{uuid.uuid4().hex[:8]}"
    folder = jobs_dir() / name
    folder.mkdir(parents=True)
    _write(
        folder / "job.json",
        {
            "job": name,
            "command": command,
            "file": str(file.absolute()),
            "directory": str(directory.absolute()),
            "options": options,
            "started": dt.datetime.now(dt.UTC).isoformat(),
        },
    )
    with (folder / "log.txt").open("wb") as log, (folder / "lock").open("wb") as lock:
        # Taken here and handed over, so the job is never seen without its lock.
        fcntl.flock(lock, fcntl.LOCK_EX)
        process = subprocess.Popen(
            [*WORKER, str(folder), str(lock.fileno())],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            pass_fds=(lock.fileno(),),
            start_new_session=True,  # it outlives this process and its terminal
        )
    end = time.monotonic() + START_TIMEOUT
    while not (folder / "ready.json").is_file():
        ended = process.poll() is not None
        if (folder / "ready.json").is_file():
            break
        if not ended and time.monotonic() < end:
            time.sleep(POLL / 2)
            continue
        if not ended:
            process.kill()
            process.wait()
        refused = (_read(folder / "outcome.json") or {}).get("issues") or []
        said = (folder / "log.txt").read_text("utf-8", errors="replace").strip().splitlines()
        shutil.rmtree(folder, ignore_errors=True)
        if refused:
            raise JobError(Issue(**_issue_fields(refused[0])))
        why = said[-1] if said else "it said nothing"
        raise JobError(Issue("job.not_started", "", f"the job's process did not start: {why}"))
    return describe(name)


def _issue_fields(issue: dict[str, Any]) -> dict[str, Any]:
    fields = dict(issue)
    if "alternatives" in fields:
        fields["alternatives"] = tuple(fields["alternatives"])
    return fields


# --- status, logs, cancel ----------------------------------------------------------------


def _folder(job: str) -> Path:
    folder = jobs_dir() / job
    if _ID.match(job) and (folder / "job.json").is_file():
        return folder
    known = tuple(j["job"] for j in listed()[:10])
    raise JobError(
        Issue(
            "job.unknown",
            "",
            f"there is no job {job!r}",
            found=job,
            alternatives=known,
            fix="`omsys status` without a job lists them",
        )
    )


def _alive(folder: Path) -> bool:
    """Return whether the job's process still holds its lock."""
    try:
        with (folder / "lock").open("rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    return False


def _state(folder: Path) -> tuple[State, dict[str, Any] | None]:
    alive = _alive(folder)  # before the outcome: one that ends in between has left it
    outcome = _read(folder / "outcome.json")
    if outcome is not None:
        return ("cancelled" if outcome.pop("cancelled", False) else "finished"), outcome
    return ("running" if alive else "lost"), None


def _steps(directory: Path) -> list[Path]:
    """Return the step folders under a run's or a verification's directory, oldest first."""
    found = [p for p in directory.glob("**/steps/*/[0-9]*-*") if p.is_dir()]
    return sorted(found, key=lambda p: (p.stat().st_mtime, p.name))


def describe(job: str) -> dict[str, Any]:
    """Return a job's state, where it writes, its current step and its outcome."""
    folder = _folder(job)
    asked = _read(folder / "job.json") or {}
    state, outcome = _state(folder)
    directory = Path(asked["directory"])
    step = None
    if state == "running":
        steps = _steps(directory)
        if steps:
            step = f"{steps[-1].parent.name}.{steps[-1].name.partition('-')[2]}"
    ended = (outcome or {}).pop("ended", None)
    began = dt.datetime.fromisoformat(asked["started"])
    until = dt.datetime.fromisoformat(ended) if ended else dt.datetime.now(dt.UTC)
    return {
        "job": job,
        "state": state,
        "command": asked["command"],
        "file": asked["file"],
        "directory": asked["directory"],
        "started": asked["started"],
        "ended": ended,
        "seconds": None if state == "lost" else max((until - began).total_seconds(), 0.0),
        "step": step,
        "outcome": outcome,
    }


def listed() -> list[dict[str, Any]]:
    """Return every job of this user, the newest first, without outcomes."""
    found = []
    for path in jobs_dir().glob("*/job.json"):
        asked = _read(path)
        if asked is None:
            continue
        found.append(
            {key: asked[key] for key in ("job", "command", "file", "directory", "started")}
            | {"state": _state(path.parent)[0]}
        )
    return sorted(found, key=lambda j: j["started"], reverse=True)


def status(job: str, wait: float = 0.0) -> dict[str, Any]:
    """Return a job's status, after waiting up to ``wait`` seconds for it to end."""
    end = time.monotonic() + wait
    folder = _folder(job)
    while _state(folder)[0] == "running" and time.monotonic() < end:
        time.sleep(min(POLL, max(end - time.monotonic(), 0.0)))
    return describe(job)


def _logs(folder: Path, directory: Path) -> list[tuple[str, Path]]:
    """Return the job's logs by name, oldest first: its own, each step's and the engines'."""
    paths = [*directory.glob("**/steps/*/*/log.txt"), *directory.glob("**/native*/**/*.log")]
    paths = sorted((p for p in paths if p.is_file()), key=lambda p: p.stat().st_mtime)
    return [
        ("job", folder / "log.txt"),
        *((p.relative_to(directory).as_posix(), p) for p in paths),
    ]


def logs(job: str, file: str | None = None, lines: int = 50) -> dict[str, Any]:
    """Return the last ``lines`` of one of a job's logs, and the names of the others.

    Without ``file``, the log written to last that is not empty.
    """
    folder = _folder(job)
    described = describe(job)
    found = _logs(folder, Path(described["directory"]))
    by_name = dict(found)
    if file is None:
        written = [name for name, path in found if path.is_file() and path.stat().st_size]
        file = written[-1] if written else "job"
    elif file not in by_name:
        raise JobError(
            Issue(
                "job.unknown_log",
                "",
                f"the job {job!r} has no log {file!r}",
                found=file,
                alternatives=tuple(by_name),
                fix="give one of the names in `alternatives`",
            )
        )
    text, whole = _tail(by_name[file])
    shown = text.splitlines()
    return {
        "job": job,
        "state": described["state"],
        "file": file,
        "lines": shown[-lines:],
        "truncated": not whole or len(shown) > lines,
        "files": [
            {"file": name, "bytes": path.stat().st_size if path.is_file() else 0}
            for name, path in found
        ],
    }


def _tail(path: Path) -> tuple[str, bool]:
    """Return the end of a file, at most ``TAIL`` bytes, and whether that is all of it."""
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(size - TAIL, 0))
            return handle.read().decode("utf-8", errors="replace"), size <= TAIL
    except FileNotFoundError:
        return "", True


def cancel(job: str) -> tuple[dict[str, Any], list[Issue]]:
    """Ask a job to stop, wait until it has, and return its status."""
    folder = _folder(job)
    if _state(folder)[0] != "running":
        described = describe(job)
        return described, [
            Issue("job.already_ended", "", f"the job {job!r} had already ended", found=job)
        ]
    (folder / "cancel").touch()
    process = (_read(folder / "ready.json") or {}).get("process")
    if isinstance(process, int) and _alive(folder):  # its lock is held, so the id is still its own
        with contextlib.suppress(ProcessLookupError):
            os.kill(process, signal.SIGTERM)
    described = status(job, wait=CANCEL_TIMEOUT)
    if described["state"] == "running":
        return described, [
            Issue(
                "job.still_stopping",
                "",
                f"the job {job!r} was asked to stop and has not after {CANCEL_TIMEOUT:g} s",
                found=job,
                fix="ask for its `status` again",
            )
        ]
    return described, []


# --- the job's own process ---------------------------------------------------------------


def main(argv: Sequence[str]) -> int:
    """Run the job in the folder ``argv[0]``, holding its lock, the open file ``argv[1]``."""
    from . import commands, output_document
    from .commands import Outcome

    folder = Path(argv[0])
    asked = _read(folder / "job.json")
    if asked is None:
        print(f"{folder} holds no job", file=sys.stderr)
        return 2
    command, options = asked["command"], asked["options"]
    calls: dict[str, Callable[..., Outcome]] = {
        "run": commands.run,
        "verify": commands.verify,
        "study": commands.study,
        "sweep": commands.sweep,
        "uncertainty": commands.uncertainty,
        "optimise": commands.optimise,
    }
    call = calls[command]
    with os.fdopen(int(argv[1]), "wb") as lock:
        os.set_inheritable(lock.fileno(), False)  # an engine left behind is not the job
        cancelled = False
        try:
            with holding_slot(load_limits()):
                signal.signal(signal.SIGTERM, interrupt)
                _write(folder / "ready.json", {"process": os.getpid()})
                if (folder / "cancel").exists():  # asked before there was a process to tell
                    raise KeyboardInterrupt
                outcome = call(Path(asked["file"]), output=Path(asked["directory"]), **options)
        except TooManyJobs as err:
            outcome = Outcome(None, [err.issue])
        except KeyboardInterrupt:
            cancelled = (folder / "cancel").exists()
            outcome = Outcome(None, [Issue("run.interrupted", "", f"the {command} was stopped")])
        except Exception as err:  # as the command line reports it
            outcome = Outcome(None, [commands.unexpected(command, err)])
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        document = output_document(command, outcome.result, outcome.issues)
        ended = dt.datetime.now(dt.UTC).isoformat()
        _write(folder / "outcome.json", {**document, "ended": ended, "cancelled": cancelled})
    return 0


register(
    ErrorCode(
        "job.unknown",
        "error",
        "There is no job with this name.",
        "Use a name `omsys status` lists.",
    ),
    ErrorCode(
        "job.unknown_log",
        "error",
        "The job has no log with this name.",
        "Use one of the names in `alternatives`.",
    ),
    ErrorCode(
        "job.unknown_command",
        "error",
        "Only a command that solves can be started as a job.",
        "Start `run`, `verify`, `study`, `sweep`, `uncertainty` or `optimise`; the other "
        "commands answer at once, and `compare` cannot be a job.",
    ),
    ErrorCode(
        "job.invalid_request",
        "error",
        "A job command was given a value it cannot use.",
        "Give a value of the kind in `expected`.",
    ),
    ErrorCode(
        "job.not_started",
        "error",
        "The process of a job ended, or did nothing, before the job began.",
        "Report it as a fault in omsys, with the message.",
    ),
    ErrorCode(
        "job.already_ended",
        "warning",
        "The job to cancel had already ended, so nothing was stopped.",
        "Read its outcome with `omsys status`.",
    ),
    ErrorCode(
        "job.still_stopping",
        "warning",
        "The job was asked to stop and is still stopping its engines.",
        "Ask for its status again.",
    ),
)


if __name__ == "__main__":
    from omsys.cli import jobs

    sys.exit(jobs.main(sys.argv[1:]))
