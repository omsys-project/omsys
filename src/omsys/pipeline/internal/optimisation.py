"""The best values of a case's parameters: limits, an objective and constraints (ADR 0133).

Each point the search tries is a case and a run directory of its own, as in a sweep.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.units import UnitError, any_to_si

from .fields import ReaderUnavailable, modules
from .limits import Limits
from .report import Block, Code, Heading, Paragraph, Table, Text, number
from .run import Backends, Component, claim
from .search import Place, Trial, find_lowest
from .study import InvalidQuantity, Quantity, parse_quantity
from .sweep import MOST_POINTS, Points, cases_of, points_table, table_of, with_unit, write_files
from .uncertainty import InvalidUncertainty, parse_distribution

RUNS = 100
TOLERANCE = 0.01
MOST_PARAMETERS = 6
GOALS = ("minimise", "maximise")


@dataclass
class OptimisationResult:
    """What :func:`optimise_case` found: its result, or None, and the issues."""

    result: dict[str, Any] | None
    issues: list[Issue] = field(default_factory=list)


class InvalidOptimisation(Exception):
    """The search cannot be made; the issue says why."""

    def __init__(self, why: str, expected: str, found: str | None = None) -> None:
        """Keep the issue to report."""
        super().__init__(why)
        self.issue = Issue("optimise.invalid_request", "", why, expected=expected, found=found)


@dataclass(frozen=True)
class Limited:
    """A parameter and the limits it may take, in the unit they are written in."""

    name: str
    low: float
    high: float
    unit: str

    def at(self, share: float) -> float:
        """Return the value at a share of the way between the limits."""
        value = self.low + share * (self.high - self.low)
        return float(f"{min(max(value, self.low), self.high):.12g}")

    def written(self, value: float) -> float | str:
        """Return the value as the case takes it."""
        return f"{value!r} {self.unit}" if self.unit else value


@dataclass(frozen=True)
class Constraint:
    """A quantity that must be at most, or at least, a limit in SI units."""

    text: str
    quantity: str
    upper: bool
    limit: float
    dimension: Any

    def met(self, value: float) -> bool:
        """Tell whether ``value`` keeps the limit."""
        return value <= self.limit if self.upper else value >= self.limit

    def passed(self, value: float) -> float:
        """Return how far ``value`` is past the limit, as a share of it; at most 0 when met."""
        past = (value - self.limit) / (abs(self.limit) or 1.0)
        return past if self.upper else -past


def parse_limits(text: str) -> Limited:
    """Read ``NAME=LOW, HIGH``, both in the same unit."""
    name, _, given = text.partition("=")
    try:
        made = parse_distribution(f"{name}=uniform({given})")
    except InvalidUncertainty:
        raise InvalidOptimisation(
            f"{text!r} does not give a parameter two limits",
            "the lower and the upper one in the same unit, as in `size=5 mm, 20 mm`",
            text,
        ) from None
    return Limited(made.name, made.value(0), made.value(1), made.unit)


_CONSTRAINT = re.compile(r"\s*(.+?)\s*(<=|>=)\s*(.+?)\s*")


def parse_constraint(text: str) -> Constraint:
    """Read ``QUANTITY <= VALUE`` or ``QUANTITY >= VALUE``, the value with its unit."""
    found = _CONSTRAINT.fullmatch(text)
    if found is None:
        raise InvalidOptimisation(
            f"{text!r} is not a constraint",
            "a quantity, `<=` or `>=`, and a value with its unit, as in "
            "`max von_mises_stress <= 100 MPa`",
            text,
        )
    parse_quantity(found[1])
    try:
        limit = _si(found[3])
    except UnitError as err:
        raise InvalidOptimisation(
            f"the limit of {text!r} cannot be read: {err}", err.expected or "a value", found[3]
        ) from None
    return Constraint(text.strip(), found[1], found[2] == "<=", limit[0], limit[1])


def _si(text: str) -> tuple[float, Any]:
    try:
        value: float | str = float(text)
    except ValueError:
        value = text
    converted = any_to_si(value)
    return converted[0], converted[3]


@dataclass(frozen=True)
class _Request:
    parameters: list[Limited]
    goal: str
    objective: str
    """A parameter's name, or a quantity."""
    constraints: list[Constraint]
    asked: list[Quantity]


