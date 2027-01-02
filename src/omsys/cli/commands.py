"""The commands, as functions returning data: the CLI and the MCP server both call these (ADR 0060).

Each command returns an :class:`Outcome`, the ``result`` and ``issues`` of an
``omsys-output/v1`` document. They hold no printing and no argument parsing, so
the CLI and the MCP server cannot drift apart (ADR 0027).
"""

from __future__ import annotations

import contextlib
import json
import math
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from omsys.model.case_text import parse_case_text
from omsys.model.catalog import CATALOG_KEY, catalog_entries, render_entry_markdown
from omsys.model.errors import ErrorCode, Issue, Severity, register, registered_codes
from omsys.model.schema import load_schema
from omsys.model.units import UnitError, quantity_to_si
from omsys.model.validation import ValidationResult, validate_case, validate_case_text
from omsys.pipeline.interfaces import Manifest, SICase, SISystem, manifest_schema
from omsys.pipeline.internal import coupling, sequence
from omsys.pipeline.internal.comparison import ComparisonResult, compare_benchmark
from omsys.pipeline.internal.credibility import brief
from omsys.pipeline.internal.limits import ConfigError, Limits, load_limits
from omsys.pipeline.internal.optimisation import (
    RUNS,
    TOLERANCE,
    OptimisationResult,
    optimise_case,
)
from omsys.pipeline.internal.pictures import draw
from omsys.pipeline.internal.pictures import write as write_picture
from omsys.pipeline.internal.plots import draw_query
from omsys.pipeline.internal.query import Point, QueryError, block_of
from omsys.pipeline.internal.query import query as answer
from omsys.pipeline.internal.report import REPORT_FILES, RecordUnreadable, read_record
from omsys.pipeline.internal.run import (
    Backends,
    Candidates,
    Component,
    PerBlock,
    RunDirectoryNotEmpty,
    dry_run_case,
    no_blocks,
    run_case,
    run_record_schema,
    write_run_report,
    wrong_blocks,
)
from omsys.pipeline.internal.runner import (
    RemoteBackend,
    RemoteMesher,
    StepFailed,
    SubprocessRunner,
)
from omsys.pipeline.internal.selection import AUTO, Answer, Selection, choose, over_limits
from omsys.pipeline.internal.steps import Alternatives, preflight
from omsys.pipeline.internal.study import LEVELS, RATIO, StudyResult, study_case
from omsys.pipeline.internal.sweep import SweepResult, sweep_case
from omsys.pipeline.internal.uncertainty import (
    DRAWS,
    SEED,
    UncertaintyResult,
    uncertainty_of,
)
from omsys.pipeline.internal.verification import (
    VerificationResult,
    benchmark_schema,
    verify_benchmark,
)

from . import components, jobs
from .examples import EXAMPLES
from .examples import read as read_example
from .schema_parts import NoSuchPart, schema_part


@dataclass
class Outcome:
    """What a command found: its result and the issues, each with a stable code."""

    result: Any = None
    issues: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when no issue is an error."""
        return not any(issue.severity == "error" for issue in self.issues)


@cache
def output_schema() -> dict[str, Any]:
    """Return the JSON Schema of every command's ``--json`` output, ``omsys-output/v1``."""
    text = files("omsys.cli").joinpath("schemas", "output-v1.schema.json").read_text("utf-8")
    schema: dict[str, Any] = json.loads(text)
    return schema


SCHEMAS: dict[str, Callable[[], dict[str, Any]]] = {
    "case": load_schema,
    "dynamic_system": lambda: load_schema(kind="dynamic_system"),
    "run": run_record_schema,
    "output": output_schema,
    "benchmark": benchmark_schema,
    "manifest": manifest_schema,
}
"""The published schemas, by the name ``omsys schema`` takes."""


# --- errors, schema, catalog -------------------------------------------------------------


def errors() -> Outcome:
    """List every error code omsys can report, with how to fix it."""
    codes = [
        {"code": c.code, "severity": c.severity, "summary": c.summary, "fix": c.fix}
        for c in registered_codes()
    ]
    return Outcome({"codes": codes})


def schema(name: str = "case", at: str | None = None) -> Outcome:
    """Return a published schema: case files, runs, output, benchmarks or manifests.

    ``at`` is a JSON pointer into the document the schema describes, such as ``/geometry``
    or ``/physics/NAME/boundary_conditions``: only that part is returned (ADR 0100).
    """
    if name not in SCHEMAS:
        return Outcome(None, [_unknown("cli.unknown_schema", "schema", name, list(SCHEMAS))])
    document = SCHEMAS[name]()
    if at is not None:
        try:
            document, whole = schema_part(document, at), document
        except NoSuchPart as err:
            return Outcome(
                None,
                [
                    Issue(
                        "cli.unknown_schema_part",
                        "",
                        f"the {name} schema has nothing at {at!r}"
                        + (f"; it can be followed to {err.reached!r}" if err.reached else ""),
                        found=at,
                        alternatives=tuple(f"{err.reached}/{n}" for n in err.accepted),
                    )
                ],
            )
        return Outcome({"name": name, "id": whole["$id"], "at": at, "schema": document})
    return Outcome({"name": name, "id": document["$id"], "at": None, "schema": document})


def examples(name: str | None = None, *, output: Path | None = None) -> Outcome:
    """List the cases that ship with omsys, or give one; with ``output``, write its files there."""
    if name is None:
        listed = [{"name": n, "summary": e.summary} for n, e in EXAMPLES.items()]
        return Outcome({"examples": listed})
    if name not in EXAMPLES:
        return Outcome(None, [_unknown("cli.unknown_example", "example", name, list(EXAMPLES))])
    example = EXAMPLES[name]
    geometry = example.geometry
    texts = {f: read_example(f) for f in (f"{name}.yaml", geometry) if f is not None}
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        taken = [f for f in texts if (output / f).exists()]
        if taken:
            return Outcome(
                None,
                [
                    Issue(
                        "cli.file_exists",
                        "",
                        f"{output / taken[0]} is there already, and is not overwritten",
                        found=str(output / taken[0]),
                        fix="name another folder",
                    )
                ],
            )
        for file, text in texts.items():
            (output / file).write_text(text, encoding="utf-8")
    readable = geometry is not None and geometry.endswith(".geo")
    return Outcome(
        {
            "name": name,
            "summary": example.summary,
            "case": texts[f"{name}.yaml"],
            "geometry_file": geometry,
            "geometry": texts[geometry] if geometry is not None and readable else None,
            "directory": None if output is None else str(output.absolute()),
        }
    )


