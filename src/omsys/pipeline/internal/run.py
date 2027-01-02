"""One run of a case file: validate, mesh, solve, record (ADR 0014, ADR 0058).

:func:`run_case` owns the run directory::

    RUN/
      run.json             the run record, written on every outcome
      report.md            the run report, generated from run.json
      report.html          the same report as one self-contained page
      pictures/            the result fields drawn, as the report shows them
      case/<file>          the case file as given
      environments/*.txt   what each environment held
      steps/<role>/NN-*/   each step's request, response and log
      mesh/                the mesh
      native/              the backend's native case
      results/             the result files, with catalog field names

A coupled case has two physics blocks, each solved by its own engine (ADR 0091). Each
block's run is a whole run directory of its own, and ``RUN`` holds what joins them::

    RUN/
      run.json, report.*, case/   as above, for the coupled run
      coupling/                   preCICE's configuration, and the solvers' addresses
      blocks/<block>/             the run directory of each physics block
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator

from omsys import __version__
from omsys.model.catalog import catalog_entries
from omsys.model.dimensions import DIMENSIONS
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.generated import plain
from omsys.model.generated.omsys_v0_1 import WeakForm
from omsys.model.material_files import from_file
from omsys.model.validation import ValidationResult, validate_case_text
from omsys.pipeline.interfaces import (
    CHECKPOINT_FILE,
    Checkpoint,
    Manifest,
    Mesh,
    SICase,
    SISystem,
    SolverChoices,
)
from omsys.pipeline.internal import continuation, coupling, histories, sequence, statement, systems
from omsys.pipeline.internal.assumptions import assumptions
from omsys.pipeline.internal.checks import post_solve
from omsys.pipeline.internal.credibility import summary
from omsys.pipeline.internal.environments import (
    EnvironmentNotDescribed,
    EnvironmentRecord,
    describe_environment,
)
from omsys.pipeline.internal.limits import Limits, TooManyJobs, check_disk, job_slot
from omsys.pipeline.internal.pictures import write_all
from omsys.pipeline.internal.report import read_record, remove_report, write_report
from omsys.pipeline.internal.runner import (
    RUN_GRACE,
    Environment,
    RemoteBackend,
    RemoteMesher,
    StepFailed,
    SubprocessRunner,
    check_interrupted,
)
from omsys.pipeline.internal.selection import Answer, choose, over_limits
from omsys.pipeline.internal.solver_choices import RETRY_ON, alternatives
from omsys.pipeline.internal.solver_choices import choose as choose_solver
from omsys.pipeline.internal.steps import (
    Alternatives,
    BackendRun,
    Preflight,
    check_mesh,
    execute,
    preflight,
)

RECORD_VERSION = "omsys-run/v1"
Status = Literal["invalid", "refused", "failed", "succeeded"]


@dataclass(frozen=True)
class Component:
    """A backend or mesher: its factory (``module:attribute``) and the environment it runs in."""

    factory: str
    environment: Environment


Candidates = Component | Mapping[str, Component]
"""One backend, or for ``--backend auto`` all of them by name."""


@dataclass(frozen=True)
class PerBlock:
    """The backend of each physics block of a coupled case, by the block's name (ADR 0091)."""

    backends: Mapping[str, Candidates]
    alternatives: Mapping[str, Alternatives] = field(default_factory=dict)
    """The other backends, for each block whose backend was named."""


Backends = Candidates | PerBlock


@dataclass
class RunResult:
    """What :func:`run_case` did: the record written and the issues found."""

    directory: Path
    record: dict[str, Any]
    issues: list[Issue] = field(default_factory=list)
    blocks: dict[str, dict[str, Any]] = field(default_factory=dict)
    """The record of each physics block's own run, for a coupled case (ADR 0091)."""

    @property
    def ok(self) -> bool:
        """True when the run succeeded."""
        return bool(self.record["status"] == "succeeded")


@dataclass
class DryRunResult:
    """What :func:`dry_run_case` found: the mesh and the unknowns of each system (ADR 0078).

    ``status`` is ``counted`` when the backend set up every system; otherwise
    ``invalid``, ``refused`` or ``failed``, as a run would end, with the issues.
    """

    status: Literal["invalid", "refused", "failed", "counted"]
    backend: str | None
    mesh: dict[str, Any] | None
    dofs: dict[str, int] | None
    issues: list[Issue] = field(default_factory=list)
    selection: dict[str, Any] | None = None
    """How ``--backend auto`` chose, as a run records it (ADR 0079)."""
    blocks: dict[str, Any] | None = None
    """For a coupled case, each block's ``backend``, ``mesh``, ``dofs`` and ``selection``."""
    problem: dict[str, Any] | None = None
    """The problem in words with the total of each load, once there is a mesh (ADR 0104)."""

    @property
    def ok(self) -> bool:
        """True when the systems were counted."""
        return self.status == "counted"


def dry_run_case(
    case_file: Path,
    *,
    mesher: Component,
    backend: Backends,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
    jobs_directory: Path | None = None,
    alternatives: Alternatives | None = None,
) -> DryRunResult:
    """Mesh ``case_file`` and count the unknowns of each system, without solving (ADR 0078).

    The case takes the path of a run up to the engine, with its checks, refusals and
    limits; the backend then sets up its systems, reports their sizes and stops. All of
    it happens in a temporary directory, removed afterwards: a dry run leaves no record.
    """
    case_file = case_file.absolute()
    with tempfile.TemporaryDirectory(prefix="omsys-dry-run-") as scratch:
        directory = Path(scratch) / "run"
        claim(directory, "run")
        builder = _Record(directory, case_file, None, counting=True)
        try:
            builder.run(mesher, backend, limits, requested_wall_time, jobs_directory, alternatives)
        except Exception as err:
            builder.fail(_unexpected("dry run", err))
        status = builder.status
        counted = status == "succeeded"
        dofs = (builder.diagnostics or {}).get("dofs") if counted else None
        return DryRunResult(
            status="counted" if status == "succeeded" else status,
            backend=builder.backend["name"] if builder.backend else None,
            mesh=builder.mesh_summary(),
            dofs=dofs,
            issues=[_detached(i, directory) for i in builder.issues],
            selection=builder.selection,
            problem=builder.problem,
            blocks={
                name: {
                    "backend": block.backend["name"] if block.backend else None,
                    "mesh": block.mesh_summary(),
                    "dofs": (block.diagnostics or {}).get("dofs") if counted else None,
                    "selection": block.selection,
                }
                for name, block in builder.blocks.items()
            }
            or None,
        )


def _detached(issue: Issue, directory: Path) -> Issue:
    """Return ``issue`` without the paths of the temporary ``directory``, still in place."""

    def inside(text: str) -> bool:
        words = [w.strip("`'\",.;:()") for w in text.split()]
        paths = [w for w in words if "/" in w]  # a run's files are named as paths in it
        return str(directory) in text or any((directory / w).exists() for w in paths)

    fix = issue.fix
    if fix is not None and inside(fix):
        fix = "run the case with `omsys run` to keep its engine log"  # this one is removed
    message = issue.message.replace(str(directory) + os.sep, "")
    return dataclasses.replace(issue, message=message, fix=fix)


@cache
def run_record_schema() -> dict[str, Any]:
    """Return the JSON Schema of ``run.json``."""
    text = files("omsys.pipeline").joinpath("schemas", "run-v1.schema.json").read_text("utf-8")
    schema: dict[str, Any] = json.loads(text)
    return schema


