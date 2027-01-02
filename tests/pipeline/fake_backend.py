"""A backend that implements the contract without an engine, for tests.

``run`` writes no numbers: the fake engine only records which files it was given,
so nothing it produces can be mistaken for a simulation result (AGENTS.md rule 2).
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, ClassVar

from pydantic import JsonValue

from omsys.pipeline.interfaces import (
    CHECKPOINT_FILE,
    CONTRACT_VERSION,
    Backend,
    CharacterSupport,
    Checkpoint,
    CheckReport,
    ConvergenceRecord,
    CouplingSupport,
    Diagnostics,
    EngineMessage,
    FieldInfo,
    Geometry,
    GeometryEntity,
    GeometryOutcome,
    Manifest,
    Mesh,
    MesherManifest,
    MeshOutcome,
    MeshRegion,
    NativeCase,
    PhysicsSupport,
    Reaction,
    Resources,
    ResultFile,
    Results,
    RunOutcome,
    SICase,
    SISystem,
    SystemOutcome,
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
            platforms=["linux-64", "linux-aarch64", "osx-64", "osx-arm64", "win-64"],
            characters=CharacterSupport(linearity=["linear"], types=["elliptic", "parabolic"]),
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
            settings={"solver": "none", "chosen_by": "default"},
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


class SilentBackend(FakeBackend):
    """Never answers when asked what it can do."""

    def capabilities(self) -> Manifest:
        time.sleep(60)
        return super().capabilities()


class FillingBackend(FakeBackend):
    """Writes 2 MB while its engine runs, then takes far longer than any test allows."""

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        (native.directory / "filling.bin").write_bytes(bytes(2_000_000))
        time.sleep(60)
        return super().run(native, resources)


class EngineBackend(FakeBackend):
    """Starts an engine in a session of its own, as real backends do, and waits for it."""

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        engine = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
        )
        try:
            (native.directory / "engine.pid").write_text(str(engine.pid), encoding="utf-8")
            engine.wait()
        finally:
            engine.kill()
            engine.wait()
        return super().run(native, resources)


class StubbornBackend(FakeBackend):
    """Ignores the request to stop, as a call into a library may."""

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        time.sleep(60)
        return super().run(native, resources)


def process_id() -> int:
    """Not a backend: a factory that makes an int."""
    return os.getpid()


class WrongResultBackend(FakeBackend):
    """Returns a plain dict from ``capabilities`` instead of a manifest."""

    def capabilities(self) -> Manifest:
        return {"name": "fake"}  # type: ignore[return-value]


class UnknownFieldBackend(FakeBackend):
    """Names its result field outside the physics catalog."""

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        results = super().collect(native, outcome)
        (result,) = results.files
        return Results(
            files=[result.model_copy(update={"fields": [FieldInfo(name="u", location="point")]})]
        )


class MissingResultBackend(FakeBackend):
    """Lists a result file it never writes."""

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        results = super().collect(native, outcome)
        (result,) = results.files
        result.path.unlink()
        return results


class FakeMesher:
    """A mesher without Gmsh: writes a placeholder file with the unit square's regions."""

    def capabilities(self) -> MesherManifest:
        return MesherManifest(
            name="fake_mesher",
            version="0.0.0",
            contract=CONTRACT_VERSION,
            geometry=["rectangle"],
            formats=["msh4"],
        )

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "mesh.msh"
        path.write_text("placeholder: not a mesh\n", encoding="utf-8")
        regions = {"domain": MeshRegion(kind="domain", tag=1)} | {
            name: MeshRegion(kind="boundary", tag=tag)
            for tag, name in enumerate(("xmin", "xmax", "ymin", "ymax"), start=2)
        }
        return MeshOutcome(
            mesh=Mesh(path=path, format="msh4", dimension=2, regions=regions, nodes=4, cells=2)
        )

    def inspect(self, case: SICase) -> GeometryOutcome:
        square = GeometryEntity(kind="domain", tag=1, regions=["domain"], low=[0, 0], high=[1, 1])
        return GeometryOutcome(geometry=Geometry(dimension=2, entities=[square]))