def _request(
    vary: Sequence[str],
    goals: dict[str, str | None],
    subject_to: Sequence[str],
    runs: int,
    tolerance: float,
) -> _Request:
    parameters = [parse_limits(text) for text in vary]
    names = [p.name for p in parameters]
    if not 1 <= len(names) <= MOST_PARAMETERS:
        raise InvalidOptimisation(
            f"{len(names)} parameters are not possible",
            f"1 to {MOST_PARAMETERS}, each with its limits, as in `size=5 mm, 20 mm`",
            str(len(names)),
        )
    for name in names:
        if names.count(name) > 1:
            raise InvalidOptimisation(f"{name!r} has limits twice", "once for each", name)
    given = [(goal, of) for goal, of in goals.items() if of is not None]
    if len(given) != 1:
        raise InvalidOptimisation(
            "there is no single objective",
            "either `minimise` or `maximise`, with a quantity such as `max temperature` or the "
            "name of a parameter varied",
        )
    goal, objective = given[0][0], given[0][1].strip()
    constraints = [parse_constraint(text) for text in subject_to]
    if objective in names and not constraints:
        raise InvalidOptimisation(
            f"{objective!r} alone is best at its limit",
            "a constraint, as in `max von_mises_stress <= 100 MPa`",
            objective,
        )
    if not 1 <= runs <= MOST_POINTS:
        raise InvalidOptimisation(f"{runs} runs are not possible", f"1 to {MOST_POINTS}", str(runs))
    if not 1e-6 <= tolerance <= 0.1:
        raise InvalidOptimisation(
            f"a tolerance of {tolerance} is not possible", "1e-6 to 0.1", str(tolerance)
        )
    wanted = [] if objective in names else [objective]
    wanted += [c.quantity for c in constraints]
    asked = [parse_quantity(text) for text in dict.fromkeys(wanted)]
    return _Request(parameters, goal, objective, constraints, asked)


class _WrongUnit(Exception):
    """A constraint's limit is not in a unit of its quantity."""

    def __init__(self, constraint: Constraint, unit: str) -> None:
        super().__init__(constraint.text)
        self.issue = Issue(
            "optimise.invalid_request",
            "",
            f"the limit of {constraint.text!r} has another dimension than the quantity",
            expected=f"a value in a unit of {unit}",
            found=constraint.text,
        )