def run_case(
    case_file: Path,
    directory: Path,
    *,
    mesher: Component,
    backend: Backends,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
    jobs_directory: Path | None = None,
    source_directory: Path | None = None,
    alternatives: Alternatives | None = None,
    retry_alternatives: bool = False,
    continues: Path | None = None,
) -> RunResult:
    """Run ``case_file`` into the new or empty ``directory`` and write ``run.json``.

    Relative paths in the case resolve against ``source_directory``, by default the case
    file's own directory: a case written elsewhere from another keeps that one's files.
    ``alternatives`` are the other backends, named when the chosen one refuses (ADR 0068).
    ``backend`` given as candidates by name has omsys choose among them (ADR 0079).
    ``retry_alternatives`` tries other solver settings, then other accepted backends,
    after a failed solve, recording every attempt (ADR 0080).
    ``continues`` is the directory of an earlier run of the case, to go on from its latest
    checkpoint (ADR 0134).
    """
    case_file, directory = case_file.absolute(), directory.absolute()  # steps run elsewhere
    claim(directory, "run")
    builder = _Record(directory, case_file, source_directory)
    builder.retry = retry_alternatives
    builder.earlier = None if continues is None else continues.absolute()
    try:
        builder.run(mesher, backend, limits, requested_wall_time, jobs_directory, alternatives)
    except Exception as err:  # recorded: a run directory always holds its run.json
        builder.fail(_unexpected("run", err))
    except BaseException:
        builder.fail(Issue("run.interrupted", "", "the run was interrupted"))
        builder.finish()
        raise
    return builder.finish()


def write_run_report(directory: Path) -> list[Path]:
    """Write the report of the run in ``directory`` again from its ``run.json``."""
    return write_report(directory, read_record(directory, run_record_schema()))


class RunDirectoryNotEmpty(Exception):
    """The run directory holds files; nothing was written to it."""

    def __init__(self, issue: Issue) -> None:
        """Carry ``issue``."""
        super().__init__(issue.message)
        self.issue = issue


CLAIM = "case"
"""The folder whose creation claims a run directory: only one run can create it."""


def claim(directory: Path, what: str = "run", folder: str = CLAIM) -> None:
    """Make ``directory`` this run's own, or raise RunDirectoryNotEmpty.

    The directory must be new or empty. Creating ``CLAIM`` in it is atomic, so of two
    runs started into the same directory at once, only one gets it. ``folder`` is the
    folder created, ``case`` for a run.
    """
    issue = Issue(
        "run.directory_not_empty",
        "",
        f"the {what} directory {directory} is not empty",
        fix="choose a new directory; a run never overwrites another",
    )
    if directory.exists() and any(directory.iterdir()):
        raise RunDirectoryNotEmpty(issue)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        (directory / folder).mkdir()
    except FileExistsError:
        raise RunDirectoryNotEmpty(issue) from None