SQUARE_MSH = """\
$MeshFormat
4.1 0 8
$EndMeshFormat
$Entities
4 4 1 0
1 0 0 0 0
2 1 0 0 0
3 1 1 0 0
4 0 1 0 0
1 0 0 0 1 0 0 1 4 2 1 -2
2 1 0 0 1 1 0 1 3 2 2 -3
3 0 1 0 1 1 0 1 5 2 3 -4
4 0 0 0 0 1 0 1 2 2 4 -1
1 0 0 0 1 1 0 1 1 4 1 2 3 4
$EndEntities
$Nodes
1 4 1 4
2 1 0 4
1
2
3
4
0 0 0
1 0 0
1 1 0
0 1 0
$EndNodes
$Elements
5 6 1 6
1 1 1 1
1 1 2
1 2 1 1
2 2 3
1 3 1 1
3 3 4
1 4 1 1
4 4 1
2 1 2 2
5 1 2 3
6 1 3 4
$EndElements
"""
"""FieldBackend's two triangles of the unit square in Gmsh's format, with the regions
FakeMesher names: domain 1, xmin 2, xmax 3, ymin 4, ymax 5."""


class SquareMesher(FakeMesher):
    """Writes the unit square's two triangles as a real mesh file, for queries by region."""

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        outcome = super().mesh(case, directory)
        assert outcome.mesh is not None
        outcome.mesh.path.write_text(SQUARE_MSH, encoding="utf-8")
        return outcome


class SizedMesher(FakeMesher):
    """Says it made two cells in every square of the case's ``mesh.size``."""

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        made = super().mesh(case, directory).mesh
        assert made is not None
        size = json.loads(case.to_json())["case"]["mesh"]["size"]
        cells = round(2 / size**2)
        return MeshOutcome(mesh=made.model_copy(update={"cells": cells}))


class SlowMesher(FakeMesher):
    """Takes far longer than any test's wall time to mesh."""

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        time.sleep(60)
        return super().mesh(case, directory)


class BigResultBackend(FakeBackend):
    """Writes a 2 MB result file in ``collect``."""

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        results = super().collect(native, outcome)
        (result,) = results.files
        result.path.write_bytes(bytes(2_000_000))
        return results


class OutsideBackend(FakeBackend):
    """Writes its native case outside the directory it was given."""

    def translate(self, case: SICase, mesh: Mesh, directory: Path) -> NativeCase:
        return super().translate(case, mesh, directory.parent.parent / "outside")


class MissingFileMesher(FakeMesher):
    """Reports the geometry file missing, naming it by its full path."""

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        import omsys.adapters.gmsh  # noqa: F401  (registers the mesh.* codes)
        from omsys.model.errors import Issue

        path = case.resolve("part.step")
        issue = Issue("mesh.file_not_found", "/geometry/file", f"no geometry file {path}")
        return MeshOutcome(mesh=None, issues=[issue])


class MaterialRefusingBackend(FakeBackend):
    """Refuses the conductivity of the first material, as a backend's own check may."""

    def validate(self, case: SICase) -> CheckReport:
        from omsys.model.errors import Issue

        name = sorted(case.case.materials or {})[0]
        pointer = f"/materials/{name}/conductivity"
        return CheckReport(
            issues=[Issue("backend.not_well_posed", pointer, "not this conductivity")]
        )


class ElsewhereBackend(FakeBackend):
    """A fake backend that runs on another platform only."""

    def __init__(self) -> None:
        other = "linux-64" if sys.platform == "win32" else "win-64"
        super().__init__(manifest=FakeBackend().manifest.model_copy(update={"platforms": [other]}))


class HyperbolicBackend(FakeBackend):
    """A fake backend that solves nonlinear, hyperbolic problems only."""

    def __init__(self) -> None:
        characters = CharacterSupport(linearity=["nonlinear"], types=["hyperbolic"])
        super().__init__(
            manifest=FakeBackend().manifest.model_copy(update={"characters": characters})
        )


