"""Isolated runner: run backend steps in another process or environment (ADR 0012, ADR 0052).

Each step is one worker process, started with an environment's command prefix
(for example ``pixi run -e fenicsx python``). The request and response are JSON
files in a step directory; the worker's output goes to a log file beside them.
:class:`RemoteBackend` implements the backend contract by running every step this
way, so the rest of the pipeline does not know where a backend runs.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import Field, JsonValue, model_validator

from omsys.model.errors import Issue
from omsys.pipeline.interfaces import (
    CheckReport,
    ContractStep,
    Diagnostics,
    GeometryOutcome,
    Manifest,
    Mesh,
    MesherManifest,
    MeshOutcome,
    Message,
    NativeCase,
    Resources,
    Results,
    RunOutcome,
    SICase,
    SISystem,
    SystemOutcome,
)

Role = Literal["backend", "mesher"]

STEP_RESULTS: dict[ContractStep, type[Message]] = {
    "capabilities": Manifest,
    "validate": CheckReport,
    "translate": NativeCase,
    "run": RunOutcome,
    "collect": Results,
    "diagnostics": Diagnostics,
    "integrate": SystemOutcome,
}
"""The message type each backend step returns."""

STEP_ARGUMENTS: dict[ContractStep, dict[str, type[Message] | type[Path]]] = {
    "capabilities": {},
    "validate": {"case": SICase},
    "translate": {"case": SICase, "mesh": Mesh, "directory": Path},
    "run": {"native": NativeCase, "resources": Resources},
    "collect": {"native": NativeCase, "outcome": RunOutcome},
    "diagnostics": {"native": NativeCase, "outcome": RunOutcome},
    "integrate": {"system": SISystem, "directory": Path, "resources": Resources},
}
"""The arguments of each backend step, by name, and their types."""

MESHER_STEP_RESULTS: dict[str, type[Message]] = {
    "capabilities": MesherManifest,
    "mesh": MeshOutcome,
    "inspect": GeometryOutcome,
}
MESHER_STEP_ARGUMENTS: dict[str, dict[str, type[Message] | type[Path]]] = {
    "capabilities": {},
    "mesh": {"case": SICase, "directory": Path},
    "inspect": {"case": SICase},
}

_RESULTS: dict[Role, Mapping[str, type[Message]]] = {
    "backend": cast(Mapping[str, type[Message]], STEP_RESULTS),
    "mesher": MESHER_STEP_RESULTS,
}
_ARGUMENTS: dict[Role, Mapping[str, dict[str, type[Message] | type[Path]]]] = {
    "backend": cast(Mapping[str, dict[str, type[Message] | type[Path]]], STEP_ARGUMENTS),
    "mesher": MESHER_STEP_ARGUMENTS,
}


class StepRequest(Message):
    """What the worker is asked to do."""

    backend: str = Field(pattern=r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$")
    """The factory of the backend or mesher, ``module:attribute``, as in an entry point."""
    role: Role = "backend"
    step: str
    arguments: dict[str, JsonValue]

    @model_validator(mode="after")
    def _known_step(self) -> StepRequest:
        if self.step not in _ARGUMENTS[self.role]:
            raise ValueError(f"a {self.role} has no step {self.step!r}")
        return self


class StepError(Message):
    """An exception raised by a step, as the worker caught it."""

    type: str
    message: str
    traceback: str


class StepResponse(Message):
    """What the worker writes back: the step's result or the error it raised."""

    result: JsonValue = None
    error: StepError | None = None


@dataclass(frozen=True)
class Environment:
    """Where steps run: the command that starts Python there, and extra variables."""

    name: str
    python: Sequence[str] = (sys.executable,)
    variables: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class StepRecord:
    """One step as it ran: for the run record and for debugging."""

    step: str
    directory: Path
    exit_code: int | None
    """None when omsys stopped the step, at its time limit or the disk limit."""
    seconds: float

    @property
    def log(self) -> Path:
        """The worker's standard output and error."""
        return self.directory / "log.txt"


class StepFailed(Exception):
    """A step did not return a result; ``issue`` says why, with a ``runner.*`` code."""

    def __init__(self, issue: Issue, record: StepRecord) -> None:
        """Keep the issue and the record of the failed step."""
        super().__init__(issue.message)
        self.issue = issue
        self.record = record


def encode_arguments(
    step: str, arguments: Mapping[str, Any], role: Role = "backend"
) -> dict[str, JsonValue]:
    """Write a step's arguments as JSON values."""
    expected = _ARGUMENTS[role][step]
    if set(arguments) != set(expected):
        raise TypeError(f"step {step!r} takes {sorted(expected)}, got {sorted(arguments)}")
    encoded: dict[str, JsonValue] = {}
    for name, value in arguments.items():
        if isinstance(value, Message):
            encoded[name] = value.model_dump(mode="json")
        else:
            encoded[name] = str(value)
    return encoded


