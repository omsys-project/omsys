"""Running a solver as a process in the backend's environment, and reading what it wrote.

The solver writes ``results.json`` and ``diagnostics.json`` into the native case
(``outputs``); ``run`` stops it at the wall time and leaves ``timed_out`` behind
(ADR 0057, ADR 0070).
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import time
from collections.abc import Iterable

from omsys.model.errors import Issue
from omsys.pipeline.interfaces import (
    CHECKPOINT_FILE,
    Diagnostics,
    EngineMessage,
    FieldInfo,
    NativeCase,
    ResultFile,
    Results,
    RunOutcome,
)

TIMED_OUT = "timed_out"
"""File ``run_solver`` leaves in the native case when it stopped the solver at the wall time."""


def run_solver(
    command: list[str], native: NativeCase, wall_time: float | None, fields: Iterable[str]
) -> RunOutcome:
    """Run ``command`` in the native case, its output in ``engine.log``, within ``wall_time``.

    Files of an earlier attempt are removed first: the listings, ``<field>.vtkhdf``
    for each of ``fields``, and the time-out marker.
    """
    log = native.directory / "engine.log"
    written = [f"{name}.vtkhdf" for name in fields]
    for stale in ("results.json", "diagnostics.json", CHECKPOINT_FILE, *written, TIMED_OUT):
        (native.directory / stale).unlink(missing_ok=True)
    start = time.monotonic()
    with log.open("wb") as out:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            cwd=native.directory,
            start_new_session=True,
        )
        try:
            exit_code = process.wait(timeout=wall_time)
        except subprocess.TimeoutExpired:
            _stop(process)
            exit_code = process.returncode
            (native.directory / TIMED_OUT).touch()
        except BaseException:
            _stop(process)
            raise
    return RunOutcome(exit_code=exit_code, wall_time=time.monotonic() - start, log=log)


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Stop the solver and every process in its session, MPI ranks included."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def collect_results(native: NativeCase) -> Results:
    """Return the result files the solver listed in ``results.json``."""
    listed = json.loads((native.directory / "results.json").read_text("utf-8"))
    return Results(
        files=[
            ResultFile(
                path=native.directory / entry["path"],
                format=entry["format"],
                fields=[FieldInfo(**f) for f in entry["fields"]],
            )
            for entry in listed["files"]
        ]
    )


def read_diagnostics(native: NativeCase, outcome: RunOutcome) -> Diagnostics:
    """Return the diagnostics the solver wrote, or what is known without them."""
    path = native.directory / "diagnostics.json"
    if path.is_file():
        return Diagnostics.from_json(path.read_bytes())
    if (native.directory / TIMED_OUT).is_file():
        message = "the run passed its wall-time limit and was stopped"
        return Diagnostics(
            converged=False,
            messages=[EngineMessage(severity="error", text=message)],
            issues=[Issue("backend.timed_out", "", message, fix=f"read the log {outcome.log}")],
        )
    message = "the solver wrote no diagnostics; see the engine log"
    return Diagnostics(converged=False, messages=[EngineMessage(severity="error", text=message)])