class ParallelBackend(FakeBackend):
    """A fake backend that runs on several MPI ranks."""

    def __init__(self) -> None:
        super().__init__(manifest=FakeBackend().manifest.model_copy(update={"parallel": True}))


class BrokenManifestBackend(FakeBackend):
    """A fake backend whose manifest this omsys cannot read."""

    def capabilities(self) -> Manifest:
        return self.manifest.model_construct(**{**dict(self.manifest), "parallel": "maybe"})


class FieldBackend(FakeBackend):
    """Writes fixture values for the harness to measure: no engine computes them.

    On the fake mesher's two triangles of the unit square it writes the temperature
    T = 1 + x + 10 dt^2, with dt the case's time step (0 for a steady case), at the
    case's end time. Measured against T = 1 + x, the L2 error is 10 dt^2: it falls at
    exactly second order in the time step.
    """

    OFFSET = 0.0
    """Added to every value."""

    def __init__(self) -> None:
        super().__init__()
        heat = self.manifest.physics["heat_transfer"]
        heat = heat.model_copy(update={"analyses": ["steady", "transient"]})
        self.manifest = self.manifest.model_copy(update={"physics": {"heat_transfer": heat}})

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        import numpy as np

        results = super().collect(native, outcome)
        case = json.loads((native.directory / "case.json").read_text("utf-8"))["case"]
        time = (case.get("solver") or {}).get("time") or {"step": 0.0, "end": 0.0}
        values = 1 + np.array([0.0, 1, 0, 1]) + 10 * time["step"] ** 2 + self.OFFSET
        write_square(results.files[0].path, {"temperature": values[:, None]}, float(time["end"]))
        return results


def write_square(path: Path, fields: dict[str, Any], time: float = 0.0) -> None:
    """Write values at the corners of the fake mesher's two triangles as a result file."""
    import h5py
    import numpy as np

    points = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], dtype=float)
    cells = np.array([[0, 1, 3], [0, 3, 2]])
    with h5py.File(path, "w") as file:
        root = file.create_group("VTKHDF")
        root.attrs["Type"] = np.bytes_(b"UnstructuredGrid")
        root.attrs["Version"] = np.array([2, 2], dtype=np.int32)
        root["NumberOfPoints"] = np.array([4])
        root["NumberOfCells"] = np.array([2])
        root["NumberOfConnectivityIds"] = np.array([6])
        root["Points"] = points
        root["Connectivity"] = cells.ravel()
        root["Offsets"] = np.array([0, 3, 6])
        root["Types"] = np.array([69, 69])
        data = root.create_group("PointData")
        steps = root.create_group("Steps")
        steps["Values"] = np.array([time])
        for name in ("PointOffsets", "CellOffsets", "PartOffsets", "ConnectivityIdOffsets"):
            steps[name] = np.array([0])
        steps["NumberOfParts"] = np.array([1])
        offsets = steps.create_group("PointDataOffsets")
        for name, values in fields.items():
            data[name] = values
            offsets[name] = np.array([0])


class SizedBackend(FieldBackend):
    """Writes T = 1 + x + h^2 in kelvins, with h the case's ``mesh.size``: a fixture.

    As an engine of second order would, so a mesh study of it has a known answer.
    """

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        import numpy as np

        results = super().collect(native, outcome)
        case = json.loads((native.directory / "case.json").read_text("utf-8"))["case"]
        values = 1 + np.array([0.0, 1, 0, 1]) + float(case["mesh"]["size"]) ** 2
        write_square(results.files[0].path, {"temperature": values[:, None]})
        return results