def catalog(name: str | None = None) -> Outcome:
    """List the physics catalog, or give one entry with its documentation."""
    entries = catalog_entries()
    if name is None:
        listed = [{"name": n, "summary": d[CATALOG_KEY]["summary"]} for n, d in entries.items()]
        return Outcome({"entries": listed})
    if name not in entries:
        return Outcome(None, [_unknown("cli.unknown_physics", "physics", name, list(entries))])
    definition = entries[name]
    return Outcome(
        {
            "name": name,
            "entry": definition[CATALOG_KEY],
            "examples": definition.get("examples", []),
            "documentation": render_entry_markdown(definition),
        }
    )


# --- backends ----------------------------------------------------------------------------


def backends() -> Outcome:
    """List the installed backends and the mesher, with each backend's capabilities."""
    listed = []
    issues: list[Issue] = []
    for name, component in components.backends().items():
        entry: dict[str, Any] = {
            "name": name,
            "environment": component.environment.name,
            "available": False,
            "manifest": None,
        }
        manifest = _manifest(component)
        if isinstance(manifest, Manifest):
            entry["manifest"] = manifest.model_dump(mode="json")
            entry["available"] = True
        else:
            issues.append(_unavailable(name, manifest, "warning"))
        listed.append(entry)
    mesher = components.mesher()
    found: dict[str, Any] = {
        "name": "gmsh",
        "environment": mesher.environment.name,
        "available": False,
        "manifest": None,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="omsys-") as workdir:
            runner = SubprocessRunner(mesher.environment, Path(workdir))
            found["manifest"] = (
                RemoteMesher(mesher.factory, runner, timeout=QUERY_TIMEOUT)
                .capabilities()
                .model_dump(mode="json")
            )
        found["name"] = found["manifest"]["name"]
        found["available"] = True
    except (StepFailed, OSError) as err:
        issues.append(_unavailable("gmsh", err, "warning"))
    return Outcome({"backends": listed, "meshers": [found]}, issues)


QUERY_TIMEOUT = 120.0
"""Seconds a backend or the mesher may take to describe itself or check a case."""


def _remote(component: Component, workdir: Path, timeout: float | None = None) -> RemoteBackend:
    runner = SubprocessRunner(component.environment, workdir)
    return RemoteBackend(
        component.factory, runner, timeout=QUERY_TIMEOUT if timeout is None else timeout
    )


def _manifest(component: Component, timeout: float | None = None) -> Manifest | Exception:
    """Return a backend's manifest, or why it could not give one.

    Its environment may not start (``OSError``), the step may fail (``StepFailed``) or
    the manifest may not be one this omsys reads (``ValueError``, from validation).
    """
    try:
        with tempfile.TemporaryDirectory(prefix="omsys-") as workdir:
            return _remote(component, Path(workdir), timeout).capabilities()
    except (StepFailed, OSError, ValueError) as err:
        return err


def _alternatives(chosen: str) -> Alternatives:
    """Return the installed backends other than ``chosen``, for naming after a refusal."""

    def manifests(deadline: float | None) -> dict[str, Manifest]:
        found = {}
        for name, component in components.backends().items():
            timeout = QUERY_TIMEOUT
            if deadline is not None:
                timeout = min(timeout, deadline - time.monotonic())
            if name == chosen or timeout <= 0:
                continue
            manifest = _manifest(component, timeout)
            if isinstance(manifest, Manifest):  # one that cannot describe itself cannot run it
                found[name] = manifest
        return found

    return Alternatives(chosen, manifests)


def _unavailable(name: str, err: Exception, severity: Severity) -> Issue:
    reason = err.issue.message if isinstance(err, StepFailed) else str(err).splitlines()[0]
    return Issue(
        "cli.backend_unavailable",
        "",
        f"{name} could not be started: {reason}",
        severity=severity,
        found=name,
        fix=f"install its environment, for example `pixi install -e {name}`",
    )


def _backend(name: str | None) -> tuple[str, Backends] | Issue:
    """Return the backend named, or the only one installed when none is named.

    ``auto`` returns every installed backend, for omsys to choose among (ADR 0079).
    ``BLOCK=NAME,BLOCK=NAME`` names one for each physics block of a coupled case, each
    a backend or ``auto`` (ADR 0091).
    """
    if name is not None and "=" in name:
        return _backend_of_each(name)
    return _one_backend(name)


def _backend_of_each(text: str) -> tuple[str, PerBlock] | Issue:
    chosen: dict[str, Candidates] = {}
    alternatives = {}
    for item in text.split(","):
        block, _, name = (part.strip() for part in item.partition("="))
        if not block or not name or block in chosen:
            return Issue(
                "cli.invalid_backend",
                "",
                f"{text!r} does not give each physics block one backend",
                expected="BLOCK=BACKEND,BLOCK=BACKEND",
                found=item.strip(),
                fix="write each block of the case once, with its backend or `auto`",
            )
        found = _one_backend(name)
        if isinstance(found, Issue):
            return found
        chosen[block] = found[1]
        if name != AUTO:
            alternatives[block] = _alternatives(name)
    return text, PerBlock(chosen, alternatives)


def _others(name: str, backend: Backends) -> Alternatives | None:
    """Return the other backends to name when the one chosen for the whole case refuses."""
    return _alternatives(name) if isinstance(backend, Component) else None


