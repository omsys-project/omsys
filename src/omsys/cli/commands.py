"""The commands, as functions returning data: the CLI and the MCP server both call these (ADR 0060).

Each command returns an :class:`Outcome`, the ``result`` and ``issues`` of an
``omsys-output/v1`` document. They hold no printing and no argument parsing, so
the CLI and the MCP server cannot drift apart (ADR 0027).
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from omsys.model.catalog import CATALOG_KEY, catalog_entries, render_entry_markdown
from omsys.model.errors import ErrorCode, Issue, Severity, register, registered_codes
from omsys.model.schema import load_schema
from omsys.model.validation import ValidationResult, validate_case_text
from omsys.pipeline.interfaces import SICase
from omsys.pipeline.internal.limits import ConfigError, Limits, load_limits
from omsys.pipeline.internal.report import REPORT_FILES, RecordUnreadable
from omsys.pipeline.internal.run import (
    Component,
    RunDirectoryNotEmpty,
    run_case,
    run_record_schema,
    write_run_report,
)
from omsys.pipeline.internal.runner import (
    RemoteBackend,
    RemoteMesher,
    StepFailed,
    SubprocessRunner,
)
from omsys.pipeline.internal.steps import analysis_of, preflight
from omsys.pipeline.internal.verification import benchmark_schema, verify_benchmark

from . import components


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
    "run": run_record_schema,
    "output": output_schema,
    "benchmark": benchmark_schema,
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


def schema(name: str = "case") -> Outcome:
    """Return a published schema: ``case`` files, ``run`` records or command ``output``."""
    if name not in SCHEMAS:
        return Outcome(None, [_unknown("cli.unknown_schema", "schema", name, list(SCHEMAS))])
    document = SCHEMAS[name]()
    return Outcome({"name": name, "id": document["$id"], "schema": document})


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
        try:
            with tempfile.TemporaryDirectory(prefix="omsys-") as workdir:
                manifest = _remote(component, Path(workdir)).capabilities()
            entry["manifest"] = manifest.model_dump(mode="json")
            entry["available"] = True
        except (StepFailed, OSError) as err:
            issues.append(_unavailable(name, err, "warning"))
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
                RemoteMesher(mesher.factory, runner).capabilities().model_dump(mode="json")
            )
        found["name"] = found["manifest"]["name"]
        found["available"] = True
    except (StepFailed, OSError) as err:
        issues.append(_unavailable("gmsh", err, "warning"))
    return Outcome({"backends": listed, "meshers": [found]}, issues)


def _remote(component: Component, workdir: Path) -> RemoteBackend:
    return RemoteBackend(component.factory, SubprocessRunner(component.environment, workdir))


def _unavailable(name: str, err: Exception, severity: Severity) -> Issue:
    reason = err.issue.message if isinstance(err, StepFailed) else str(err)
    return Issue(
        "cli.backend_unavailable",
        "",
        f"{name} could not be started: {reason}",
        severity=severity,
        found=name,
        fix=f"install its environment, for example `pixi install -e {name}`",
    )


def _backend(name: str | None) -> tuple[str, Component] | Issue:
    """Return the backend named, or the only one installed when none is named."""
    installed = components.backends()
    if name is None:
        if len(installed) == 1:
            return next(iter(installed.items()))
        return Issue(
            "cli.backend_required",
            "",
            "more than one backend is installed; name the one to use",
            alternatives=tuple(installed),
            fix="pass --backend with one of the backends listed",
        )
    if name not in installed:
        return _unknown("cli.unknown_backend", "backend", name, list(installed))
    return name, installed[name]


# --- check -------------------------------------------------------------------------------


def check(case_file: Path, *, backend: str | None = None, strict: bool = False) -> Outcome:
    """Validate a case file; with ``backend``, also check it against that backend and the limits.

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
    }
    outcome = Outcome(result, list(validation.issues))
    if not validation.ok:
        return outcome
    si = SICase.from_validation(validation, source_directory=case_file.resolve().parent)
    result["analysis"] = analysis_of(si)
    result["case_hash"] = si.case_hash
    result["physics"] = {_name(n): b.root.type for n, b in si.case.physics.items()}
    if backend is None:
        return outcome
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        outcome.issues.append(chosen)
        return outcome
    name, component = chosen
    limits = _limits(outcome)
    if limits is None:
        return outcome
    try:
        with tempfile.TemporaryDirectory(prefix="omsys-") as workdir:
            checked = preflight(_remote(component, Path(workdir)), si, limits=limits)
    except (StepFailed, OSError) as err:
        outcome.issues.append(_unavailable(name, err, "error"))
        return outcome
    outcome.issues += checked.issues
    result["backend"] = {"name": name, "accepted": checked.ok}
    return outcome