def optimise_case(
    case_file: Path,
    directory: Path,
    *,
    vary: Sequence[str],
    minimise: str | None = None,
    maximise: str | None = None,
    subject_to: Sequence[str] = (),
    runs: int = RUNS,
    tolerance: float = TOLERANCE,
    mesher: Component,
    backend: Backends,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
) -> OptimisationResult:
    """Search the values of ``vary`` that make an objective smallest or largest.

    The case is checked at the middle of the limits, and at each limit with the other
    parameters in the middle, before the first run.
    """
    try:
        goals = dict(zip(GOALS, (minimise, maximise), strict=True))
        request = _request(vary, goals, subject_to, runs, tolerance)
        np, _ = modules()
    except (InvalidOptimisation, InvalidQuantity, ReaderUnavailable) as err:
        return OptimisationResult(None, [err.issue])
    source = case_file.absolute().parent
    text = case_file.read_text("utf-8")
    n = len(request.parameters)
    middle: Place = (0.5,) * n
    checked = [middle]
    checked += [tuple(end if j == i else 0.5 for j in range(n)) for i in range(n) for end in (0, 1)]
    _, issues = cases_of(text, [_point(request, place) for place in checked], source)
    if issues:
        return OptimisationResult(None, issues)
    directory = directory.absolute()
    claim(directory, "optimisation", "cases")
    made = Points(
        directory,
        source,
        request.asked,
        mesher=mesher,
        backend=backend,
        limits=limits,
        requested_wall_time=requested_wall_time,
    )
    record: dict[str, Any] = {
        "status": "failed",
        "case": str(case_file),
        "directory": str(directory),
        "parameters": [
            {"name": p.name, "low": p.written(p.low), "high": p.written(p.high)}
            for p in request.parameters
        ],
        "objective": {"goal": request.goal, "of": request.objective},
        "constraints": [c.text for c in request.constraints],
        "tolerance": tolerance,
        "most_runs": runs,
        "converged": False,
        "best": None,
        "quantities": made.columns,
        "points": made.rows,
    }
    found_issues: list[Issue] = []
    rows: dict[Place, dict[str, Any]] = {}

    def function(place: Place) -> Trial | None:
        point = _point(request, place)
        cases, invalid = cases_of(text, [point], source)
        before = len(made.issues)
        row = made.invalid(point, invalid) if invalid else made.solve(point, cases[0])
        row["feasible"] = None
        trial = None
        if len(made.issues) == before:
            trial = _trial(request, place, dict(zip(_texts(request), row["values"], strict=True)))
            _check_units(request, made.columns)
            row["feasible"] = trial.violation == 0
        rows[place] = row
        _write(directory, record)
        return trial

    try:
        search = find_lowest(function, n, tolerance=tolerance, most=runs, np=np)
    except _WrongUnit as err:
        _write(directory, record)
        return OptimisationResult(record, [err.issue])
    first = len(rows) == 1 and search.best is None
    found_issues += [i if first else _avoided(i) for i in made.issues]
    record["converged"] = search.converged
    if search.best is not None:
        trial = search.trials[search.best]
        assert trial is not None
        row = rows[search.best]
        feasible = trial.violation == 0
        if feasible:
            record["best"] = {
                "directory": row["directory"],
                "parameters": row["parameters"],
                "objective": _objective(request, search.best, trial),
                "values": row["values"],
                "at_limit": [
                    p.name
                    for p, x in zip(request.parameters, search.best, strict=True)
                    if min(x, 1 - x) < tolerance
                ],
            }
        found_issues += _unfinished(feasible, search.converged, runs)
        if feasible and search.converged:
            record["status"] = "done"
    _write(directory, record)
    return OptimisationResult(record, found_issues)


def _unfinished(feasible: bool, converged: bool, runs: int) -> list[Issue]:
    issues = []
    if not feasible:
        issues.append(
            Issue(
                "optimise.infeasible",
                "",
                "no point that was solved meets every constraint",
                fix="look at the points: widen the limits or ease a constraint",
            )
        )
    if not converged:
        issues.append(
            Issue(
                "optimise.not_converged",
                "",
                f"the search made its {runs} runs before its steps were below the tolerance",
                fix="allow more `runs`, or vary fewer parameters",
            )
        )
    return issues


def _avoided(issue: Issue) -> Issue:
    return replace(
        issue,
        code="optimise.point_avoided",
        severity="warning",
        message=f"the search went around a point: {issue.message}",
    )


def _point(request: _Request, place: Place) -> dict[str, float | str]:
    return {p.name: p.written(p.at(x)) for p, x in zip(request.parameters, place, strict=True)}


def _texts(request: _Request) -> list[str]:
    return [q.text for q in request.asked]


def _trial(request: _Request, place: Place, values: dict[str, float]) -> Trial:
    names = [p.name for p in request.parameters]
    if request.objective in names:
        i = names.index(request.objective)
        value = place[i]
    else:
        value = values[request.objective]
    return Trial(
        value if request.goal == "minimise" else -value,
        tuple(c.passed(values[c.quantity]) for c in request.constraints),
    )


def _objective(request: _Request, place: Place, trial: Trial) -> float | str:
    for p, x in zip(request.parameters, place, strict=True):
        if p.name == request.objective:
            return p.written(p.at(x))
    return trial.value if request.goal == "minimise" else -trial.value