class _Record:
    """Builds the run record step by step; ``finish`` writes it."""

    def __init__(
        self,
        directory: Path,
        case_file: Path,
        source: Path | None = None,
        *,
        counting: bool = False,
    ) -> None:
        self.directory = directory
        self.counting = counting
        """A dry run: the engine counts its systems and solves nothing (ADR 0078)."""
        self.case_file = case_file
        self.started = dt.datetime.now(dt.UTC)
        self.clock = time.monotonic()
        self.status: Status = "invalid"
        self.issues: list[Issue] = []
        self.validation: ValidationResult | None = None
        self.data: Any = None
        self.case_bytes = b""
        self.case_copy = Path("case") / case_file.name
        self.case_directory = source.resolve() if source else case_file.resolve().parent
        self.input_files: list[dict[str, Any]] = []
        self.si: SICase | None = None
        self.system: SISystem | None = None
        """The case, when it is a dynamic system and not a field problem (ADR 0130)."""
        self.mesh: dict[str, Any] | None = None
        self.backend: dict[str, Any] | None = None
        self.environments: dict[str, EnvironmentRecord] = {}
        self.runners: list[tuple[str, SubprocessRunner]] = []
        self.results: list[dict[str, Any]] = []
        self.result_digests: list[dict[str, Any]] = []
        self.diagnostics: dict[str, Any] | None = None
        self.timings: dict[str, float] = {}
        self.checks: list[str] = []
        self.post_solve: list[dict[str, Any]] | None = None
        self.problem: dict[str, Any] | None = None
        self.assumptions: list[dict[str, Any]] | None = None
        self.pictures: dict[str, Any] | None = None
        self.retry = False
        """``--retry-alternatives``: try the alternatives after a failed solve (ADR 0080)."""
        self.earlier: Path | None = None
        """The run this one continues (ADR 0134)."""
        self.native: Path | None = None
        """The native case of the last attempt to solve."""
        self.continues: list[dict[str, Any]] | None = None
        """That run and those it continued itself, the first one first."""
        self.attempts: list[dict[str, Any]] | None = None
        self.choices: dict[str, Any] | None = None
        self.ranked: list[tuple[str, Component, Preflight]] = []
        """The other backends ``auto`` accepted, in rank order, for a retry."""
        self.selection: dict[str, Any] | None = None
        """How ``--backend auto`` chose, when it did (ADR 0079)."""
        self.deadline: float | None = None
        """When the run's wall time ends, as a ``time.monotonic()`` value (ADR 0053)."""
        self.limits: Limits | None = None
        self.whole = directory
        """The folder the disk limit counts: the coupled run's, for one of its blocks."""
        self.blocks: dict[str, _Record] = {}
        """The run of each physics block of a coupled case, by name (ADR 0091)."""
        self.coupling: dict[str, Any] | None = None
        self.stop: threading.Event | None = None
        """For a block of a coupled run: set when the other block's solver gave up."""
        self.found: list[Issue] = []
        """The issues as found, with the machine's own paths."""

    # --- the run ---------------------------------------------------------------------

    def run(
        self,
        mesher: Component,
        backend: Backends,
        limits: Limits | None,
        requested_wall_time: float | None,
        jobs_directory: Path | None,
        alternatives: Alternatives | None,
    ) -> None:
        self.limits = limits
        if limits is not None:
            wall_time = limits.wall_time
            if requested_wall_time is not None:
                wall_time = min(wall_time, requested_wall_time)
            self.deadline = self.clock + wall_time
        if not self.validate() or not self.resume():
            return
        self.environment(Environment("omsys", python=(sys.executable,)))
        if self.system is not None:
            self.run_system(backend, requested_wall_time, jobs_directory, alternatives)
            return
        assert self.si is not None
        if self.si.case.coupling and not self.si.monolithic:
            self.run_coupled(mesher, backend, requested_wall_time, jobs_directory, alternatives)
            return
        if len(self.si.case.physics) > 1 and not self.si.monolithic:
            self.run_in_turn(mesher, backend, requested_wall_time, jobs_directory, alternatives)
            return
        if isinstance(backend, PerBlock):
            self.add([wrong_blocks(backend, self.si)])
            self.status = "refused"
            return
        try:
            accepted = self.accept(mesher, backend, requested_wall_time, alternatives)
            if accepted is None:
                return
            if self.si.monolithic:
                self.coupling = coupling.as_one(self.si)
            with self.slot(jobs_directory):
                mesh = self.prepare(mesher, accepted[1])
                if mesh is not None:
                    self.solve(*accepted, mesh)
        except TooManyJobs as err:
            self.add([err.issue])
            self.status = "refused"
        except StepFailed as failed:
            self.add([failed.issue])
            self.status = "failed"

    def resume(self) -> bool:
        """Start from the checkpoint of the run to continue, if there is one to continue."""
        if self.earlier is None:
            return True
        assert self.validation is not None
        try:
            found = continuation.find(self.earlier, self.validation, self.input_files, self.si)
        except continuation.CannotContinue as err:
            self.add([err.issue])
            self.status = "refused"
            return False
        assert self.si is not None
        self.si = self.si.model_copy(update={"continued": found.checkpoint})
        self.continues = found.runs(self.directory)
        return True

    def slot(self, jobs_directory: Path | None) -> AbstractContextManager[Path | None]:
        """Return the job slot the run holds while it meshes and solves (ADR 0053)."""
        return nullcontext() if self.limits is None else job_slot(self.limits, jobs_directory)

    # --- a dynamic system (ADR 0130) ---------------------------------------------------

    def run_system(
        self,
        backend: Backends,
        requested_wall_time: float | None,
        jobs_directory: Path | None,
        alternatives: Alternatives | None,
    ) -> None:
        """Integrate the system; there is nothing to mesh."""
        assert self.system is not None
        if isinstance(backend, PerBlock):
            self.add([no_blocks(backend)])
            self.status = "refused"
            return
        try:
            accepted = self.accept(None, backend, requested_wall_time, alternatives)
            if accepted is None:
                return
            remote, checked = accepted
            self.problem = systems.statement(self.system, self.case_record()["values"])
            self.status = "failed"
            if self.counting:
                self.diagnostics = {"dofs": {"states": len(self.system.states)}}
                self.status = "succeeded"
                return
            with self.slot(jobs_directory):
                self.integrate(remote, checked)
        except TooManyJobs as err:
            self.add([err.issue])
            self.status = "refused"
        except StepFailed as failed:
            self.add([failed.issue])
            self.status = "failed"

    def integrate(self, remote: RemoteBackend, checked: Preflight) -> None:
        """Run the integration, keep its result and check it."""
        assert self.system is not None and self.backend is not None
        resources = checked.resources
        if self.deadline is not None:
            left = self.deadline - time.monotonic()
            if left <= 0:
                self.add([_out_of_time(self.limits)])
                return
            resources = resources.model_copy(update={"wall_time": left})
        native = self.directory / "native"
        outcome = remote.integrate(self.system, native, resources)
        self.backend["settings"] = dict(outcome.settings)
        self.backend["methods"] = []  # those of its manifest are for fields
        self.timings = dict(outcome.timings)
        self.add(list(outcome.issues))
        self.diagnostics = {
            "converged": outcome.file is not None and self.ok_so_far(),
            "convergence": [],
            "dofs": {"states": len(self.system.states)},
            "reactions": [],
            "messages": [],
        }
        if outcome.file is None or not self.ok_so_far():
            return
        self.checks.append("results")
        try:
            history = histories.read_history(outcome.file)
            if list(history.values) != list(self.system.states):
                raise ValueError("its columns are not the states of the system")
        except (OSError, ValueError) as err:
            message = f"the backend's result cannot be read: {err}"
            self.add([Issue("run.missing_result", "/results/0", message)])
            return
        self.keep_file(outcome.file, histories.FORMAT, systems.fields(self.system))
        self.checks.append("post_solve")
        self.post_solve, issues = systems.checks(self.system, outcome, history)
        self.add(issues)
        if self.ok_so_far():
            self.status = "succeeded"

    def accept(
        self,
        mesher: Component | None,
        backend: Candidates,
        requested_wall_time: float | None,
        alternatives: Alternatives | None,
    ) -> tuple[RemoteBackend, Preflight] | None:
        """Make the checks before anything runs; None, with the status set, when one refuses."""
        case = self.system or self.si
        assert case is not None
        named = [] if mesher is None else [mesher]
        for component in [*named, *([backend] if isinstance(backend, Component) else [])]:
            if not self.environment(component.environment):
                self.status = "failed"
                return None
        self.checks.append("before_run")
        if isinstance(backend, Component):
            remote = RemoteBackend(backend.factory, self.runner("backend", backend.environment))
            checked = preflight(
                remote,
                case,
                limits=self.limits,
                requested_wall_time=requested_wall_time,
                alternatives=alternatives,
                deadline=self.deadline,
            )
        else:
            picked = self.select(backend, self.limits, requested_wall_time)
            if picked is None:
                self.status = "refused"
                return None
            backend, checked = picked
            remote = RemoteBackend(backend.factory, self.runner("backend", backend.environment))
        self.describe_backend(checked.manifest, backend)
        self.add(checked.issues)
        if self.continues is not None and checked.ok:
            before = self.continues[-1]["backend"]
            if before != checked.manifest.name:
                self.add([continuation.other_backend(before, checked.manifest.name)])
                self.status = "refused"
                return None
        if not checked.ok:
            self.status = "refused"
            return None
        if self.counting:
            if not checked.manifest.dry_run:
                self.add([_no_dry_run(checked.manifest.name)])
                self.status = "refused"
                return None
            resources = checked.resources.model_copy(update={"count_only": True})
            checked = dataclasses.replace(checked, resources=resources)
        return remote, checked

    def prepare(self, mesher: Component, checked: Preflight) -> Mesh | None:
        """Mesh the case and check the mesh; None, with the status set, when it cannot run."""
        assert self.si is not None
        self.status = "failed"
        if self.earlier is None:
            mesh = self.make_mesh(mesher, self.si)
        else:
            self.mesh, mesh = continuation.copy_mesh(self.earlier, self.directory)
        if mesh is None:
            return None
        self.checks.append("mesh")
        issues = check_mesh(checked.manifest, self.si, mesh)
        self.add(issues)
        if any(i.severity == "error" for i in issues):
            self.status = "refused"
            return None
        assert self.mesh is not None
        values = self.case_record()["values"]
        self.problem = statement.problem(self.directory, self.si, self.mesh, values)
        return mesh

    # --- a coupled run (ADR 0091) ------------------------------------------------------

    def run_coupled(
        self,
        mesher: Component,
        backend: Backends,
        requested_wall_time: float | None,
        jobs_directory: Path | None,
        alternatives: Alternatives | None,
    ) -> None:
        """Run each physics block with its own backend, the two solvers at the same time."""
        assert self.si is not None
        self.status = "refused"
        if self.retry:
            self.add([_no_coupled_retry()])
            return
        named = self.for_each_block(backend, alternatives)
        if named is None:
            return
        names = list(named.backends)
        stop = threading.Event()
        try:
            accepted = self.accept_blocks(
                coupling.parts(self.si), mesher, named, requested_wall_time, stop
            )
            listener = self.listener(accepted)
            if len(accepted) < len(names) or not self.ok_so_far():
                return
            with self.slot(jobs_directory):
                meshes = self.prepare_blocks(mesher, accepted)
                if len(meshes) < len(names):
                    return
                if self.counting:
                    for name, block in self.blocks.items():
                        with block.contained():
                            block.solve(*accepted[name], meshes[name])
                    return
                self.configure(meshes[names[0]].dimension, listener)
                self.solve_together(accepted, meshes, stop)
        except TooManyJobs as err:
            self.add([err.issue])
        finally:
            self.gather()

    def run_in_turn(
        self,
        mesher: Component,
        backend: Backends,
        requested_wall_time: float | None,
        jobs_directory: Path | None,
        alternatives: Alternatives | None,
    ) -> None:
        """Run the physics blocks one after the other, each with the fields of those before it.

        Every block is checked and meshed before the first is solved (ADR 0109).
        """
        assert self.si is not None
        self.status = "refused"
        named = self.for_each_block(backend, alternatives)
        if named is None:
            return
        parts = sequence.parts(self.si)
        try:
            accepted = self.accept_blocks(
                parts, mesher, named, requested_wall_time, threading.Event()
            )
            if len(accepted) < len(parts):
                return
            with self.slot(jobs_directory):
                meshes = self.prepare_blocks(mesher, accepted)
                if len(meshes) < len(parts):
                    return
                files: dict[tuple[str, str], Path] = {}
                for name, block in self.blocks.items():
                    assert block.si is not None
                    if not self.counting:
                        block.si = sequence.with_results(block.si, files)
                    with block.contained():
                        block.solve(*accepted[name], meshes[name])
                    if block.status != "succeeded":
                        return
                    for result in block.results:
                        for item in result["fields"]:
                            files[name, item["name"]] = block.directory / result["file"]
        except TooManyJobs as err:
            self.add([err.issue])
        finally:
            self.gather()

    def for_each_block(
        self, backend: Backends, alternatives: Alternatives | None
    ) -> PerBlock | None:
        """Return the backend of each physics block; None when they name other blocks."""
        assert self.si is not None
        names = [plain(name) for name in self.si.case.physics]
        if not isinstance(backend, PerBlock):
            same = {} if alternatives is None else dict.fromkeys(names, alternatives)
            return PerBlock(dict.fromkeys(names, backend), same)
        if set(backend.backends) != set(names):
            self.add([wrong_blocks(backend, self.si)])
            return None
        return backend

    def accept_blocks(
        self,
        parts: Mapping[str, SICase],
        mesher: Component,
        backend: PerBlock,
        requested_wall_time: float | None,
        stop: threading.Event,
    ) -> dict[str, tuple[RemoteBackend, Preflight]]:
        """Make the record of each block, and the checks before any of them runs."""
        for name, si in parts.items():
            self.blocks[name] = self.block(name, si, stop)
        accepted = {}
        for name, block in self.blocks.items():
            others = backend.alternatives.get(name)
            candidates = backend.backends[name]
            with block.contained():
                answer = block.accept(mesher, candidates, requested_wall_time, others)
                if answer is not None:
                    accepted[name] = answer
        return accepted

    def prepare_blocks(
        self, mesher: Component, accepted: Mapping[str, tuple[RemoteBackend, Preflight]]
    ) -> dict[str, Mesh]:
        """Mesh each block and check its mesh; return the meshes that can be used."""
        meshes = {}
        for name, block in self.blocks.items():
            with block.contained():
                mesh = block.prepare(mesher, accepted[name][1])
                if mesh is not None:
                    meshes[name] = mesh
        return meshes

    def block(self, name: str, si: SICase, stop: threading.Event) -> _Record:
        """Return the record of one physics block's run, in a run directory of its own."""
        directory = self.directory / "blocks" / name
        claim(directory)
        block = _Record(directory, self.case_file, self.case_directory, counting=self.counting)
        shutil.copyfile(self.directory / self.case_copy, directory / block.case_copy)
        block.case_bytes, block.data = self.case_bytes, self.data
        block.validation, block.input_files = self.validation, self.input_files
        block.si, block.stop, block.whole = si, stop, self.directory
        block.limits, block.deadline, block.retry = self.limits, self.deadline, self.retry
        block.checks, block.status = ["case"], "refused"
        block.environment(Environment("omsys", python=(sys.executable,)))
        return block

    @contextmanager
    def contained(self) -> Iterator[None]:
        """Keep what stops this block's run in its own record."""
        try:
            yield
        except StepFailed as failed:
            self.add([failed.issue])
            self.status = "failed"
        except Exception as err:
            self.fail(_unexpected("run", err))

    def listener(self, accepted: Mapping[str, tuple[RemoteBackend, Preflight]]) -> str | None:
        """Return the block whose solver waits for the other to connect, if one has to."""
        found = []
        for name, (_, checked) in accepted.items():
            si = self.blocks[name].si
            assert si is not None
            (physics,) = (block.root.type for block in si.case.physics.values())
            support = checked.manifest.physics[physics].coupling
            if support is not None and support.listens:
                found.append(name)
        if len(found) > 1:
            self.add([coupling.both_listen(self.blocks[found[0]].si, found)])
        return found[0] if found else None

    def configure(self, dimension: int, listener: str | None) -> None:
        """Write preCICE's configuration and give it to both blocks."""
        assert self.si is not None
        directory = self.directory / "coupling"
        directory.mkdir()
        port = None if listener is None else _free_port()
        text = coupling.configuration(self.si, dimension, directory, listener=listener, port=port)
        file = directory / "precice-config.xml"
        file.write_text(text, "utf-8")
        for name, block in self.blocks.items():
            assert block.si is not None and block.si.coupling is not None
            part = block.si.coupling.model_copy(
                update={"configuration": file, "port": port if name == listener else None}
            )
            block.si = block.si.model_copy(update={"coupling": part})

    def solve_together(
        self,
        accepted: Mapping[str, tuple[RemoteBackend, Preflight]],
        meshes: Mapping[str, Mesh],
        stop: threading.Event,
    ) -> None:
        """Run both solvers at once. When one gives up, stop the other, which waits for it."""

        def solve(name: str) -> None:
            block = self.blocks[name]
            finished = False
            with contextlib.suppress(KeyboardInterrupt), block.contained():
                block.solve(*accepted[name], meshes[name])
                finished = True
            if not finished:
                stop.set()

        threads = [threading.Thread(target=solve, args=(name,)) for name in self.blocks]
        for thread in threads:
            thread.start()
        try:
            for thread in threads:
                thread.join()
        except BaseException:  # an interrupt reaches this thread only
            stop.set()
            for thread in threads:
                thread.join()
            raise
        check_interrupted()

    def gather(self) -> None:
        """Take the coupled run's status, issues and results from its blocks."""
        assert self.si is not None
        seen = set()
        self.problem = statement.together([b.problem for b in self.blocks.values()])
        for name, block in self.blocks.items():
            for issue in block.found:
                pointer = issue.pointer or f"/physics/{name}"
                key = (issue.code, pointer, issue.message)
                if issue.code != "run.other_block_stopped" and key not in seen:
                    seen.add(key)
                    self.add([dataclasses.replace(issue, pointer=pointer)])
            for result in block.results:
                file = f"blocks/{name}/{result['file']}"
                self.results.append({**result, "file": file, "block": name})
        broken = [block.status for block in self.blocks.values() if not block.ok_so_far()]
        if self.si.case.coupling:
            natives = {name: block.directory / "native" for name, block in self.blocks.items()}
            self.coupling, issues = coupling.outcome(self.si, natives)
            self.add(issues)
        if broken:
            self.status = "failed" if "failed" in broken else "refused"
        elif all(block.status == "succeeded" for block in self.blocks.values()):
            self.status = "succeeded" if self.ok_so_far() else "failed"
        for block in self.blocks.values():
            if block.status != "succeeded" and block.ok_so_far():
                block.add([_other_block("its solver was not started")])
                block.status = "refused"

    def solve(self, backend: RemoteBackend, checked: Preflight, mesh: Mesh) -> None:
        """Solve, keep the results and check them."""
        si = self.si
        assert si is not None
        run = self.attempt(backend, checked, si, mesh, self.limits)
        if self.stop is not None and not self.ok_so_far():
            self.stop.set()  # the other solver would wait for this one
        if run is None:
            return
        if self.counting:
            if not self.ok_so_far():
                return
            if self.diagnostics is None or not self.diagnostics["dofs"]:
                name = self.backend["name"] if self.backend else "the backend"
                self.add(
                    [
                        Issue(
                            "run.not_counted",
                            "",
                            f"{name} finished its dry run without counting any unknowns",
                            fix="report this as a fault in the backend",
                        )
                    ]
                )
                return
            self.status = "succeeded"
            return
        if run.results is None or not self.ok_so_far():
            return
        if self.keep_results(run, si) and self.ok_so_far():
            self.check_solution(si)
            if self.ok_so_far():
                self.status = "succeeded"

    def plan(
        self, backend: RemoteBackend, checked: Preflight, si: SICase
    ) -> list[tuple[str, RemoteBackend | Component, Preflight, SolverChoices | None]]:
        """Return the attempts to make, in order.

        One, or with ``--retry-alternatives`` the alternatives of ADR 0080, then the
        other backends ``auto`` accepted.
        """

        def choices_of(manifest: Manifest) -> SolverChoices | None:
            return choose_solver(si) if manifest.solver_choices and not self.counting else None

        first = choices_of(checked.manifest)
        name = (self.selection or {}).get("chosen") or checked.manifest.name
        attempts: list[tuple[str, RemoteBackend | Component, Preflight, SolverChoices | None]]
        attempts = [(name, backend, checked, first)]
        if not self.retry:
            return attempts
        if first is not None:
            attempts += [(name, backend, checked, alt) for alt in alternatives(si, first)]
        for other, component, answer in self.ranked if self.earlier is None else ():
            own = choices_of(answer.manifest)
            attempts.append((other, component, answer, own))
            if own is not None:
                attempts += [(other, component, answer, alt) for alt in alternatives(si, own)]
        return attempts

    def attempt(
        self,
        backend: RemoteBackend,
        checked: Preflight,
        si: SICase,
        mesh: Mesh,
        limits: Limits | None,
    ) -> BackendRun | None:
        """Run the backend; return the last run.

        With ``--retry-alternatives``, the alternatives follow a failed solve, each in a
        native directory of its own.
        """
        planned = self.plan(backend, checked, si)
        if self.retry:
            self.attempts = []
        run: BackendRun | None = None
        for n, (name, target, answer, choices) in enumerate(planned, start=1):
            left = None if self.deadline is None else self.deadline - time.monotonic()
            if left is not None and left <= 0:  # before the record names another backend
                if run is not None:
                    self.finish_attempts(run)
                self.add([_out_of_time(self.limits)])
                return None
            if isinstance(target, Component):  # another backend: auto's next in rank
                issues = check_mesh(answer.manifest, si, mesh)
                if any(i.severity == "error" for i in issues):
                    self.record_attempt(n, name, choices, None, issues)
                    continue
                remote = RemoteBackend(
                    target.factory, self.runner(f"backend-{name}", target.environment)
                )
                self.describe_backend(answer.manifest, target)
            else:
                remote = target
            if left is not None:  # the engine gets what is left of the wall time (ADR 0053)
                resources = answer.resources.model_copy(update={"wall_time": left})
                answer = dataclasses.replace(answer, resources=resources)
            case = si if choices is None else si.model_copy(update={"choices": choices})
            native = self.directory / ("native" if n == 1 else f"native-{n}")
            self.native = native
            run = execute(
                remote, answer, case, mesh, native, limits, BackendRun(), disk_root=self.whole
            )
            self.choices = None if choices is None else choices.model_dump(mode="json")
            errors = [i for i in run.issues if i.severity == "error"]
            last = n == len(planned)
            self.record_attempt(n, name, choices, native, run.issues)
            if self.retry and errors and not last and all(i.code in RETRY_ON for i in errors):
                continue  # the failed attempt is in `attempts`, not the run's issues
            self.finish_attempts(run)
            return run
        if run is not None:  # the attempts after the last that ran were refused
            self.finish_attempts(run)
        return run

    def finish_attempts(self, run: BackendRun) -> None:
        """Make the last attempt that ran the run's, and say whether it retried."""
        self.record_backend_run(run)
        if self.attempts is not None and len(self.attempts) > 1:
            self.add([_retried(self.attempts)])

    def record_attempt(
        self,
        n: int,
        name: str,
        choices: SolverChoices | None,
        native: Path | None,
        issues: list[Issue],
    ) -> None:
        if self.attempts is None:
            return
        errors = [i for i in issues if i.severity == "error"]
        self.attempts.append(
            {
                "attempt": n,
                "backend": name,
                "choices": None if choices is None else choices.model_dump(mode="json"),
                "native": None if native is None else _inside(native, self.directory),
                "status": "failed" if errors else "solved",
                "issues": [
                    {
                        "code": i.code,
                        "severity": i.severity,
                        "pointer": i.pointer,
                        "message": i.message,
                    }
                    for i in issues
                ],
            }
        )

    def check_solution(self, si: SICase) -> None:
        """Check the solve and the model's assumptions once the results are kept."""
        self.checks.append("post_solve")
        partial = {
            "mesh": self.mesh,
            "results": self.results,
            "diagnostics": self.diagnostics,
            "backend": self.backend,
        }
        try:
            self.post_solve, issues = post_solve(self.directory, si, partial)
        except Exception as err:  # the run and its results stand without the checks
            self.post_solve = []
            message = f"the checks after the solve stopped: {type(err).__name__}: {err}"
            issues = [Issue("check.not_checked", "", message)]
        try:
            self.assumptions, more = assumptions(self.directory, si, partial)
        except Exception as err:
            message = f"the assumption checks stopped: {type(err).__name__}: {err}"
            more = [Issue("check.not_checked", "", message)]
        self.add(issues + more)
        try:
            self.pictures = write_all(self.directory, partial)
        except Exception as err:  # as above
            why = f"drawing stopped: {type(err).__name__}: {err}"
            names = [f["name"] for file in self.results for f in file["fields"]]
            self.pictures = {"drawn": [], "left_out": [{"field": n, "reason": why} for n in names]}

    def ok_so_far(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def add(self, issues: list[Issue]) -> None:
        # A later issue about a property read from a material file points at its `$ref`.
        self.found += issues
        files = self.validation.material_files if self.validation else []
        self.issues += [
            _relative(from_file(i, files), self.directory, self.case_directory) for i in issues
        ]

    def fail(self, issue: Issue) -> None:
        """Record an error that stopped the run."""
        self.found.append(issue)
        self.issues.append(issue)
        self.status = "failed"

    def validate(self) -> bool:
        shutil.copyfile(self.case_file, self.directory / self.case_copy)  # case/ is the claim
        self.case_bytes = (self.directory / self.case_copy).read_bytes()
        self.checks.append("case")
        try:
            text = self.case_bytes.decode("utf-8")
        except UnicodeDecodeError as err:
            self.add([Issue("file.invalid_yaml", "", f"the case file is not UTF-8 text: {err}")])
            return False
        self.validation = validate_case_text(text, directory=self.case_directory)
        self.data = self.validation.data
        self.add(self.validation.issues)
        self.input_files = self.inputs(self.data if isinstance(self.data, dict) else {})
        self.input_files += [
            {"pointer": f.pointer, "file": f.file, "sha256": f.sha256}
            for f in self.validation.material_files
        ]
        if not self.validation.ok:
            return False
        if self.validation.kind == histories.PHYSICS:
            self.system = SISystem.from_validation(self.validation)
            return True
        self.si = SICase.from_validation(self.validation, source_directory=self.case_directory)
        return True

    def environment(self, environment: Environment) -> bool:
        reason = self.describe(environment)
        if reason is not None:
            self.add(
                [
                    Issue(
                        "run.environment_unavailable",
                        "",
                        f"the environment {environment.name!r} could not be started: {reason}",
                        fix=f"install it, for example with `pixi install -e {environment.name}`",
                    )
                ]
            )
            return False
        return True

    def describe(self, environment: Environment) -> str | None:
        """Record ``environment``; return why it could not be started, if it could not."""
        if environment.name in self.environments:
            return None
        try:
            self.environments[environment.name] = describe_environment(environment, self.directory)
        except (EnvironmentNotDescribed, OSError, ValueError, subprocess.SubprocessError) as err:
            return str(err) or type(err).__name__
        return None

    def select(
        self,
        candidates: Mapping[str, Component],
        limits: Limits | None,
        requested_wall_time: float | None,
    ) -> tuple[Component, Preflight] | None:
        """Ask every candidate about the case and rank their answers (ADR 0079)."""
        case = self.system or self.si
        assert case is not None
        refused = over_limits(case, limits, requested_wall_time)
        if refused:  # as for a named backend: no choice is made (ADR 0079)
            self.add(refused)
            return None
        answers: list[Answer] = []
        for name, component in sorted(candidates.items()):
            reason = self.describe(component.environment)
            if reason is not None:
                answers.append(Answer(name, unavailable=f"its environment did not start: {reason}"))
                continue
            remote = RemoteBackend(
                component.factory, self.runner(f"choose-{name}", component.environment)
            )
            try:
                checked = preflight(
                    remote,
                    case,
                    limits=limits,
                    requested_wall_time=requested_wall_time,
                    deadline=self.deadline,
                )
            except StepFailed as failed:
                answers.append(Answer(name, unavailable=failed.issue.message))
                continue
            except (OSError, ValueError) as err:  # such as a manifest omsys cannot read
                answers.append(Answer(name, unavailable=f"{type(err).__name__}: {err}"))
                continue
            answers.append(Answer(name, preflight=checked))
        selection = choose(answers, case)
        self.selection = selection.record
        if selection.chosen is None:
            issue = selection.issue
            assert issue is not None
            self.add([issue])
            return None
        answer = next(a for a in answers if a.name == selection.chosen)
        assert answer.preflight is not None
        accepted = [c["name"] for c in selection.record["candidates"] if c["status"] == "accepted"]
        others = [
            (a.name, candidates[a.name], a.preflight)
            for a in answers
            if a.name in accepted and a.preflight is not None
        ]
        self.ranked = sorted(  # as the rules rank them: fewest warnings, then name
            others, key=lambda o: (sum(i.severity == "warning" for i in o[2].issues), o[0])
        )
        return candidates[selection.chosen], answer.preflight

    def runner(self, role: str, environment: Environment) -> SubprocessRunner:
        # No step runs past the run's wall time; the engine run, which stops itself at
        # the wall time, is given a grace period to report it (ADR 0052, ADR 0053).
        deadline = None if self.deadline is None else self.deadline + RUN_GRACE
        limits, stop = self.limits, self.stop
        watch = None
        if stop is not None or (limits is not None and limits.disk is not None):

            def watch() -> Issue | None:
                if stop is not None and stop.is_set():
                    return _other_block("its solver was stopped")
                return None if limits is None else next(iter(check_disk(self.whole, limits)), None)

        runner = SubprocessRunner(
            environment, self.directory / "steps" / role, deadline=deadline, watch=watch
        )
        self.runners.append((role, runner))
        return runner

    def make_mesh(self, mesher: Component, si: SICase) -> Mesh | None:
        remote = RemoteMesher(mesher.factory, self.runner("mesher", mesher.environment))
        manifest = remote.capabilities()
        outcome = remote.mesh(si, self.directory / "mesh")
        self.add(outcome.issues)
        if outcome.mesh is None:
            return None
        mesh = outcome.mesh
        self.mesh = {
            "mesher": {
                "name": manifest.name,
                "version": manifest.version,
                "contract": manifest.contract,
                "environment": mesher.environment.name,
            },
            "file": _inside(mesh.path, self.directory),
            "format": mesh.format,
            "dimension": mesh.dimension,
            "nodes": mesh.nodes,
            "cells": mesh.cells,
            "regions": {
                name: region.model_dump(mode="json")
                for name, region in sorted(mesh.regions.items())
            },
            "refinements": [r.model_dump(mode="json") for r in mesh.refinements],
        }
        return mesh

    def describe_backend(self, manifest: Manifest, backend: Component) -> None:
        self.backend = {
            "name": manifest.name,
            "version": manifest.version,
            "engine": manifest.engine,
            "contract": manifest.contract,
            "environment": backend.environment.name,
            "methods": list(manifest.methods),
            "settings": {},
            "native": [],
        }

    def record_backend_run(self, run: BackendRun) -> None:
        self.add(run.issues)
        if run.native is not None and self.backend is not None:
            self.backend["settings"] = dict(run.native.settings)
            self.backend["native"] = [
                _inside(run.native.directory / f, self.directory) for f in run.native.files
            ]
        if run.diagnostics is not None:
            d = run.diagnostics
            self.diagnostics = {
                "converged": d.converged,
                "convergence": [r.model_dump(mode="json") for r in d.convergence],
                "dofs": dict(sorted(d.dofs.items())),
                "reactions": [
                    r.model_dump(mode="json")
                    for r in d.reactions
                    if all(math.isfinite(v) for v in r.values)  # run.json holds numbers only
                ],
                "messages": [m.model_dump(mode="json") for m in d.messages],
            }
            if d.steps:
                self.diagnostics["steps"] = [s.model_dump(mode="json") for s in d.steps]
            if d.last_steps is not None and run.native is not None:
                folder = run.native.directory / d.last_steps
                self.diagnostics["last_steps"] = _inside(folder, self.directory)
            self.timings = dict(d.timings)

    def keep_results(self, run: BackendRun, si: SICase) -> bool:
        """Check the result files against the catalog and place them in ``results/``."""
        assert run.results is not None
        self.checks.append("results")
        known = _catalog_fields(si)
        ok = True
        unknown = "the result field {!r} is not a field of the case's physics"
        for index, result in enumerate(run.results.files):
            pointer = f"/results/{index}"
            if not result.path.is_file():
                self.add(
                    [
                        Issue(
                            "run.missing_result",
                            pointer,
                            f"the backend listed {result.path.name} but did not write it",
                            found=result.path.name,
                        )
                    ]
                )
                ok = False
                continue
            fields = []
            for info in result.fields:
                if info.name not in known:
                    self.add(
                        [
                            Issue(
                                "run.unknown_field",
                                pointer,
                                unknown.format(info.name),
                                found=info.name,
                                alternatives=tuple(sorted(known)),
                            )
                        ]
                    )
                    ok = False
                    continue
                physics, dimension = known[info.name]
                fields.append(
                    {
                        "name": info.name,
                        "physics": physics,
                        "location": info.location,
                        "dimension": dimension,
                        "unit": DIMENSIONS[dimension].si_unit,
                    }
                )
            self.keep_file(result.path, result.format, fields)
        return ok

    def keep_file(self, path: Path, format: str, fields: list[dict[str, str]]) -> None:
        """Place a result file in ``results/`` and record it with its digest."""
        target = self.directory / "results" / path.name
        target.parent.mkdir(exist_ok=True)
        _link_or_copy(path, target)
        relative = _inside(target, self.directory)
        self.results.append({"file": relative, "format": format, "fields": fields})
        content = target.read_bytes()
        self.result_digests.append(
            {
                "file": relative,
                "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        )

    # --- the record ------------------------------------------------------------------

    def finish(self) -> RunResult:
        done = {name: block.finish().record for name, block in self.blocks.items()}
        record = self.write_record()
        try:
            write_report(self.directory, record)
        except Exception as err:  # the record stands without its report
            remove_report(self.directory)
            message = f"the run report could not be written: {type(err).__name__}: {err}"
            self.add([Issue("run.report_failed", "", message)])
            record = self.write_record()
        return RunResult(self.directory, record, list(self.issues), done)

    def write_record(self) -> dict[str, Any]:
        record = self.record()
        errors = sorted(Draft202012Validator(run_record_schema()).iter_errors(record), key=str)
        if errors:
            raise AssertionError(f"run.json does not match its schema: {errors[0].message}")
        path = self.directory / "run.json"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(record, indent=2, allow_nan=False) + "\n", "utf-8")
        os.replace(temporary, path)
        return record

    def record(self) -> dict[str, Any]:
        analysis = self.si.analysis if self.si is not None else None
        if self.system is not None:
            analysis = "transient"
        steps: list[dict[str, Any]] = []
        seconds: list[float] = []
        for role, runner in self.runners:
            for step in runner.records:
                steps.append(
                    {
                        "environment": runner.environment.name,
                        "step": f"{role}.{step.step}",
                        "exit_code": step.exit_code,
                        "log": _inside(step.log, self.directory),
                    }
                )
                seconds.append(step.seconds)
        finished = dt.datetime.now(dt.UTC)
        record = {
            "record": RECORD_VERSION,
            "omsys": __version__,
            "status": self.status,
            "case": self.case_record(),
            "analysis": analysis,
            "continues": self.continues,
            "checkpoint": self.checkpoint(),
            "formulation": self.formulation(),
            "character": self.character(analysis),
            "mesh": self.mesh,
            "backend": self.backend,
            "selection": self.selection,
            "choices": self.choices,
            "attempts": self.attempts,
            "environments": [e.model_dump(mode="json") for e in self.environments.values()],
            "results": self.results,
            "diagnostics": self.diagnostics,
            "checks": list(self.checks),
            "problem": self.problem,
            "post_solve": self.post_solve,
            "assumptions": self.assumptions,
            "pictures": self.pictures,
            "coupling": self.coupling,
            "blocks": self.block_records(),
            "issues": [i.to_dict() for i in self.issues],
            "steps": steps,
            "volatile": {
                "started": self.started.isoformat(),
                "finished": finished.isoformat(),
                "seconds": time.monotonic() - self.clock,
                "timings": self.timings,
                "steps": seconds,
                "results": self.result_digests,
            },
        }
        blocks = {name: block.record() for name, block in self.blocks.items()}
        record["credibility"] = summary(record, blocks)
        return record

    def checkpoint(self) -> dict[str, Any] | None:
        """Return the latest checkpoint the engine kept, however the run ended (ADR 0134)."""
        listed = None if self.native is None else self.native / CHECKPOINT_FILE
        if self.native is None or listed is None or not listed.is_file():
            return None
        kept = Checkpoint.from_json(listed.read_bytes())
        file = self.native / kept.file
        return {
            "time": kept.time,
            "file": _inside(file, self.directory),
            "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
        }

    def mesh_summary(self) -> dict[str, Any] | None:
        """Return the size of the mesh and of its regions, once there is one."""
        size = self.mesh_size()
        if self.mesh is None or size is None:
            return None
        regions = [
            {"name": name, **{k: v for k, v in region.items() if k != "tag"}}
            for name, region in self.mesh["regions"].items()
        ]
        return {**size, "regions": regions}

    def mesh_size(self) -> dict[str, Any] | None:
        """Return the size of the mesh, once there is one."""
        if self.mesh is None:
            return None
        return {key: self.mesh[key] for key in ("dimension", "nodes", "cells")}

    def block_records(self) -> dict[str, Any] | None:
        """Return where each block's run is and how it ended; None for a run of one block."""
        if not self.blocks:
            return None
        return {
            name: {
                "directory": f"blocks/{name}",
                "status": block.status,
                "backend": None if block.backend is None else block.backend["name"],
                "mesh": block.mesh_size(),
            }
            for name, block in self.blocks.items()
        }

    def case_record(self) -> dict[str, Any]:
        data = self.data if isinstance(self.data, dict) else {}
        schema = data.get("schema")
        conversions = self.validation.conversions if self.validation is not None else []
        return {
            "file": self.case_copy.as_posix(),
            "sha256": hashlib.sha256(self.case_bytes).hexdigest(),
            "schema": schema if isinstance(schema, str) else None,
            "hash": None if (case := self.system or self.si) is None else case.case_hash,
            "inputs": self.input_files,
            "values": [
                {
                    "pointer": c.pointer,
                    "dimension": c.dimension,
                    "as_written": c.original,
                    "si": c.si_value,
                    "si_unit": c.si_unit,
                    "scale": c.conversion.scale,
                    "offset": c.conversion.offset,
                }
                for c in conversions
            ],
        }

    def inputs(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Return the files the case refers to, with their digests."""
        found = []
        for section in ("geometry", "mesh"):
            block = data.get(section)
            if isinstance(block, dict) and isinstance(block.get("file"), str):
                written = block["file"]
                path = self.case_directory / written
                digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
                found.append({"pointer": f"/{section}/file", "file": written, "sha256": digest})
        return found

    def formulation(self) -> dict[str, Any]:
        if self.system is not None:
            return systems.formulation(self.system)
        if self.si is None:
            return {}
        entries = catalog_entries()
        result = {}
        for name, block in self.si.case.physics.items():
            physics = block.root.type
            entry = entries[physics]["x-omsys-catalog"]
            result[name] = {
                "physics": physics,
                "summary": entry["summary"],
                "equation": entry["equation"],
                "assumptions": list(entry["assumptions"]),
            }
        return result

    def character(self, analysis: str | None) -> dict[str, Any]:
        if analysis is None or self.si is None:
            return {}
        result = {}
        for name, block in self.si.case.physics.items():
            physics = block.root.type
            character = self.si.character(plain(name))
            assert character is not None, "validation refuses an analysis a physics lacks"
            result[name] = {"physics": physics, **character}
        return result


def _other_block(what: str) -> Issue:
    return Issue(
        "run.other_block_stopped",
        "",
        f"{what}, because another block of the run was refused or gave up",
        fix="read the issues of the whole run",
    )


def _no_coupled_retry() -> Issue:
    return Issue(
        "run.no_coupled_retry",
        "/coupling",
        "a coupled run does not try alternatives after a failed solve",
        fix="run it without --retry-alternatives, and change `solver` or `coupling` in the case",
    )


def _free_port() -> int:
    """Return a TCP port of this machine no one uses now."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _unexpected(what: str, err: Exception) -> Issue:
    return Issue(
        "run.unexpected_error",
        "",
        f"the {what} stopped on an unexpected error: {type(err).__name__}: {err}",
        fix="report this as a fault in omsys or the backend",
    )


def wrong_blocks(backend: PerBlock, si: SICase) -> Issue:
    """Return the refusal of backends named for other blocks than the case's own."""
    blocks = [plain(name) for name in si.case.physics]
    coupled = len(blocks) > 1 and not si.monolithic
    return Issue(
        "run.backend_for_each_block",
        "/physics",
        "the backends must name each physics block of the case once"
        if coupled
        else "backends are named block by block only when each has a solver of its own",
        expected=", ".join(f"{b}=BACKEND" for b in blocks) if coupled else "one backend",
        found=", ".join(sorted(backend.backends)),
        alternatives=tuple(blocks) if coupled else (),
    )


def no_blocks(backend: PerBlock) -> Issue:
    """Return the refusal of backends named block by block for a dynamic system."""
    return Issue(
        "run.backend_for_each_block",
        "/system",
        "a dynamic system has no physics blocks to name backends for",
        expected="one backend",
        found=", ".join(sorted(backend.backends)),
    )


def _catalog_fields(si: SICase) -> dict[str, tuple[str, str]]:
    """Return each result field the case's physics define: name to (physics, dimension)."""
    entries = catalog_entries()
    fields: dict[str, tuple[str, str]] = {}
    for block in si.case.physics.values():
        physics = block.root.type
        for entry in entries[physics]["x-omsys-catalog"]["fields"]:
            dimension = entry["dimension"]
            if isinstance(block.root, WeakForm):
                dimension = plain(block.root.quantity)
            fields[entry["name"]] = (physics, dimension)
    return fields


def _inside(path: Path, directory: Path) -> str:
    return path.resolve().relative_to(directory.resolve()).as_posix()


def _relative(issue: Issue, directory: Path, case_directory: Path) -> Issue:
    """Write paths in an issue without the machine's own folders, so records compare equal.

    Paths in the run directory become relative to it; paths beside the case file,
    relative to the case's folder; anything else under the home folder starts ``~``.
    """
    replacements = [
        (f"{directory.resolve()}{os.sep}", ""),
        (f"{directory}{os.sep}", ""),
        (f"{case_directory}{os.sep}", ""),
    ]
    # The home folder only as a whole path segment: /home/ann, not /home/anna.
    home = re.compile(re.escape(str(Path.home())) + rf"(?=$|{re.escape(os.sep)})")

    def strip(text: str | None) -> str | None:
        if text is None:
            return None
        for prefix, replacement in replacements:
            text = text.replace(prefix, replacement)
        return home.sub("~", text)

    return dataclasses.replace(
        issue,
        message=strip(issue.message) or "",
        expected=strip(issue.expected),
        found=strip(issue.found),
        fix=strip(issue.fix),
    )


def _out_of_time(limits: Limits | None) -> Issue:
    wall_time = "" if limits is None else f" of {limits.wall_time:g} s"
    return Issue(
        "backend.timed_out",
        "",
        f"the run's wall time{wall_time} ended before the engine could start",
        fix="raise `wall_time` under [limits], or make the case smaller",
    )


def _retried(attempts: list[dict[str, Any]]) -> Issue:
    ran = [a for a in attempts if a["native"] is not None][-1]
    others = [a for a in attempts if a is not ran]
    codes = sorted({i["code"] for a in others for i in a["issues"] if i["severity"] == "error"})
    return Issue(
        "run.retried",
        "",
        f"{len(attempts)} attempts; {len(others)} did not solve ({', '.join(codes)}); the "
        f"run's results and issues are attempt {ran['attempt']}'s, on {ran['backend']}"
        + (f", {ran['choices']['reason']}" if ran["choices"] else ""),
        fix="read `attempts` in run.json; to make the setting that worked the case's own, "
        "set it in the case",
    )


def _no_dry_run(name: str) -> Issue:
    return Issue(
        "run.dry_run_unsupported",
        "",
        f"the backend {name!r} cannot count its unknowns without solving",
        found=name,
        fix="choose a backend whose manifest has `dry_run`; `omsys backends` lists them",
    )


def _link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


register(
    ErrorCode(
        "run.directory_not_empty",
        "error",
        "The run directory already holds files.",
        "Choose a new or empty directory; a run never overwrites another.",
    ),
    ErrorCode(
        "run.environment_unavailable",
        "error",
        "An environment a run needs could not be started.",
        "Install it, for example with `pixi install -e <name>`.",
    ),
    ErrorCode(
        "run.unexpected_error",
        "error",
        "The run stopped on an error omsys did not expect.",
        "Report it as a fault in omsys or the backend, with the run directory.",
    ),
    ErrorCode(
        "run.interrupted",
        "error",
        "The run was interrupted before it finished.",
        "Run the case again in a new directory.",
    ),
    ErrorCode(
        "run.dry_run_unsupported",
        "error",
        "The backend cannot count the unknowns of a case without solving it.",
        "Choose a backend whose manifest has `dry_run`; `omsys backends` lists them.",
    ),
    ErrorCode(
        "run.not_counted",
        "error",
        "A backend that offers dry runs finished one without counting any unknowns.",
        "Report it as a fault in the backend.",
    ),
    ErrorCode(
        "run.backend_for_each_block",
        "error",
        "The backends were named block by block, and not one for each physics block.",
        "Write `--backend BLOCK=NAME,BLOCK=NAME` with each block once, or one name for all.",
    ),
    ErrorCode(
        "run.no_coupled_retry",
        "error",
        "A coupled run was asked to try alternatives after a failed solve.",
        "Leave out `--retry-alternatives`.",
    ),
    ErrorCode(
        "run.coupling_not_converged",
        "error",
        "The two solvers of a `strong` coupling did not agree within `max_iterations`.",
        "Shorten the time step, raise `max_iterations`, or change the `acceleration` or "
        "which block gives the temperature.",
    ),
    ErrorCode(
        "run.other_block_stopped",
        "error",
        "The solver of a physics block was stopped or not started, because of another block "
        "of the run.",
        "Read the issues of the whole run, which say what happened to the other.",
    ),
    ErrorCode(
        "run.missing_result",
        "error",
        "The backend listed a result file it did not write.",
        "Read the engine log; this is a fault in the backend.",
    ),
    ErrorCode(
        "run.unknown_field",
        "error",
        "The backend wrote a result field that is not a field of the case's physics.",
        "Fields must use the catalog's names; this is a fault in the backend.",
    ),
)

__all__ = [
    "RECORD_VERSION",
    "Backends",
    "Candidates",
    "Component",
    "DryRunResult",
    "PerBlock",
    "RunDirectoryNotEmpty",
    "RunResult",
    "claim",
    "dry_run_case",
    "no_blocks",
    "run_case",
    "run_record_schema",
    "write_run_report",
    "wrong_blocks",
]