def _read_case(case_file: Path, what: str = "case file") -> str | Issue:
    try:
        return case_file.read_text("utf-8")
    except FileNotFoundError:
        why = "does not exist"
    except IsADirectoryError:
        why = "is a directory"
    except UnicodeDecodeError:
        return Issue("file.invalid_yaml", "", f"the {what} is not UTF-8 text")
    except OSError as err:
        why = f"cannot be read: {err.strerror}"
    return Issue(
        "cli.file_not_found",
        "",
        f"the {what} {case_file} {why}",
        found=str(case_file),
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


def _name(value: Any) -> str:
    while hasattr(value, "root"):
        value = value.root
    return str(value)


def _limits(outcome: Outcome) -> Limits | None:
    try:
        return load_limits()
    except ConfigError as err:
        outcome.issues += err.issues
        return None


# --- run and report ----------------------------------------------------------------------


def default_run_directory(case_file: Path, base: Path = Path("runs")) -> Path:
    """Return ``runs/<case name>-<n>`` with the smallest ``n`` that is not taken."""
    n = 1
    while (base / f"{case_file.stem}-{n}").exists():
        n += 1
    return base / f"{case_file.stem}-{n}"


def run(case_file: Path, *, output: Path | None = None, backend: str | None = None) -> Outcome:
    """Run a case into a new run directory: validate, mesh, solve, record and report."""
    text = _read_case(case_file)
    if isinstance(text, Issue):
        return Outcome(None, [text])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    _, component = chosen
    outcome = Outcome()
    limits = _limits(outcome)
    if limits is None:
        return outcome
    directory = default_run_directory(case_file) if output is None else output
    try:
        done = run_case(
            case_file, directory, mesher=components.mesher(), backend=component, limits=limits
        )
    except RunDirectoryNotEmpty as err:
        return Outcome(None, [err.issue])
    reports = all((done.directory / name).is_file() for name in REPORT_FILES)
    outcome.result = {
        "status": done.record["status"],
        "directory": str(done.directory),
        "record": "run.json",
        "report": {"markdown": REPORT_FILES[0], "html": REPORT_FILES[1]} if reports else None,
    }
    outcome.issues = list(done.issues)
    return outcome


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


def verify(
    benchmark_file: Path, *, output: Path | None = None, backend: str | None = None
) -> Outcome:
    """Run a verification benchmark and judge it by its rules (ADR 0062)."""
    text = _read_case(benchmark_file, "benchmark file")
    if isinstance(text, Issue):
        return Outcome(None, [text])
    chosen = _backend(backend)
    if isinstance(chosen, Issue):
        return Outcome(None, [chosen])
    _, component = chosen
    outcome = Outcome()
    limits = _limits(outcome)
    if limits is None:
        return outcome
    directory = default_run_directory(benchmark_file) if output is None else output
    try:
        done = verify_benchmark(
            benchmark_file, directory, mesher=components.mesher(), backend=component, limits=limits
        )
    except RunDirectoryNotEmpty as err:
        return Outcome(None, [err.issue])
    return Outcome(done.result, outcome.issues + done.issues)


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
        "The case file does not exist or cannot be read.",
        "Give the path of a case file.",
    ),
    ErrorCode(
        "cli.unknown_backend",
        "error",
        "No installed backend has this name.",
        "Use a name `omsys backends` lists.",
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
        "Use case, run or output.",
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