def decode_arguments(
    step: str, arguments: Mapping[str, JsonValue], role: Role = "backend"
) -> dict[str, Any]:
    """Read a step's arguments back from JSON values, validating them."""
    decoded: dict[str, Any] = {}
    for name, kind in _ARGUMENTS[role][step].items():
        value = arguments[name]
        if kind is Path:
            if not isinstance(value, str):
                raise TypeError(f"argument {name!r} must be a path")
            decoded[name] = Path(value)
        else:
            decoded[name] = kind.from_json_value(value)  # type: ignore[union-attr]
    return decoded


Watch = Callable[[], Issue | None]
"""Called while a step runs and once after it ends; an issue stops the step (ADR 0053)."""

WATCH_INTERVAL = 1.0
"""Seconds between two looks at a running step: at the runner's watch, and for an interrupt."""

_INTERRUPTED = threading.Event()


def interrupt_steps() -> None:
    """Stop every step of this process, in whatever thread, and let none start any more.

    Each raises ``KeyboardInterrupt`` in its own thread, which Ctrl-C does in the main
    thread only. It is for a process about to end, and cannot be undone.
    """
    _INTERRUPTED.set()


def check_interrupted() -> None:
    """Raise ``KeyboardInterrupt`` once ``interrupt_steps`` was called."""
    if _INTERRUPTED.is_set():
        raise KeyboardInterrupt


class SubprocessRunner:
    """Runs each step in a fresh worker process in an environment."""

    def __init__(
        self,
        environment: Environment,
        workdir: Path,
        *,
        deadline: float | None = None,
        watch: Watch | None = None,
    ) -> None:
        """Run steps in ``environment``, with their files under ``workdir``.

        ``deadline`` is a ``time.monotonic()`` value no step may run past; ``watch``
        is checked while each step runs, as the disk limit is (ADR 0053).
        """
        self.environment = environment
        self.workdir = workdir
        self.deadline = deadline
        self.watch = watch
        self.records: list[StepRecord] = []

    def run_step(
        self,
        backend: str,
        step: str,
        arguments: Mapping[str, Any],
        *,
        timeout: float | None = None,
        role: Role = "backend",
    ) -> Message:
        """Run one step of ``backend`` (a backend or mesher factory) and return its result."""
        directory = self.workdir / f"{len(self.records) + 1:02d}-{step}"
        directory.mkdir(parents=True, exist_ok=False)
        request = StepRequest(
            backend=backend,
            role=role,
            step=step,
            arguments=encode_arguments(step, arguments, role),
        )
        (directory / "request.json").write_text(request.to_json(), encoding="utf-8")
        command = [
            *self.environment.python,
            "-m",
            "omsys.pipeline.internal.worker",
            str(directory / "request.json"),
            str(directory / "response.json"),
        ]
        variables = {**os.environ, **self.environment.variables}
        start = time.monotonic()
        if self.deadline is not None:
            left = max(self.deadline - start, 0.0)
            timeout = left if timeout is None else min(timeout, left)
        stopped_by: Issue | None = None
        with (directory / "log.txt").open("wb") as log:
            # The worker leads its own process group, so a timeout stops it together
            # with every process it started that stayed in the group.
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,  # never written to: it closes when omsys ends
                stdout=log,
                stderr=subprocess.STDOUT,
                env=variables,
                start_new_session=True,
            )
            try:
                exit_code, stopped_by = self._wait(process, start, timeout)
            except BaseException:
                _stop(process)
                raise
            finally:
                assert process.stdin is not None
                process.stdin.close()
        record = StepRecord(step, directory, exit_code, time.monotonic() - start)
        self.records.append(record)
        if stopped_by is None and self.watch is not None and exit_code is not None:
            stopped_by = self.watch()
        if stopped_by is not None:
            raise StepFailed(stopped_by, record)
        return self._read_response(record, timeout, role)

    def _wait(
        self, process: subprocess.Popen[bytes], start: float, timeout: float | None
    ) -> tuple[int | None, Issue | None]:
        """Wait for the worker; stop it at ``timeout`` or when the watch reports an issue."""
        while True:
            check_interrupted()
            left = None if timeout is None else timeout - (time.monotonic() - start)
            if left is not None and left <= 0:
                _stop(process)
                return None, None
            wait = WATCH_INTERVAL if left is None else min(left, WATCH_INTERVAL)
            try:
                return process.wait(timeout=wait), None
            except subprocess.TimeoutExpired:
                pass
            if self.watch is not None and (issue := self.watch()) is not None:
                _stop(process)
                return None, issue

    def _read_response(self, record: StepRecord, timeout: float | None, role: Role) -> Message:
        where = f"step {record.step!r} in environment {self.environment.name!r}"
        if record.exit_code is None:
            raise StepFailed(
                Issue(
                    "runner.timeout",
                    "",
                    f"{where} ran longer than {timeout:g} s and was stopped",
                    fix=f"read the log {record.log}",
                ),
                record,
            )
        response_path = record.directory / "response.json"
        try:
            response = StepResponse.from_json(response_path.read_bytes())
        except (OSError, ValueError):
            raise StepFailed(
                Issue(
                    "runner.no_response",
                    "",
                    f"{where} exited with status {record.exit_code} without a result",
                    found=str(record.exit_code),
                    fix=f"read the log {record.log}",
                ),
                record,
            ) from None
        if response.error is not None:
            raise StepFailed(
                Issue(
                    "runner.step_raised",
                    "",
                    f"{where} raised {response.error.type}: {response.error.message}",
                    found=response.error.type,
                    fix=f"read the traceback in {response_path}",
                ),
                record,
            )
        return _RESULTS[role][record.step].from_json_value(response.result)