def _one_backend(name: str | None) -> tuple[str, Candidates] | Issue:
    installed = components.backends()
    if name == AUTO:
        if not installed:
            return _unknown("cli.unknown_backend", "backend", name, [])
        return name, dict(installed)
    if name is None:
        if len(installed) == 1:
            return next(iter(installed.items()))
        return Issue(
            "cli.backend_required",
            "",
            "more than one backend is installed; name the one to use",
            alternatives=tuple(installed),
            fix="pass --backend with one of the backends listed, or `--backend auto` "
            "to have omsys choose by its rules",
        )
    if name not in installed:
        return _unknown("cli.unknown_backend", "backend", name, list(installed))
    return name, installed[name]


# --- check -------------------------------------------------------------------------------


def check(
    case_file: Path,
    *,
    backend: str | None = None,
    strict: bool = False,
    wall_time: str | float | None = None,
) -> Outcome:
    """Validate a case file; with ``backend``, also check it against that backend and the limits.

    ``wall_time`` is the wall time a run would ask for, checked against the limits.
    Nothing is meshed or solved.
    """
    text = _read_case(case_file)
    if isinstance(text, Issue):
        return Outcome(None, [text])
    validation = validate_case_text(text, strict=strict, directory=case_file.resolve().parent)
    result: dict[str, Any] = {
        "case": str(case_file),
        "valid": validation.ok,
        "schema": _schema_of(validation),
        "analysis": None,
        "case_hash": None,
        "physics": {},
        "values": _values(validation),
        "backend": None,
        "selection": None,
        "blocks": None,
    }
    outcome = Outcome(result, list(validation.issues))
    if not validation.ok:
        return outcome
    if validation.kind == "dynamic_system":
        return _check_system(SISystem.from_validation(validation), outcome, backend, wall_time)
    si = SICase.from_validation(validation, source_directory=case_file.resolve().parent)
    result["analysis"] = si.analysis
    result["case_hash"] = si.case_hash
    result["physics"] = {n: b.root.type for n, b in si.case.physics.items()}
    requested = _wall_time(wall_time, outcome)  # checked against the limits with a backend
    if backend is None:
        return outcome
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        outcome.issues.append(chosen)
        return outcome
    name, component = chosen
    limits = _limits(outcome)
    if limits is None or not outcome.ok:
        return outcome
    if len(si.case.physics) == 1 or si.monolithic:
        if isinstance(component, PerBlock):
            outcome.issues.append(wrong_blocks(component, si))
            return outcome
        answer = _check_backend(name, component, si, limits, requested)
        outcome.issues += answer.issues
        result["backend"], result["selection"] = answer.result
        return outcome
    parts = coupling.parts(si) if si.case.coupling else sequence.parts(si)
    if not isinstance(component, PerBlock):
        component = PerBlock(dict.fromkeys(parts, component))
    elif set(component.backends) != set(parts):
        outcome.issues.append(wrong_blocks(component, si))
        return outcome
    result["blocks"] = {}
    for block, part in parts.items():
        candidates = component.backends[block]
        given = AUTO if not isinstance(candidates, Component) else _name_of(candidates)
        answer = _check_backend(given, candidates, part, limits, requested)
        # An answer to both blocks, such as on the limits, is reported once.
        outcome.issues += [i for i in answer.issues if i not in outcome.issues]
        backend_of, selection = answer.result
        result["blocks"][block] = {"backend": backend_of, "selection": selection}
    return outcome


def _check_system(
    system: SISystem, outcome: Outcome, backend: str | None, wall_time: str | float | None
) -> Outcome:
    """Finish the check of a valid dynamic system (ADR 0130)."""
    outcome.result |= {"analysis": "transient", "case_hash": system.case_hash}
    requested = _wall_time(wall_time, outcome)
    if backend is None:
        return outcome
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        outcome.issues.append(chosen)
        return outcome
    name, component = chosen
    limits = _limits(outcome)
    if limits is None or not outcome.ok:
        return outcome
    if isinstance(component, PerBlock):
        outcome.issues.append(no_blocks(component))
        return outcome
    answer = _check_backend(name, component, system, limits, requested)
    outcome.issues += answer.issues
    outcome.result["backend"], outcome.result["selection"] = answer.result
    return outcome


def _name_of(component: Component) -> str:
    """Return the name ``--backend`` takes for an installed backend."""
    return next(name for name, c in components.backends().items() if c == component)


def _check_backend(
    name: str,
    component: Candidates,
    si: SICase | SISystem,
    limits: Limits,
    requested: float | None,
) -> Outcome:
    """Check a case of one physics against a backend, or choose one under ``auto``.

    The outcome's result is the pair of ``backend`` and ``selection``.
    """
    if not isinstance(component, Component):
        refused = over_limits(si, limits, requested)
        if refused:  # as for a named backend: no choice is made (ADR 0079)
            return Outcome((None, None), refused)
        selection, answers = _choose(component, si, limits, requested)
        summary = _selection(selection.record)
        if selection.chosen is None:
            assert selection.issue is not None
            return Outcome((None, summary), [selection.issue])
        answer = next(a for a in answers if a.name == selection.chosen)
        assert answer.preflight is not None
        accepted = {"name": selection.chosen, "accepted": True}
        return Outcome((accepted, summary), list(answer.preflight.issues))
    try:
        with tempfile.TemporaryDirectory(prefix="omsys-") as workdir:
            checked = preflight(
                _remote(component, Path(workdir)),
                si,
                limits=limits,
                requested_wall_time=requested,
                alternatives=_alternatives(name),
            )
    except (StepFailed, OSError, ValueError) as err:
        return Outcome((None, None), [_unavailable(name, err, "error")])
    return Outcome(({"name": name, "accepted": checked.ok}, None), list(checked.issues))


def _choose(
    candidates: Mapping[str, Component],
    si: SICase | SISystem,
    limits: Limits,
    requested: float | None,
) -> tuple[Selection, list[Answer]]:
    """Ask every candidate about the case and choose by the rules of ADR 0079."""
    answers = []
    with tempfile.TemporaryDirectory(prefix="omsys-") as workdir:
        for name, component in sorted(candidates.items()):
            try:
                checked = preflight(
                    _remote(component, Path(workdir) / name),
                    si,
                    limits=limits,
                    requested_wall_time=requested,
                )
            except (StepFailed, OSError, ValueError) as err:
                answers.append(Answer(name, unavailable=_unavailable(name, err, "error").message))
                continue
            answers.append(Answer(name, preflight=checked))
    return choose(answers, si), answers


