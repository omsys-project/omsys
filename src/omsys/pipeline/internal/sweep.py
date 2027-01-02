"""Parameter sweeps: a case solved for every combination of some parameters' values (ADR 0126).

Each point is a case of its own with a run directory of its own. A point that fails is
reported and does not stop the others.
"""

from __future__ import annotations

import csv
import io
import itertools
import json
import math
import os
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from omsys.model.case_text import parse_case_text
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.pointers import escape
from omsys.model.validation import validate_case, validate_case_text

from .fields import ReaderUnavailable, modules
from .limits import Limits
from .query import QueryError
from .report import Block, Code, Heading, Paragraph, Table, Text, number, to_html, to_markdown
from .run import Backends, Component, RunResult, claim, run_case
from .study import InvalidQuantity, Quantity, measure, parse_quantity

FILES = ("sweep.json", "sweep.csv", "sweep.md", "sweep.html")
MOST_POINTS = 1000
"""The most runs one sweep makes."""


@dataclass
class SweepResult:
    """What :func:`sweep_case` found: its result, or None, and the issues."""

    result: dict[str, Any] | None
    issues: list[Issue] = field(default_factory=list)


def parse_variation(text: str) -> tuple[str, list[float | str]]:
    """Read ``NAME=VALUE, VALUE, ...``; a value is a number, or a quantity with its unit."""
    name, equals, given = text.partition("=")
    values = [_value(v.strip()) for v in given.split(",")]
    if not equals or not name.strip() or "" in values:
        raise _invalid(f"{text!r} does not vary a parameter", "`size=5 mm, 10 mm`", text)
    if len(set(values)) < len(values):
        raise _invalid(f"{text!r} names a value twice", "each value once", text)
    return name.strip(), values


def _value(text: str) -> float | str:
    try:
        value = float(text)
    except ValueError:
        return text
    return value if math.isfinite(value) else text


class InvalidSweep(Exception):
    """The sweep cannot be made; the issue says why."""

    def __init__(self, issue: Issue) -> None:
        """Keep the issue to report."""
        super().__init__(issue.message)
        self.issue = issue


def _invalid(why: str, expected: str, found: str | None = None) -> InvalidSweep:
    return InvalidSweep(Issue("sweep.invalid_request", "", why, expected=expected, found=found))


def _points(vary: Sequence[str]) -> list[dict[str, float | str]]:
    """Return every combination of the values; the last parameter changes fastest."""
    variations = [parse_variation(text) for text in vary]
    names = [name for name, _ in variations]
    if not names:
        raise _invalid("the sweep varies no parameter", "such as `size=5 mm, 10 mm`")
    for name in names:
        if names.count(name) > 1:
            raise _invalid(f"{name!r} is varied twice", "all its values together", name)
    count = math.prod(len(values) for _, values in variations)
    if count > MOST_POINTS:
        raise _invalid(
            f"the sweep has {count} points", f"at most {MOST_POINTS}; split it", str(count)
        )
    return [
        dict(zip(names, chosen, strict=True))
        for chosen in itertools.product(*(values for _, values in variations))
    ]


def _cases(
    text: str, points: Sequence[dict[str, float | str]], directory: Path
) -> tuple[list[Any], list[Issue]]:
    """Return the case as written for each point, or the issues of the first that is invalid."""
    written = validate_case_text(text, directory=directory)
    try:
        data = parse_case_text(text)
    except yaml.YAMLError:
        return [], written.issues
    parameters = data.get("parameters") if isinstance(data, dict) else None
    if not isinstance(parameters, dict):
        parameters = {}
    unknown = [name for name in points[0] if name not in parameters]
    if unknown:
        return [], [
            Issue(
                "sweep.unknown_parameter",
                "/parameters",
                f"the case has no parameter {unknown[0]!r}",
                found=unknown[0],
                alternatives=tuple(sorted(map(str, parameters))),
                fix=f"name the value under `parameters` and write ${{{unknown[0]}}} in its place",
            )
        ]
    unused = {f"/parameters/{escape(name)}" for name in points[0]}
    for issue in written.issues:
        if issue.code == "parameter.unused" and issue.pointer in unused:
            return [], [  # every run would be the same
                replace(
                    issue,
                    code="sweep.unused_parameter",
                    severity="error",
                    message=f"{issue.message}, so varying it changes nothing",
                )
            ]
    made = []
    for n, point in enumerate(points, start=1):
        case = {**data, "parameters": {**parameters, **point}}
        errors = [
            i for i in validate_case(case, directory=directory).issues if i.severity == "error"
        ]
        if errors:
            why = f"{errors[0].message} (at point {n}: {_named(point)})"
            return [], [replace(errors[0], message=why), *errors[1:]]
        made.append(case)
    return made, []


def _named(point: dict[str, float | str]) -> str:
    return ", ".join(f"{k} = {_shown(v)}" for k, v in point.items())


def _shown(value: float | str) -> str:
    return value if isinstance(value, str) else number(value)