def _check_units(request: _Request, columns: list[dict[str, Any]]) -> None:
    """Refuse a limit in another dimension than its quantity, which the first run names."""
    units = {column["quantity"]: column["unit"] or "" for column in columns}
    for constraint in request.constraints:
        unit = units[constraint.quantity]
        try:
            _, dimension = _si(f"1 {unit}" if unit not in ("", "1") else "1")
        except UnitError:  # pragma: no cover  (omsys wrote the unit itself)
            continue
        if dimension != constraint.dimension:
            raise _WrongUnit(constraint, unit)


# --- the files -----------------------------------------------------------------------------


def optimisation_blocks(record: dict[str, Any]) -> tuple[str, list[Block]]:
    """Return the report's title and its blocks."""
    title = f"Optimisation: {Path(record['case']).name}"
    names = [p["name"] for p in record["parameters"]]
    objective, best = record["objective"], record["best"]
    what = f"{objective['goal']} {objective['of']}"
    blocks: list[Block] = [
        Heading(1, title),
        Paragraph((f"To {what}.",)),
        Table(
            ("Parameter", "From", "To"),
            tuple(
                ((Code(p["name"]),), (_shown(p["low"]),), (_shown(p["high"]),))
                for p in record["parameters"]
            ),
        ),
    ]
    if record["constraints"]:
        rows = tuple(((c,),) for c in record["constraints"])
        blocks.append(Table(("Constraint",), rows))
    blocks.append(Heading(2, "Best point"))
    if best is None:
        blocks.append(Paragraph(("No point that was solved meets every constraint.",)))
    else:
        found: list[tuple[Text, ...]] = [
            ((Code(name),), (_shown(v),)) for name, v in best["parameters"].items()
        ]
        found += [
            ((with_unit(column),), (number(v),))
            for column, v in zip(record["quantities"], best["values"], strict=True)
        ]
        blocks += [
            Paragraph((Code(best["directory"]), ", the best of those solved.")),
            Table(("Name", "Value"), tuple(found)),
        ]
        if best["at_limit"]:
            limited = ", ".join(best["at_limit"])
            blocks.append(
                Paragraph((f"At a limit: {limited}. Past it there may be a better point.",))
            )
    ended = (
        f"The search ended when its steps were below {number(record['tolerance'])} of each "
        "range. It finds a best point near where it searched, and does not show that there is "
        "no better one elsewhere."
        if record["converged"]
        else "The search did not end: a better point may be near."
    )
    return title, [
        *blocks,
        Paragraph((ended,)),
        Heading(2, "Points"),
        points_table(record, names),
    ]


def _shown(value: float | str) -> str:
    return value if isinstance(value, str) else number(value)


def _write(directory: Path, record: dict[str, Any]) -> None:
    table = table_of(record, [p["name"] for p in record["parameters"]])
    write_files(directory, "optimisation", record, table, optimisation_blocks(record), "ADR 0133")


register(
    ErrorCode(
        "optimise.invalid_request",
        "error",
        "An optimisation needs limits for each parameter and one objective, and its constraints "
        "must be readable.",
        "Give limits as `size=5 mm, 20 mm`, `minimise` or `maximise` a quantity such as "
        "`max temperature` or a parameter's name, and write a constraint as "
        "`max von_mises_stress <= 100 MPa`.",
    ),
    ErrorCode(
        "optimise.infeasible",
        "error",
        "No point that was solved meets every constraint.",
        "Look at the points in the result: widen the limits, or ease a constraint.",
    ),
    ErrorCode(
        "optimise.not_converged",
        "error",
        "The search made its most runs before it ended. The best point so far is in the result.",
        "Allow more `runs`, vary fewer parameters, or accept a larger `tolerance`.",
    ),
    ErrorCode(
        "optimise.point_avoided",
        "warning",
        "The case could not be solved at a point, and the search went around it.",
        "Read the issues of that point's run. If the best point is near it, find out why it "
        "failed before trusting the result.",
    ),
)