def _read_case(case_file: Path, what: str = "case file") -> str | Issue:
    missing = _unreadable(case_file, what)
    if missing is not None:
        return missing
    try:
        return case_file.read_text("utf-8")
    except UnicodeDecodeError:
        return Issue("file.invalid_yaml", "", f"the {what} is not UTF-8 text")
    except OSError as err:
        return Issue("cli.file_not_found", "", f"the {what} {case_file} cannot be read: {err}")


def _unreadable(path: Path, what: str = "case file") -> Issue | None:
    """Return why ``path`` cannot be opened, without reading it; None when it can."""
    try:
        with path.open("rb"):
            return None
    except FileNotFoundError:
        why = "does not exist"
    except IsADirectoryError:
        why = "is a directory"
    except OSError as err:
        why = f"cannot be read: {err.strerror}"
    return Issue(
        "cli.file_not_found",
        "",
        f"the {what} {path} {why}",
        found=str(path),
        fix=f"give the path of a {what}",
    )


def _schema_of(validation: ValidationResult) -> str | None:
    data = validation.data
    value = data.get("schema") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def _values(validation: ValidationResult) -> list[dict[str, Any]]:
    return [
        {
            "pointer": c.pointer,
            "dimension": c.dimension,
            "as_written": c.original,
            "si": c.si_value,
            "si_unit": c.si_unit,
        }
        for c in validation.conversions
    ]


def _wall_time(value: str | float | None, outcome: Outcome) -> float | None:
    """Read a requested wall time, such as ``"2 h"``; a plain number is seconds."""
    if value is None:
        return None
    try:
        seconds = float(value)  # a plain number is seconds, as in the limits
    except ValueError:
        seconds = math.nan
    try:
        if math.isnan(seconds):
            seconds = quantity_to_si(value, "time")
    except UnitError:
        seconds = math.nan
    if not (math.isfinite(seconds) and seconds > 0):
        outcome.issues.append(
            Issue(
                "cli.invalid_wall_time",
                "",
                f"{value!r} is not a positive time",
                expected='a time with a unit, e.g. "2 h"',
                found=str(value),
            )
        )
        return None
    return seconds


def unexpected(command: str, err: BaseException) -> Issue:
    """Return the issue for an error a command did not expect, as the CLI and MCP report it."""
    return Issue(
        "cli.unexpected_error",
        "",
        f"omsys {command} stopped on an unexpected error: {type(err).__name__}: {err}",
    )


def _limits(outcome: Outcome) -> Limits | None:
    try:
        return load_limits()
    except ConfigError as err:
        outcome.issues += err.issues
        return None


# --- run and report ----------------------------------------------------------------------


def default_run_directory(case_file: Path, base: Path = Path("runs")) -> Path:
    """Create and return ``runs/<case name>-<n>`` with the smallest ``n`` not taken.

    The directory is created here, atomically, so two runs started at once never get
    the same one.
    """
    base.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        directory = base / f"{case_file.stem}-{n}"
        try:
            directory.mkdir()
        except FileExistsError:
            n += 1
            continue
        return directory


def run(
    case_file: Path,
    *,
    output: Path | None = None,
    backend: str | None = None,
    wall_time: str | float | None = None,
    retry_alternatives: bool = False,
    continues: Path | str | None = None,
) -> Outcome:
    """Run a case into a new run directory: validate, mesh, solve, record and report.

    ``wall_time`` asks for less than the limit's wall time, such as ``"10 min"``.
    ``retry_alternatives`` tries other solver settings, and under ``auto`` other
    backends, after a failed solve (ADR 0080). ``continues`` names an earlier run of the case
    to go on from, at its latest checkpoint (ADR 0134).
    """
    missing = _unreadable(case_file)
    if missing is not None:
        return Outcome(None, [missing])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    name, component = chosen
    outcome = Outcome()
    requested = _wall_time(wall_time, outcome)
    limits = _limits(outcome)
    if limits is None or not outcome.ok:
        return outcome
    directory = default_run_directory(case_file) if output is None else output
    try:
        done = run_case(
            case_file,
            directory,
            mesher=components.mesher(),
            backend=component,
            limits=limits,
            requested_wall_time=requested,
            alternatives=_others(name, component),
            retry_alternatives=retry_alternatives,
            continues=None if continues is None else Path(continues),
        )
    except RunDirectoryNotEmpty as err:
        return Outcome(None, [err.issue])
    blocks = None
    if done.record["blocks"] is not None:
        blocks = {
            block: {
                "directory": run["directory"],
                "status": run["status"],
                "backend": run["backend"],
                "checks": _checks(done.blocks[block]["post_solve"]),
                "assumptions": _assumptions(done.blocks[block].get("assumptions")),
                "selection": _selection(done.blocks[block]["selection"]),
            }
            for block, run in done.record["blocks"].items()
        }
    reports = all((done.directory / name).is_file() for name in REPORT_FILES)
    outcome.result = {
        "status": done.record["status"],
        "directory": str(done.directory),
        "record": "run.json",
        "report": {"markdown": REPORT_FILES[0], "html": REPORT_FILES[1]} if reports else None,
        "checks": _checks(done.record.get("post_solve")),
        "assumptions": _assumptions(done.record.get("assumptions")),
        "credibility": brief(done.record.get("credibility")),
        "backend": None
        if blocks is not None
        else _ran(done.record)
        or (name if name != AUTO else (done.record["selection"] or {}).get("chosen")),
        "selection": _selection(done.record.get("selection")),
        "attempts": _attempts(done.record.get("attempts")),
        "checkpoint": (done.record.get("checkpoint") or {}).get("time"),
        "continued_from": _continued_from(done.record.get("continues")),
        "blocks": blocks,
    }
    outcome.issues = list(done.issues)
    return outcome