def sweep_case(
    case_file: Path,
    directory: Path,
    *,
    vary: Sequence[str],
    quantities: Sequence[str],
    mesher: Component,
    backend: Backends,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
) -> SweepResult:
    """Solve ``case_file`` for each combination of values into the new or empty ``directory``.

    Every point is validated before the first is solved.
    """
    try:
        points = _points(vary)
        asked = [parse_quantity(text) for text in quantities]
        if not asked:
            raise _invalid("the sweep names no quantity", "such as `max temperature`")
        modules()
    except (InvalidSweep, InvalidQuantity, ReaderUnavailable) as err:
        return SweepResult(None, [err.issue])
    source = case_file.absolute().parent
    cases, issues = _cases(case_file.read_text("utf-8"), points, source)
    if issues:
        return SweepResult(None, issues)
    directory = directory.absolute()
    claim(directory, "sweep", "cases")
    rows: list[dict[str, Any]] = []
    record: dict[str, Any] = {
        "status": "failed",
        "case": str(case_file),
        "directory": str(directory),
        "parameters": list(points[0]),
        "quantities": [{"quantity": q.text, "unit": None} for q in asked],
        "points": rows,
    }
    for n, (point, case) in enumerate(zip(points, cases, strict=True), start=1):
        file = directory / "cases" / f"point-{n}.json"
        file.write_text(json.dumps(case, indent=2) + "\n", "utf-8")
        run = run_case(
            file,
            directory / f"point-{n}",
            mesher=mesher,
            backend=backend,
            limits=limits,
            requested_wall_time=requested_wall_time,
            source_directory=source,
        )
        values, found = _measured(n, run, asked, record["quantities"])
        issues += found
        rows.append(
            {
                "directory": f"point-{n}",
                "status": run.record["status"],
                "parameters": point,
                "values": values,
            }
        )
        _write(directory, record)  # after each, so a sweep that is stopped keeps what it found
    if not any(i.severity == "error" for i in issues):
        record["status"] = "done"
        _write(directory, record)
    return SweepResult(record, issues)


def _measured(
    n: int, run: RunResult, asked: Sequence[Quantity], columns: list[dict[str, Any]]
) -> tuple[list[float | None], list[Issue]]:
    """Return each quantity of a point, None where there is none, and the issues."""
    if not run.ok:
        why = "".join(f"; {i.code}: {i.message}" for i in run.issues if i.severity == "error")
        issue = Issue(
            "sweep.point_failed",
            "",
            f"point {n} did not succeed: the run {run.record['status']}{why}",
            fix=f"read the issues in point-{n}/run.json",
        )
        return [None] * len(asked), [issue]
    values: list[float | None] = []
    issues = []
    for quantity, column in zip(asked, columns, strict=True):
        try:
            value, column["unit"] = measure(run, quantity)
            values.append(value)
        except (QueryError, InvalidQuantity) as err:
            values.append(None)
            issues.append(replace(err.issue, message=f"point {n}: {err.issue.message}"))
    return values, issues


# --- the files -----------------------------------------------------------------------------


def _with_unit(column: dict[str, Any]) -> str:
    unit = column["unit"]
    return str(column["quantity"]) + ("" if unit is None else f" ({unit})")


def sweep_blocks(record: dict[str, Any]) -> tuple[str, list[Block]]:
    """Return the report's title and its blocks."""
    title = f"Sweep: {Path(record['case']).name}"
    rows: list[tuple[Text, ...]] = [
        (
            (Code(point["directory"]),),
            (point["status"],),
            *((_shown(v),) for v in point["parameters"].values()),
            *(("—" if v is None else number(v),) for v in point["values"]),
        )
        for point in record["points"]
    ]
    header = (
        "Point",
        "Status",
        *record["parameters"],
        *(_with_unit(column) for column in record["quantities"]),
    )
    return title, [
        Heading(1, title),
        Paragraph(
            (
                "The case solved for each combination of the values. Each point has a run "
                "directory of its own, with its checks.",
            )
        ),
        Table(header, tuple(rows)),
    ]


def _table(record: dict[str, Any]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    columns = [_with_unit(column) for column in record["quantities"]]
    writer.writerow(["point", "status", *record["parameters"], *columns])
    for point in record["points"]:
        given = [point["parameters"][name] for name in record["parameters"]]
        found = ["" if v is None else repr(v) for v in point["values"]]
        writer.writerow([point["directory"], point["status"], *given, *found])
    return out.getvalue()


def _write(directory: Path, record: dict[str, Any]) -> None:
    title, blocks = sweep_blocks(record)
    source = "sweep.json", "ADR 0126"
    texts = (
        json.dumps(record, indent=2, allow_nan=False) + "\n",
        _table(record),
        to_markdown(blocks, source),
        to_html(blocks, title, source),
    )
    for name, text in zip(FILES, texts, strict=True):
        temporary = directory / (name + ".tmp")
        temporary.write_text(text, "utf-8")
        os.replace(temporary, directory / name)


register(
    ErrorCode(
        "sweep.invalid_request",
        "error",
        "A sweep needs parameters with their values, and a quantity to measure.",
        "Vary a parameter as `size=5 mm, 10 mm`, each parameter and each value once, and name a "
        "quantity such as `max temperature`.",
    ),
    ErrorCode(
        "sweep.unknown_parameter",
        "error",
        "The case has no parameter of the name the sweep varies.",
        "Name the value under `parameters` in the case, and write `${name}` where it goes.",
    ),
    ErrorCode(
        "sweep.unused_parameter",
        "error",
        "Nothing in the case uses the parameter the sweep varies, so every run would be the same.",
        "Write `${name}` where the value goes.",
    ),
    ErrorCode(
        "sweep.point_failed",
        "error",
        "The case could not be solved at one point of the sweep.",
        "Read the issues of that point's run. The other points are not affected.",
    ),
)