class StretchedBackend(FakeBackend):
    """Writes the fixture of a unit square of E = 1 Pa pulled along x by STRAIN pascals.

    Nothing computes it: u = (STRAIN x, 0), a stress of STRAIN along x and none besides.
    """

    STRAIN = 0.5

    def __init__(self) -> None:
        super().__init__()
        solid = PhysicsSupport(
            boundary_conditions=["displacement", "traction"],
            analyses=["steady"],
            features=["thermal_expansion"],
        )
        self.manifest = self.manifest.model_copy(update={"physics": {"linear_elasticity": solid}})

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        import numpy as np

        path = native.directory / "results.vtkhdf"
        x = np.array([0.0, 1, 0, 1])[:, None]
        stress = np.zeros((4, 9))
        stress[:, 0] = self.STRAIN
        fields = {
            "displacement": self.STRAIN * x * np.array([[1.0, 0, 0]]),
            "stress": stress,
            "von_mises_stress": np.full((4, 1), self.STRAIN),
        }
        write_square(path, fields)
        return Results(
            files=[
                ResultFile(
                    path=path,
                    format="vtkhdf",
                    fields=[FieldInfo(name=name, location="point") for name in fields],
                )
            ]
        )


class FlowingBackend(FakeBackend):
    """Writes the fixture of a fluid that moves along x at SPEED, and no pressure: nothing solved.

    The fake mesher's square has no node inside.
    """

    SPEED = 1.0
    FIELDS: tuple[str, ...] = ("velocity", "pressure")

    def __init__(self) -> None:
        super().__init__()
        fluid = PhysicsSupport(
            boundary_conditions=["velocity", "slip", "pressure"], analyses=["steady"]
        )
        characters = CharacterSupport(linearity=["nonlinear"], types=["elliptic"])
        self.manifest = self.manifest.model_copy(
            update={"physics": {"incompressible_flow": fluid}, "characters": characters}
        )

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        import numpy as np

        path = native.directory / "results.vtkhdf"
        values = {
            "velocity": np.tile([self.SPEED, 0.0, 0.0], (4, 1)),
            "pressure": np.zeros((4, 1)),
        }
        write_square(path, {name: values[name] for name in self.FIELDS})
        fields = [FieldInfo(name=name, location="point") for name in self.FIELDS]
        return Results(files=[ResultFile(path=path, format="vtkhdf", fields=fields)])


class PressurelessBackend(FlowingBackend):
    """FlowingBackend without the pressure."""

    FIELDS = ("velocity",)


class ReactingBackend(FieldBackend):
    """FieldBackend, also reporting one solve and what the first condition supplies.

    Fixture values, not computed: with T = 1 + x and k = 1 W/(m K) on the unit square,
    1 W/m flows in through a heat flux of 1 W/m^2 on xmax, and a fixed temperature on
    xmin balances it by supplying -1 W/m.
    """

    REACTION = -1.0
    RESIDUAL = 1e-14

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        found = super().diagnostics(native, outcome)
        return found.model_copy(
            update={
                "convergence": [
                    ConvergenceRecord(iteration=1, residual=self.RESIDUAL, system="temperature")
                ],
                "reactions": [
                    Reaction(
                        condition="/physics/body/boundary_conditions/0",
                        system="temperature",
                        values=[self.REACTION],
                    )
                ],
            }
        )


class UnbalancedBackend(ReactingBackend):
    """Its fixed temperature supplies half of what balances the heat flux."""

    REACTION = -0.5


class UnsureBackend(ReactingBackend):
    """Does not say whether its solve converged; its residual is small."""

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        return super().diagnostics(native, outcome).model_copy(update={"converged": None})


class RoundOffBackend(ReactingBackend):
    """Its fixed temperature supplies 1e-13 W/m: round-off, where nothing flows."""

    REACTION = 1e-13


class IterativeRoundOffBackend(ReactingBackend):
    """Its solve leaves a true residual of 1e-10; its fixed temperature supplies 1e-13 W/m."""

    REACTION = 1e-13
    RESIDUAL = 1e-10


class IterativeDriftBackend(ReactingBackend):
    """Its solve leaves a true residual of 1e-10; its fixed temperature supplies 1e-11 W/m,
    more than round-off and less than what that residual may leave."""

    REACTION = 1e-11
    RESIDUAL = 1e-10


class IterativeBalancedBackend(ReactingBackend):
    """Balances the heat flux, to round-off; its solve leaves a true residual of 1e-10."""

    RESIDUAL = 1e-10