def _continued_from(runs: list[dict[str, Any]] | None) -> float | None:
    """Return the time in s a run started from when it continued another (ADR 0134)."""
    return None if runs is None else float(runs[-1]["until"])


def _ran(record: dict[str, Any]) -> str | None:
    """Return the backend of the last attempt that ran, after a retry (ADR 0080)."""
    ran = [a for a in record.get("attempts") or [] if a["native"] is not None]
    return ran[-1]["backend"] if ran else None


def _attempts(made: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """Return each attempt's backend, linear method and status (ADR 0080)."""
    if made is None:
        return None
    return [
        {
            "attempt": a["attempt"],
            "backend": a["backend"],
            "linear_method": (a["choices"] or {}).get("linear_method"),
            "status": a["status"],
        }
        for a in made
    ]


GEOMETRY_FILES = (".step", ".stp", ".geo")
MESH_FILES = (".msh",)

_ANY = "omsys_any"
"""A region no case needs, for the physics of a case made only to be inspected."""


def inspect(file: Path) -> Outcome:
    """List the domains and boundaries of a geometry, without meshing it (ADR 0103).

    ``file`` is a case, or a STEP, ``.geo`` or ``.msh`` file. Of a case, only the
    parts that say the geometry count: the rest may be missing or wrong.
    """
    missing = _unreadable(file)
    if missing is not None:
        return Outcome(None, [missing])
    suffix = file.suffix.lower()
    if suffix in GEOMETRY_FILES:
        given: dict[str, Any] = {"geometry": {"file": file.name}}
    elif suffix in MESH_FILES:
        given = {"mesh": {"file": file.name}}
    else:
        text = _read_case(file)
        if isinstance(text, Issue):
            return Outcome(None, [text])
        try:
            read = parse_case_text(text)
        except yaml.YAMLError:
            return Outcome(None, list(validate_case_text(text).issues))
        given = read if isinstance(read, dict) else {}
    validation = validate_case(_geometry_only(given))
    issues = [
        i
        for i in validation.issues
        if (
            i.pointer.startswith(("/geometry", "/regions", "/mesh", "/parameters"))
            and i.code != "parameter.unused"
        )
        or i.code == "model.geometry_required"
    ]
    if validation.si is None or any(i.severity == "error" for i in validation.issues):
        return Outcome(None, issues or list(validation.issues))
    del validation.si["regions"][_ANY]
    si = SICase.from_validation(validation, source_directory=file.resolve().parent)
    component = components.mesher()
    with tempfile.TemporaryDirectory(prefix="omsys-inspect-") as scratch:
        runner = SubprocessRunner(component.environment, Path(scratch), deadline=None)
        try:
            found = RemoteMesher(component.factory, runner).inspect(si)
        except StepFailed as err:
            return Outcome(None, [*issues, err.issue])
    outcome = Outcome(None, [*issues, *found.issues])
    if found.geometry is not None:
        outcome.result = {
            "file": str(file.absolute()),
            "dimension": found.geometry.dimension,
            "entities": [e.model_dump(mode="json") for e in found.geometry.entities],
        }
    return outcome


def _geometry_only(given: dict[str, Any]) -> dict[str, Any]:
    """Return a case with the geometry of ``given`` and a physics that asks nothing of it."""
    mesh = given.get("mesh")
    from_file = isinstance(mesh, dict) and "file" in mesh
    regions = given.get("regions")
    return {
        "schema": given.get("schema", "omsys/v0.1"),
        "problem": {"kind": "field"},
        **{key: given[key] for key in ("parameters", "geometry") if key in given},
        "mesh": mesh if from_file else {"generator": "gmsh", "size": "1 m"},
        "regions": {
            **(regions if isinstance(regions, dict) else {}),
            _ANY: {"dim": "domain", "select": {"tags": [1]}},
        },
        "materials": {_ANY: {"conductivity": "1 W/(m*K)"}},
        "physics": {_ANY: {"type": "heat_transfer", "region": _ANY, "material": _ANY}},
    }


def dry_run(
    case_file: Path,
    *,
    backend: str | None = None,
    wall_time: str | float | None = None,
) -> Outcome:
    """Mesh a case and count the unknowns of each system, without solving (ADR 0078).

    The case takes a run's path, with its checks, refusals and limits, and leaves no run
    directory behind.
    """
    missing = _unreadable(case_file)
    if missing is not None:
        return Outcome(None, [missing])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    name, component = chosen
    outcome = Outcome()
    requested = _wall_time(wall_time, outcome)
    limits = _limits(outcome)
    if limits is None or not outcome.ok:
        return outcome
    done = dry_run_case(
        case_file,
        mesher=components.mesher(),
        backend=component,
        limits=limits,
        requested_wall_time=requested,
        alternatives=_others(name, component),
    )
    outcome.result = {
        "status": done.status,
        "backend": done.backend,
        "mesh": done.mesh,
        "dofs": done.dofs,
        "problem": done.problem,
        "selection": _selection(done.selection),
        "blocks": None
        if done.blocks is None
        else {n: {**b, "selection": _selection(b["selection"])} for n, b in done.blocks.items()},
    }
    outcome.issues = list(done.issues)
    return outcome


def _selection(made: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return how ``--backend auto`` chose, without each candidate's issues (ADR 0079)."""
    if made is None:
        return None
    candidates = [
        {key: c[key] for key in ("name", "status", "rule", "warnings")} for c in made["candidates"]
    ]
    return {
        "chosen": made["chosen"],
        "decided_by": made["decided_by"],
        "reason": made["reason"],
        "candidates": candidates,
    }


def _checks(made: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """Return the verdicts of the checks after the solve, without their figures (ADR 0077)."""
    if made is None:
        return None
    return [{"check": c["check"], "physics": c["physics"], "status": c["status"]} for c in made]


def _assumptions(made: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """Return whether each assumption of the model holds, without the figures (ADR 0105)."""
    if made is None:
        return None
    return [{key: a[key] for key in ("assumption", "physics", "status")} for a in made]


def report(directory: Path) -> Outcome:
    """Write the report of a run again from its ``run.json``."""
    try:
        written = write_run_report(directory)
    except RecordUnreadable as err:
        return Outcome(None, [err.issue])
    return Outcome(
        {
            "directory": str(directory.absolute()),
            "markdown": written[0].name,
            "html": written[1].name,
        }
    )


def query(
    directory: Path,
    kind: str,
    *,
    block: str | None = None,
    field: str | None = None,
    region: str | None = None,
    points: Sequence[Point] | None = None,
    start: Point | None = None,
    end: Point | None = None,
    samples: int | None = None,
    time: float | None = None,
    plot: bool = False,
) -> Outcome:
    """Answer a query on a run's results (ADR 0075, ADR 0099).

    ``kind`` is one of ``KINDS`` of the query module.
    ``block`` names a physics block of a coupled run (ADR 0091).
    A coordinate is a number in metres or a length with its unit. ``time`` is in seconds;
    without it, the last step. ``plot`` also draws a ``line`` or a ``history`` as an SVG
    file in the run directory (ADR 0131).
    """
    if plot and (kind not in ("line", "history") or (kind == "history" and time is not None)):
        message = "a plot is of a line, or of a history without a time"
        return Outcome(None, [Issue("query.invalid_request", "", message, found=kind)])
    try:
        record = read_record(directory, run_record_schema())
        inside = block_of(record, kind, block)
        if inside is not None:
            directory = directory / inside
            record = read_record(directory, run_record_schema())
        result = answer(
            directory.absolute(),
            record,
            kind,
            field=field,
            region=region,
            points=points,
            start=start,
            end=end,
            samples=samples,
            time=time,
        )
    except (RecordUnreadable, QueryError) as err:
        return Outcome(None, [err.issue])
    if plot:
        result["plot"] = draw_query(directory, result)
    return Outcome({"directory": str(directory.absolute()), **result})


def picture(
    directory: Path,
    field: str | None,
    *,
    block: str | None = None,
    component: str | None = None,
    time: float | None = None,
    view: str | None = None,
) -> Outcome:
    """Draw a result field of a run as a PNG file in its directory (ADR 0127).

    The file of a step other than the last carries its time in its name.
    """
    try:
        record = read_record(directory, run_record_schema())
        inside = block_of(record, "picture", block)
        if inside is not None:
            directory = directory / inside
            record = read_record(directory, run_record_schema())
        made, data = draw(directory.absolute(), record, field, component, time, view)
    except (RecordUnreadable, QueryError) as err:
        return Outcome(None, [err.issue])
    name = made.file
    if time is not None:
        name = f"{name.removesuffix('.png')}-at-{made.time!r}s.png"
    file = write_picture(directory, name, data)
    shown = {"file": file, **made.to_dict()}
    return Outcome({"directory": str(directory.absolute()), "picture": shown})


def verify(
    benchmark_file: Path,
    *,
    output: Path | None = None,
    backend: str | None = None,
    wall_time: str | float | None = None,
) -> Outcome:
    """Run a verification benchmark and judge it by its rules (ADR 0062).

    ``wall_time`` bounds each level's run, at most the limit.
    """
    missing = _unreadable(benchmark_file, "benchmark file")
    if missing is not None:
        return Outcome(None, [missing])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    _, component = chosen
    return _benchmark_runs(
        benchmark_file,
        output,
        wall_time,
        lambda directory, **settings: verify_benchmark(
            benchmark_file, directory, backend=component, **settings
        ),
    )


def study(
    case_file: Path,
    *,
    quantities: Sequence[str] | None = None,
    levels: int | None = None,
    ratio: float | None = None,
    output: Path | None = None,
    backend: str | None = None,
    wall_time: str | float | None = None,
) -> Outcome:
    """Solve a case on ever finer meshes and estimate the error of its own (ADR 0106).

    ``wall_time`` bounds each level's run, at most the limit.
    """
    missing = _unreadable(case_file)
    if missing is not None:
        return Outcome(None, [missing])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    _, component = chosen
    return _benchmark_runs(
        case_file,
        output,
        wall_time,
        lambda directory, **settings: study_case(
            case_file,
            directory,
            backend=component,
            quantities=quantities or [],
            levels=LEVELS if levels is None else levels,
            ratio=RATIO if ratio is None else ratio,
            **settings,
        ),
    )


def sweep(
    case_file: Path,
    *,
    vary: Sequence[str] | None = None,
    quantities: Sequence[str] | None = None,
    output: Path | None = None,
    backend: str | None = None,
    wall_time: str | float | None = None,
) -> Outcome:
    """Solve a case for every combination of some parameters' values (ADR 0126).

    ``wall_time`` bounds each point's run, at most the limit.
    """
    missing = _unreadable(case_file)
    if missing is not None:
        return Outcome(None, [missing])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    _, component = chosen
    return _benchmark_runs(
        case_file,
        output,
        wall_time,
        lambda directory, **settings: sweep_case(
            case_file,
            directory,
            backend=component,
            vary=vary or [],
            quantities=quantities or [],
            **settings,
        ),
    )


def uncertainty(
    case_file: Path,
    *,
    vary: Sequence[str] | None = None,
    quantities: Sequence[str] | None = None,
    samples: int | None = None,
    seed: int | None = None,
    output: Path | None = None,
    backend: str | None = None,
    wall_time: str | float | None = None,
) -> Outcome:
    """Solve a case for samples of its uncertain parameters and give the spread (ADR 0132).

    ``wall_time`` bounds each sample's run, at most the limit.
    """
    missing = _unreadable(case_file)
    if missing is not None:
        return Outcome(None, [missing])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    _, component = chosen
    return _benchmark_runs(
        case_file,
        output,
        wall_time,
        lambda directory, **settings: uncertainty_of(
            case_file,
            directory,
            backend=component,
            vary=vary or [],
            quantities=quantities or [],
            samples=DRAWS if samples is None else samples,
            seed=SEED if seed is None else seed,
            **settings,
        ),
    )


def optimise(
    case_file: Path,
    *,
    vary: Sequence[str] | None = None,
    minimise: str | None = None,
    maximise: str | None = None,
    subject_to: Sequence[str] | None = None,
    runs: int | None = None,
    tolerance: float | None = None,
    output: Path | None = None,
    backend: str | None = None,
    wall_time: str | float | None = None,
) -> Outcome:
    """Search the parameters' values that make an objective smallest or largest (ADR 0133).

    ``wall_time`` bounds each run, at most the limit.
    """
    missing = _unreadable(case_file)
    if missing is not None:
        return Outcome(None, [missing])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    _, component = chosen
    return _benchmark_runs(
        case_file,
        output,
        wall_time,
        lambda directory, **settings: optimise_case(
            case_file,
            directory,
            backend=component,
            vary=vary or [],
            minimise=minimise,
            maximise=maximise,
            subject_to=subject_to or [],
            runs=RUNS if runs is None else runs,
            tolerance=TOLERANCE if tolerance is None else tolerance,
            **settings,
        ),
    )


def _benchmark_runs(
    benchmark_file: Path,
    output: Path | None,
    wall_time: str | float | None,
    start: Callable[
        ...,
        VerificationResult
        | ComparisonResult
        | StudyResult
        | SweepResult
        | UncertaintyResult
        | OptimisationResult,
    ],
) -> Outcome:
    """Run ``start`` into ``output``, or a new default directory, within the limits.

    ``start`` takes the directory and the mesher, limits and wall time as keywords.
    """
    outcome = Outcome()
    requested = _wall_time(wall_time, outcome)
    limits = _limits(outcome)
    if limits is None or not outcome.ok:
        return outcome
    directory = default_run_directory(benchmark_file) if output is None else output
    try:
        done = start(
            directory,
            mesher=components.mesher(),
            limits=limits,
            requested_wall_time=requested,
        )
    except RunDirectoryNotEmpty as err:
        return Outcome(None, [err.issue])
    finally:
        if output is None:
            _drop_if_empty(directory)
    return Outcome(done.result, outcome.issues + done.issues)


def compare(
    benchmark_file: Path,
    *,
    output: Path | None = None,
    backends: list[str] | None = None,
    wall_time: str | float | None = None,
) -> Outcome:
    """Run a benchmark on several backends and report their results side by side (ADR 0073).

    ``backends`` names them, each once; when it is None or empty, every installed
    backend. The command fails when a backend fails the benchmark's rules or refuses
    the case, never because two backends differ.
    """
    missing = _unreadable(benchmark_file, "benchmark file")
    if missing is not None:
        return Outcome(None, [missing])
    installed = components.backends()
    names = backends if backends else list(installed)
    for name in names:
        if name not in installed:
            return Outcome(
                None, [_unknown("cli.unknown_backend", "backend", name, list(installed))]
            )
    twice = sorted({name for name in names if names.count(name) > 1})
    if twice:
        return Outcome(
            None,
            [
                Issue(
                    "compare.backends_required",
                    "",
                    f"a backend is named more than once: {', '.join(twice)}",
                    fix="name each backend once",
                )
            ],
        )
    chosen = {name: installed[name] for name in names}
    return _benchmark_runs(
        benchmark_file,
        output,
        wall_time,
        lambda directory, **settings: compare_benchmark(
            benchmark_file, directory, backends=chosen, **settings
        ),
    )


# --- jobs ----------------------------------------------------------------------------------

JOB_COMMANDS = ("run", "verify", "study", "sweep", "uncertainty", "optimise")
"""The commands that can be started as a job: those that solve, and may take long."""


def start(
    file: Path,
    *,
    command: str = "run",
    output: Path | None = None,
    backend: str | None = None,
    wall_time: str | float | None = None,
    retry_alternatives: bool = False,
    continues: Path | None = None,
    quantities: Sequence[str] | None = None,
    levels: int | None = None,
    ratio: float | None = None,
    vary: Sequence[str] | None = None,
    samples: int | None = None,
    seed: int | None = None,
    minimise: str | None = None,
    maximise: str | None = None,
    subject_to: Sequence[str] | None = None,
    runs: int | None = None,
    tolerance: float | None = None,
) -> Outcome:
    """Start one of ``JOB_COMMANDS`` as a job and return at once (ADR 0087).

    What can be refused without reading the case is refused here, as the command would:
    a missing file, an unknown backend, a wall time or a slot over the limits.
    """
    if command not in JOB_COMMANDS:
        issue = _unknown("job.unknown_command", "job command", command, list(JOB_COMMANDS))
        return Outcome(None, [issue])
    if retry_alternatives and command != "run":
        return Outcome(
            None, [_invalid_job("`retry_alternatives` is for `run` only", "false", "true")]
        )
    asked = {
        "continues": None if continues is None else str(continues.absolute()),
        "quantities": quantities,
        "levels": levels,
        "ratio": ratio,
        "vary": vary,
        "samples": samples,
        "seed": seed,
        "minimise": minimise,
        "maximise": maximise,
        "subject_to": subject_to,
        "runs": runs,
        "tolerance": tolerance,
    }
    takers = {
        "run": ("continues",),
        "study": ("quantities", "levels", "ratio"),
        "sweep": ("quantities", "vary"),
        "uncertainty": ("quantities", "vary", "samples", "seed"),
        "optimise": ("vary", "minimise", "maximise", "subject_to", "runs", "tolerance"),
    }
    for name, value in asked.items():
        if value is not None and name not in takers.get(command, ()):
            which = " and ".join(f"`{c}`" for c, names in takers.items() if name in names)
            why = f"`{name}` is for {which} only"
            return Outcome(None, [_invalid_job(why, "none", str(value))])
    missing = _unreadable(file, "benchmark file" if command == "verify" else "case file")
    if missing is not None:
        return Outcome(None, [missing])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    outcome = Outcome()
    requested = _wall_time(wall_time, outcome)
    limits = _limits(outcome)
    if limits is None or not outcome.ok:
        return outcome
    if output is not None and output.exists() and any(output.iterdir()):
        return Outcome(
            None,
            [
                Issue(
                    "run.directory_not_empty",
                    "",
                    f"the directory {output} is not empty",
                    fix="choose a new directory; a run never overwrites another",
                )
            ],
        )
    options: dict[str, Any] = {"backend": backend, "wall_time": requested}
    if command == "run":
        options["retry_alternatives"] = retry_alternatives
    for name in takers.get(command, ()):
        given = asked[name]
        options[name] = list(given) if isinstance(given, (list, tuple)) else given
    directory = default_run_directory(file) if output is None else output
    try:
        outcome.result = jobs.start(command, file, directory, options)
    except jobs.JobError as err:
        if output is None:
            _drop_if_empty(directory)
        return Outcome(None, [err.issue])
    return outcome


def status(job: str | None = None, *, wait: str | float | None = None) -> Outcome:
    """Return a job's state, step and outcome, or list every job (ADR 0087).

    ``wait`` waits up to that long for the job to end, such as ``"5 min"``. The
    document is about the question: ``ok`` is true for a job whose run failed, and the
    run's own document is the job's ``outcome``.
    """
    outcome = Outcome()
    seconds = 0.0
    if wait is not None and wait != 0:
        given = _wall_time(wait, Outcome())
        if job is None or given is None or given > jobs.MAX_WAIT:
            return Outcome(
                None,
                [
                    _invalid_job(
                        "`wait` needs a job"
                        if job is None
                        else f"{wait!r} is not a time of at most {jobs.MAX_WAIT:g} s",
                        'a time with a unit, e.g. "5 min", with a job',
                        str(wait),
                    )
                ],
            )
        seconds = given
    try:
        outcome.result = (
            {"jobs": jobs.listed()} if job is None else {"job": jobs.status(job, seconds)}
        )
    except jobs.JobError as err:
        return Outcome(None, [err.issue])
    return outcome


def logs(job: str, *, file: str | None = None, lines: int = 50) -> Outcome:
    """Return the end of one of a job's logs, by default the one written to last."""
    if not 1 <= lines <= jobs.MAX_LINES:
        return Outcome(
            None,
            [
                _invalid_job(
                    f"`lines` must be between 1 and {jobs.MAX_LINES}",
                    f"1 to {jobs.MAX_LINES}",
                    str(lines),
                )
            ],
        )
    try:
        return Outcome(jobs.logs(job, file, lines))
    except jobs.JobError as err:
        return Outcome(None, [err.issue])


def cancel(job: str) -> Outcome:
    """Stop a job and the engines it started; its run directory stays."""
    try:
        described, issues = jobs.cancel(job)
    except jobs.JobError as err:
        return Outcome(None, [err.issue])
    return Outcome({"job": described}, issues)


def _invalid_job(message: str, expected: str, found: str) -> Issue:
    return Issue("job.invalid_request", "", message, expected=expected, found=found)


def _drop_if_empty(directory: Path) -> None:
    """Remove a default directory that a command claimed and then left unused."""
    with contextlib.suppress(OSError):  # it holds the command's files, or is gone
        directory.rmdir()


def _unknown(code: str, what: str, name: str, known: list[str]) -> Issue:
    return Issue(
        code,
        "",
        f"there is no {what} named {name!r}",
        found=name,
        alternatives=tuple(known),
        fix=f"use one of: {', '.join(known)}" if known else f"no {what} is installed",
    )


register(
    ErrorCode(
        "cli.file_not_found",
        "error",
        "The case or benchmark file does not exist or cannot be read.",
        "Give the path of a case or benchmark file.",
    ),
    ErrorCode(
        "cli.unknown_backend",
        "error",
        "No installed backend has this name.",
        "Use a name `omsys backends` lists.",
    ),
    ErrorCode(
        "cli.invalid_backend",
        "error",
        "The backends named for the physics blocks of the case are not written as they must be.",
        "Write BLOCK=BACKEND for each physics block, separated by commas.",
    ),
    ErrorCode(
        "cli.backend_required",
        "error",
        "More than one backend is installed and none was named.",
        "Pass --backend with a name `omsys backends` lists.",
    ),
    ErrorCode(
        "cli.backend_unavailable",
        "warning",
        "A backend or the mesher is installed but its environment could not be started; an "
        "error when the command needed it.",
        "Install its environment, for example `pixi install -e <name>`.",
    ),
    ErrorCode(
        "cli.unknown_physics",
        "error",
        "The physics catalog has no entry with this name.",
        "Use a name `omsys catalog` lists.",
    ),
    ErrorCode(
        "cli.unknown_schema",
        "error",
        "There is no published schema with this name.",
        "Use one of the names in `alternatives`.",
    ),
    ErrorCode(
        "cli.unknown_schema_part",
        "error",
        "The schema describes nothing at this JSON pointer.",
        "Use one of the pointers in `alternatives`, or leave `at` out for the whole schema.",
    ),
    ErrorCode(
        "cli.unknown_example",
        "error",
        "No case with this name ships with omsys.",
        "Use a name `omsys examples` lists.",
    ),
    ErrorCode(
        "cli.file_exists",
        "error",
        "A file the command would write is there already.",
        "Name another folder, or move the file.",
    ),
    ErrorCode(
        "cli.invalid_wall_time",
        "error",
        "The wall time asked for is not a positive time.",
        'Give a time with a unit, e.g. "2 h"; a plain number is seconds.',
    ),
    ErrorCode(
        "cli.unexpected_error",
        "error",
        "The command stopped on an error omsys did not expect.",
        "Report it as a fault in omsys, with the command line.",
    ),
    ErrorCode(
        "cli.mcp_unavailable",
        "error",
        "The MCP server needs the mcp package, which is not installed.",
        "Install omsys with its mcp extra: pip install 'omsys[mcp]'.",
    ),
    ErrorCode(
        "cli.usage",
        "error",
        "The command line is not valid.",
        "Run `omsys <command> --help`.",
    ),
)
