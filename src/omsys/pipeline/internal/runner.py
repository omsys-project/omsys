"""Isolated runner: run backend steps in another process or environment (ADR 0012, ADR 0052).

Each step is one worker process, started with an environment's command prefix
(for example ``pixi run -e fenicsx python``). The request and response are JSON
files in a step directory; the worker's output goes to a log file beside them.
:class:`RemoteBackend` implements the backend contract by running every step this
way, so the rest of the pipeline does not know where a backend runs.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import Field, JsonValue

from omsys.model.errors import Issue
from omsys.pipeline.interfaces import (
    CheckReport,
    ContractStep,
    Diagnostics,
    Manifest,
    Mesh,
    Message,
    NativeCase,
    Resources,
    Results,
    RunOutcome,
    SICase,
)

STEP_RESULTS: dict[ContractStep, type[Message]] = {
    "capabilities": Manifest,
    "validate": CheckReport,
    "translate": NativeCase,
    "run": RunOutcome,
    "collect": Results,
    "diagnostics": Diagnostics,
}
"""The message type each step returns."""

STEP_ARGUMENTS: dict[ContractStep, dict[str, type[Message] | type[Path]]] = {
    "capabilities": {},
    "validate": {"case": SICase},
    "translate": {"case": SICase, "mesh": Mesh, "directory": Path},
    "run": {"native": NativeCase, "resources": Resources},
    "collect": {"native": NativeCase, "outcome": RunOutcome},
    "diagnostics": {"native": NativeCase, "outcome": RunOutcome},
}
"""The arguments of each step, by name, and their types."""


class StepRequest(Message):
    """What the worker is asked to do."""

    backend: str = Field(pattern=r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$")
    """The backend's factory, ``module:attribute``, as in an entry point."""
    step: ContractStep
    arguments: dict[str, JsonValue]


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

    @classmethod
    def current(cls) -> Environment:
        """Return the environment omsys itself runs in."""
        return cls("current")


@dataclass(frozen=True)
class StepRecord:
    """One step as it ran: for the run record and for debugging."""

    step: ContractStep
    directory: Path
    exit_code: int | None
    """None when the step was stopped for running too long."""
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


def encode_arguments(step: ContractStep, arguments: Mapping[str, Any]) -> dict[str, JsonValue]:
    """Write a step's arguments as JSON values."""
    expected = STEP_ARGUMENTS[step]
    if set(arguments) != set(expected):
        raise TypeError(f"step {step!r} takes {sorted(expected)}, got {sorted(arguments)}")
    encoded: dict[str, JsonValue] = {}
    for name, value in arguments.items():
        if isinstance(value, Message):
            encoded[name] = value.model_dump(mode="json")
        else:
            encoded[name] = str(value)
    return encoded


def decode_arguments(step: ContractStep, arguments: Mapping[str, JsonValue]) -> dict[str, Any]:
    """Read a step's arguments back from JSON values, validating them."""
    decoded: dict[str, Any] = {}
    for name, kind in STEP_ARGUMENTS[step].items():
        value = arguments[name]
        if kind is Path:
            if not isinstance(value, str):
                raise TypeError(f"argument {name!r} must be a path")
            decoded[name] = Path(value)
        else:
            decoded[name] = kind.from_json_value(value)  # type: ignore[union-attr]
    return decoded


class SubprocessRunner:
    """Runs each step in a fresh worker process in an environment."""

    def __init__(self, environment: Environment, workdir: Path) -> None:
        """Run steps in ``environment``, with their files under ``workdir``."""
        self.environment = environment
        self.workdir = workdir
        self.records: list[StepRecord] = []

    def run_step(
        self,
        backend: str,
        step: ContractStep,
        arguments: Mapping[str, Any],
        *,
        timeout: float | None = None,
    ) -> Message:
        """Run one step of ``backend`` and return its result."""
        directory = self.workdir / f"{len(self.records) + 1:02d}-{step}"
        directory.mkdir(parents=True, exist_ok=False)
        request = StepRequest(
            backend=backend, step=step, arguments=encode_arguments(step, arguments)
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
        with (directory / "log.txt").open("wb") as log:
            try:
                completed = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=variables,
                    timeout=timeout,
                    check=False,
                )
                exit_code: int | None = completed.returncode
            except subprocess.TimeoutExpired:
                exit_code = None
        record = StepRecord(step, directory, exit_code, time.monotonic() - start)
        self.records.append(record)
        return self._read_response(record, timeout)

    def _read_response(self, record: StepRecord, timeout: float | None) -> Message:
        where = f"step {record.step!r} in environment {self.environment.name!r}"
        if record.exit_code is None:
            raise StepFailed(
                Issue(
                    "runner.timeout",
                    "",
                    f"{where} ran longer than {timeout} s and was stopped",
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
        return STEP_RESULTS[record.step].from_json_value(response.result)


class RemoteBackend:
    """A backend whose steps run through a runner, in another process (ADR 0052)."""

    def __init__(
        self, backend: str, runner: SubprocessRunner, *, timeout: float | None = None
    ) -> None:
        """Run the backend made by the factory ``backend`` (``module:attribute``)."""
        self.backend = backend
        self.runner = runner
        self.timeout = timeout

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
            "run", timeout=resources.wall_time, native=native, resources=resources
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