class IterativeUnbalancedBackend(ReactingBackend):
    """Supplies half of what balances the heat flux; its solve leaves a residual of 1e-4."""

    REACTION = -0.5
    RESIDUAL = 1e-4


class UnconvergedBackend(ReactingBackend):
    """Its one solve leaves a true relative residual of 1e-4."""

    RESIDUAL = 1e-4


class SegregatedBackend(ReactingBackend):
    """Reports the nonlinear residual of a segregated solver, 1e-5, and its tolerance."""

    TOLERANCE = 1e-5

    def translate(self, case: SICase, mesh: Mesh, directory: Path) -> NativeCase:
        native = super().translate(case, mesh, directory)
        settings = {"nonlinear_solver": {"relative_tolerance": self.TOLERANCE}}
        return native.model_copy(update={"settings": settings})

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        found = super().diagnostics(native, outcome)
        record = ConvergenceRecord(
            iteration=40, residual=1e-5, system="temperature", measure="nonlinear"
        )
        return found.model_copy(update={"convergence": [record]})


class StricterSegregatedBackend(SegregatedBackend):
    """The same residual, against a tolerance of 1e-8."""

    TOLERANCE = 1e-8


class OffsetFieldBackend(FieldBackend):
    """FieldBackend's values plus 0.25 everywhere: a second backend that differs."""

    OFFSET = 0.25


class AcceptingBackend(FakeBackend):
    """Offers dry runs and takes every condition of heat conduction, in time too."""

    def __init__(self) -> None:
        super().__init__()
        heat = self.manifest.physics["heat_transfer"].model_copy(
            update={
                "boundary_conditions": ["temperature", "heat_flux", "convection"],
                "analyses": ["steady", "transient"],
            }
        )
        self.manifest = self.manifest.model_copy(
            update={"dry_run": True, "physics": {"heat_transfer": heat}}
        )


class CountingBackend(FakeBackend):
    """Offers dry runs: asked to count, it reports 4 temperature unknowns and solves nothing.

    The count is a fixture, as every value these fakes report.
    """

    MARK = "counted"
    COUNT: ClassVar[dict[str, int]] = {"temperature": 4}

    def __init__(self) -> None:
        super().__init__()
        self.manifest = self.manifest.model_copy(update={"dry_run": True})

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        if resources.count_only:
            (native.directory / self.MARK).touch()
        return super().run(native, resources)

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        if (native.directory / self.MARK).exists():
            raise AssertionError("a dry run collected results")
        return super().collect(native, outcome)

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        diagnostics = super().diagnostics(native, outcome)
        if (native.directory / self.MARK).exists() and outcome.succeeded:
            return diagnostics.model_copy(update={"converged": None, "dofs": dict(self.COUNT)})
        return diagnostics


class UncountingBackend(CountingBackend):
    """Offers dry runs but reports no unknowns: a fault the dry run must report."""

    COUNT: ClassVar[dict[str, int]] = {}


class FailingCounterBackend(CountingBackend):
    """Offers dry runs, but its engine exits with status 1."""

    def __init__(self) -> None:
        super().__init__()
        self.fail = True


class WarningBackend(FakeBackend):
    """Accepts the case with one warning, as a backend that would not use a setting does."""

    def validate(self, case: SICase) -> CheckReport:
        from omsys.model.errors import Issue

        return CheckReport(
            issues=[Issue("backend.setting_not_used", "/solver", "not used", severity="warning")]
        )


class FlakyBackend(FakeBackend):
    """Takes omsys's solver choices; its direct solve fails, its iterative one solves.

    It solves nothing either way: the failure is a fixture, for the retry to recover.
    """

    FAILS_WITH: ClassVar[tuple[str | None, ...]] = ("direct", None)

    def __init__(self) -> None:
        super().__init__()
        self.manifest = self.manifest.model_copy(update={"solver_choices": True})

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        from omsys.model.errors import Issue

        case = json.loads((native.directory / "case.json").read_text("utf-8"))
        linear = (case["case"].get("solver") or {}).get("linear") or {}
        method = linear.get("method") or (case.get("choices") or {}).get("linear_method")
        diagnostics = super().diagnostics(native, outcome)
        if method in self.FAILS_WITH:
            failed = Issue("backend.solver_failed", "", f"the {method} solve failed")
            return diagnostics.model_copy(update={"converged": False, "issues": [failed]})
        return diagnostics