STOP_GRACE = 5.0
"""Seconds a worker has, once told to stop, to stop the engine it started."""


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Stop a worker and every process in its group.

    An engine runs in a session of its own (ADR 0057), which a signal to the worker's
    group does not reach. SIGTERM lets the worker stop it; what is left of the group
    after ``STOP_GRACE`` seconds is killed.
    """
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGTERM)
        end = time.monotonic() + STOP_GRACE
        while time.monotonic() < end:
            process.poll()  # reaps the leader, which may be `pixi run`, not the worker
            os.killpg(process.pid, 0)  # raises once no process is left in the group
            time.sleep(0.02)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


RUN_GRACE = 10.0
"""Seconds the runner waits past a run's wall time before stopping the worker."""


class RemoteBackend:
    """A backend whose steps run through a runner, in another process (ADR 0052)."""

    def __init__(
        self,
        backend: str,
        runner: SubprocessRunner,
        *,
        timeout: float | None = None,
        grace: float = RUN_GRACE,
    ) -> None:
        """Run the backend made by the factory ``backend`` (``module:attribute``).

        ``run`` is given the run's wall time plus ``grace`` seconds: a backend stops
        its engine at the wall time itself and reports it; the runner stops the
        worker only when the backend does not.
        """
        self.backend = backend
        self.runner = runner
        self.timeout = timeout
        self.grace = grace

    def _step(self, step: ContractStep, timeout: float | None = None, **arguments: Any) -> Any:
        return self.runner.run_step(self.backend, step, arguments, timeout=timeout or self.timeout)

    def capabilities(self) -> Manifest:
        """Run ``capabilities`` in the backend's environment."""
        result: Manifest = self._step("capabilities")
        return result

    def validate(self, case: SICase) -> CheckReport:
        """Run ``validate`` in the backend's environment."""
        result: CheckReport = self._step("validate", case=case)
        return result

    def translate(self, case: SICase, mesh: Mesh, directory: Path) -> NativeCase:
        """Run ``translate`` in the backend's environment."""
        result: NativeCase = self._step("translate", case=case, mesh=mesh, directory=directory)
        return result

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        """Run ``run`` in the backend's environment, within the run's wall-time limit."""
        result: RunOutcome = self._step(
            "run",
            timeout=None if resources.wall_time is None else resources.wall_time + self.grace,
            native=native,
            resources=resources,
        )
        return result

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        """Run ``collect`` in the backend's environment."""
        result: Results = self._step("collect", native=native, outcome=outcome)
        return result

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        """Run ``diagnostics`` in the backend's environment."""
        result: Diagnostics = self._step("diagnostics", native=native, outcome=outcome)
        return result

    def integrate(self, system: SISystem, directory: Path, resources: Resources) -> SystemOutcome:
        """Run ``integrate`` in the backend's environment, within the wall-time limit."""
        result: SystemOutcome = self._step(
            "integrate",
            timeout=None if resources.wall_time is None else resources.wall_time + self.grace,
            system=system,
            directory=directory,
            resources=resources,
        )
        return result


class RemoteMesher:
    """A mesher whose steps run through a runner, in another process (ADR 0054)."""

    def __init__(
        self, mesher: str, runner: SubprocessRunner, *, timeout: float | None = None
    ) -> None:
        """Run the mesher made by the factory ``mesher`` (``module:attribute``)."""
        self.mesher = mesher
        self.runner = runner
        self.timeout = timeout

    def capabilities(self) -> MesherManifest:
        """Run ``capabilities`` in the mesher's environment."""
        result = self.runner.run_step(self.mesher, "capabilities", {}, role="mesher")
        assert isinstance(result, MesherManifest)
        return result

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        """Run ``mesh`` in the mesher's environment."""
        result = self.runner.run_step(
            self.mesher,
            "mesh",
            {"case": case, "directory": directory},
            timeout=self.timeout,
            role="mesher",
        )
        assert isinstance(result, MeshOutcome)
        return result

    def inspect(self, case: SICase) -> GeometryOutcome:
        """Run ``inspect`` in the mesher's environment."""
        result = self.runner.run_step(
            self.mesher, "inspect", {"case": case}, timeout=self.timeout, role="mesher"
        )
        assert isinstance(result, GeometryOutcome)
        return result
