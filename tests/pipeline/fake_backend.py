"""A backend that implements the contract without an engine, for tests.

``run`` writes no numbers: the fake engine only records which files it was given,
so nothing it produces can be mistaken for a simulation result (AGENTS.md rule 2).
"""

import json
import os
import sys
import time
from pathlib import Path

from pydantic import JsonValue

from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
    Backend,
    CheckReport,
    Diagnostics,
    EngineMessage,
    FieldInfo,
    Manifest,
    Mesh,
    NativeCase,
    PhysicsSupport,
    Resources,
    ResultFile,
    Results,
    RunOutcome,
    SICase,
)


class FakeBackend:
    """Implements ``omsys-backend/v1``; ``fail`` makes the fake engine exit with status 1."""

    def __init__(self, *, fail: bool = False, manifest: Manifest | None = None) -> None:
        self.fail = fail
        self.manifest = manifest or Manifest(
            name="fake",
            version="0.0.0",
            contract=CONTRACT_VERSION,
            engine="none",
            methods=["fem"],
            physics={
                "heat_transfer": PhysicsSupport(
                    boundary_conditions=["temperature", "heat_flux"], analyses=["steady"]
                )
            },
            mesh_formats=["msh4"],
            parallel=False,
        )

    def capabilities(self) -> Manifest:
        return self.manifest

    def validate(self, case: SICase) -> CheckReport:
        return CheckReport()

    def translate(self, case: SICase, mesh: Mesh, directory: Path) -> NativeCase:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "case.json").write_text(case.to_json(), encoding="utf-8")
        (directory / "mesh.json").write_text(mesh.to_json(), encoding="utf-8")
        return NativeCase(
            backend="fake",
            directory=directory,
            files=[Path("case.json"), Path("mesh.json")],
            data={"physics": list[JsonValue](sorted(case.case.physics))},
        )

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        log = native.directory / "engine.log"
        log.write_text(
            json.dumps({"files": [str(f) for f in native.files], "ranks": resources.ranks}),
            encoding="utf-8",
        )
        return RunOutcome(exit_code=1 if self.fail else 0, wall_time=0.0, log=log)

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        path = native.directory / "results.vtkhdf"
        path.write_bytes(b"")
        return Results(
            files=[
                ResultFile(
                    path=path,
                    format="vtkhdf",
                    fields=[FieldInfo(name="temperature", location="point")],
                )
            ]
        )

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        return Diagnostics(
            converged=outcome.succeeded,
            messages=[EngineMessage(severity="info", text="fake engine: nothing solved")],
        )


_conforms: type[Backend] = FakeBackend
"""Makes mypy check FakeBackend's signatures against the contract."""


class FailingBackend(FakeBackend):
    """The fake engine exits with status 1."""

    def __init__(self) -> None:
        super().__init__(fail=True)


class NoisyBackend(FakeBackend):
    """Prints to standard output and error, for log capture."""

    def capabilities(self) -> Manifest:
        print("fake stdout line")
        print("fake stderr line", file=sys.stderr)
        return super().capabilities()


class RaisingBackend(FakeBackend):
    """Raises in ``validate``."""

    def validate(self, case: SICase) -> CheckReport:
        raise RuntimeError("fake failure in validate")


class ExitingBackend(FakeBackend):
    """Ends its process in ``capabilities`` without a response."""

    def capabilities(self) -> Manifest:
        os._exit(3)


class SlowBackend(FakeBackend):
    """Takes far longer than any test's time limit to run."""

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        time.sleep(60)
        return super().run(native, resources)


def process_id() -> int:
    """Not a backend: a factory that makes an int."""
    return os.getpid()


class WrongResultBackend(FakeBackend):
    """Returns a plain dict from ``capabilities`` instead of a manifest."""

    def capabilities(self) -> Manifest:
        return {"name": "fake"}  # type: ignore[return-value]