class BrokenSolverBackend(FlakyBackend):
    """Takes omsys's solver choices; every solve fails."""

    FAILS_WITH: ClassVar[tuple[str | None, ...]] = ("direct", "iterative", None)


class UnreadableMeshBackend(FakeBackend):
    """Accepts the case, but reads no mesh format the fake mesher writes."""

    def __init__(self) -> None:
        super().__init__()
        self.manifest = self.manifest.model_copy(update={"mesh_formats": ["xdmf"]})


class CountingReactingBackend(CountingBackend, ReactingBackend):
    """ReactingBackend that also offers dry runs, as CountingBackend does."""


class CoupledBackend(FakeBackend):
    """Takes part in a coupled run: its engine waits until the other block's has started.

    Like a real participant, it waits for as long as omsys lets it.
    """

    listens = False
    agreed = (True, True)
    """For each time step, whether the solvers agree in it. At one where they do not,
    preCICE stops them, and leaves it out of its log of the iterations."""

    def __init__(self) -> None:
        super().__init__()
        heat = PhysicsSupport(
            boundary_conditions=["temperature", "heat_flux"],
            analyses=["steady", "transient"],
            coupling=CouplingSupport(
                takes=["temperature", "heat_flux"],
                gives=["temperature", "heat_flux"],
                listens=self.listens,
            ),
        )
        self.manifest = self.manifest.model_copy(
            update={"physics": {"heat_transfer": heat}, "dry_run": True}
        )

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        case = SICase.from_json((native.directory / "case.json").read_text("utf-8"))
        part = case.coupling
        assert part is not None
        if not resources.count_only:
            assert part.configuration is not None and part.configuration.is_file()
            here = part.configuration.parent / f"{part.participant}.here"
            here.write_text(str(part.port), encoding="utf-8")
            while len(list(here.parent.glob("*.here"))) < 2:
                time.sleep(0.05)
            rows = [f"{n} {3 * n} 3 1" for n, ok in enumerate(self.agreed, start=1) if ok]
            (native.directory / f"precice-{part.participant}-iterations.log").write_text(
                "\n".join(["TimeWindow TotalIterations Iterations Convergence", *rows]) + "\n",
                encoding="utf-8",
            )
            if not all(self.agreed):
                residuals = ["TimeWindow Iteration ResRel(T)", "1 3 1e-9", "2 49 1e-2", "2 50 2e-2"]
                (native.directory / f"precice-{part.participant}-convergence.log").write_text(
                    "\n".join(residuals) + "\n", encoding="utf-8"
                )
                (native.directory / "engine.log").write_text("stopped\n", encoding="utf-8")
                return RunOutcome(exit_code=1, wall_time=0.0, log=native.directory / "engine.log")
        return super().run(native, resources)

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        return super().diagnostics(native, outcome).model_copy(update={"dofs": {"temperature": 4}})


class ListeningBackend(CoupledBackend):
    """Can only wait for the other solver to connect, as one in a container without a network."""

    listens = True


class DisagreeingBackend(CoupledBackend):
    """The solvers do not agree in its second time step, so preCICE stops it."""

    agreed = (True, False)


class DyingBackend(CoupledBackend):
    """Gives up before it meets the other solver."""

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        (native.directory / "engine.log").write_text("gave up\n", encoding="utf-8")
        return RunOutcome(exit_code=1, wall_time=0.0, log=native.directory / "engine.log")


class TemperatureOnlyBackend(CoupledBackend):
    """Can give a temperature on the interface, not a heat flux."""

    def __init__(self) -> None:
        super().__init__()
        heat = self.manifest.physics["heat_transfer"]
        only = CouplingSupport(takes=["temperature", "heat_flux"], gives=["temperature"])
        heat = heat.model_copy(update={"coupling": only})
        self.manifest = self.manifest.model_copy(update={"physics": {"heat_transfer": heat}})


class PlatesMesher(FakeMesher):
    """Names the regions of ``coupled_plates.yaml``, of the one block it is given."""

    def capabilities(self) -> MesherManifest:
        return super().capabilities().model_copy(update={"geometry": ["rectangle", "file"]})

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        outcome = super().mesh(case, directory)
        assert outcome.mesh is not None and case.coupling is not None
        assert len(case.case.physics) == 1
        names = [("left", 1, "cold", 3), ("right", 2, "hot", 4)]
        name, tag, edge, number = names[case.coupling.participant == "block"]
        regions = {
            name: MeshRegion(kind="domain", tag=tag),
            edge: MeshRegion(kind="boundary", tag=number),
            "middle": MeshRegion(kind="boundary", tag=5),
        }
        return MeshOutcome(mesh=outcome.mesh.model_copy(update={"regions": regions}))


class SameNameMesher(PlatesMesher):
    """Finds ``cold`` and the interface to be one boundary."""

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        outcome = super().mesh(case, directory)
        assert outcome.mesh is not None
        regions = {
            name: MeshRegion(kind="boundary", tag=5) if name == "cold" else region
            for name, region in outcome.mesh.regions.items()
        }
        return MeshOutcome(mesh=outcome.mesh.model_copy(update={"regions": regions}))


class SystemBackend(FakeBackend):
    """Solves no equation: writes a straight line for each state of a dynamic system."""

    change = 1e-9

    def capabilities(self) -> Manifest:
        return self.manifest.model_copy(update={"kinds": ["dynamic_system"], "dry_run": True})

    def integrate(self, system: SISystem, directory: Path, resources: Resources) -> SystemOutcome:
        directory.mkdir(parents=True, exist_ok=True)
        file = directory / "states.csv"
        rows = ["t," + ",".join(system.states)]
        for k in range(5):
            t = system.start + (system.end - system.start) * k / 4
            rows.append(",".join([repr(t), *(repr(s.initial + t) for s in system.states.values())]))
        file.write_text("\n".join(rows) + "\n", "utf-8")
        change = dict.fromkeys(system.states, self.change)
        return SystemOutcome(file=file, steps=4, change=change, settings={"method": "a line"})


class LooseSystemBackend(SystemBackend):
    """Its two runs of a dynamic system differ."""

    change = 1.0


class WrongSystemBackend(SystemBackend):
    """Writes a file without the states."""

    def integrate(self, system: SISystem, directory: Path, resources: Resources) -> SystemOutcome:
        outcome = super().integrate(system, directory, resources)
        assert outcome.file is not None
        outcome.file.write_text("t,other\n0,1\n1,2\n", "utf-8")
        return outcome


class KeepingBackend(FakeBackend):
    """Runs in time and keeps an empty checkpoint at the end of the case."""

    NAME = "keeping"

    def capabilities(self) -> Manifest:
        support = PhysicsSupport(
            boundary_conditions=["temperature"],
            analyses=["steady", "transient"],
            time_stepping=["output", "checkpoints"],
        )
        return self.manifest.model_copy(
            update={"name": self.NAME, "physics": {"heat_transfer": support}}
        )

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        case = SICase.from_json((native.directory / "case.json").read_text("utf-8")).case
        assert case.solver is not None and case.solver.time is not None
        if case.solver.time.checkpoints is not None:
            (native.directory / "state").write_bytes(b"")
            kept = Checkpoint(time=float(str(case.solver.time.end.root)), file=Path("state"))
            (native.directory / CHECKPOINT_FILE).write_text(kept.to_json(), encoding="utf-8")
        return super().run(native, resources)


class KeepingFailingBackend(KeepingBackend):
    """Keeps its checkpoint and then fails."""

    def __init__(self) -> None:
        super().__init__(fail=True)


class OtherKeepingBackend(KeepingBackend):
    """Another engine that keeps checkpoints."""

    NAME = "other"
