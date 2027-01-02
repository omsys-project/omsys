"""Mesh studies: how far a run's numbers are from those of an ever finer mesh (ADR 0106).

The case is solved on its own mesh and on coarser ones, every element size scaled by one
ratio. From a quantity's value on the three finest meshes come the observed order, the
value Richardson extrapolation gives for an element size of zero, and the grid convergence
index (GCI) of the case's own mesh. Where the values do not behave as the method needs,
the study says so and gives no index.
"""

from __future__ import annotations

import copy
import json
import math
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.pointers import tokens
from omsys.model.validation import validate_case_text

from .credibility import add_evidence, entry
from .fields import ReaderUnavailable, modules
from .histories import PHYSICS
from .limits import Limits
from .query import QueryError, block_of, history, integral, probe, stats
from .report import (
    Block,
    Bullets,
    Code,
    Heading,
    Paragraph,
    Table,
    Text,
    number,
    to_html,
    to_markdown,
)
from .run import Backends, Component, RunResult, claim, run_case, run_record_schema

FILES = ("study.json", "study.md", "study.html")
KINDS = ("max", "min", "mean", "integral", "probe", "final")
LEVELS = 3
RATIO = 2.0
LEAST_RATIO = 1.1
"""Two meshes whose measured sizes differ by less are not two levels of a study."""
CLOSE = 0.1
"""How near the observed order is to the method's, relatively, for the smaller factor."""
FACTORS = (1.25, 3.0)
"""The safety factor of an order that is close to the method's, and of one that is not."""
LEAST_ORDER = 0.5
"""The lowest order the index is computed with."""
SAME = 1e-9
"""Values closer than this, relative to their size, are the same but for round-off."""
PRIMARY = ("temperature", "displacement", "velocity")
"""The fields the engines solve for, whose error falls one order faster than that of what
is derived from their gradient, and than that of the pressure."""
ABOVE = 2.0
"""An observed order this far above the method's comes from values that happen to agree."""


# --- what to measure -----------------------------------------------------------------------


@dataclass(frozen=True)
class Quantity:
    """One number of a result, such as ``max von_mises_stress in hole``."""

    text: str
    kind: str
    field: str
    component: str | None = None
    region: str | None = None
    point: tuple[float | str, ...] | None = None
    block: str | None = None


class InvalidQuantity(Exception):
    """The quantity cannot be read; the issue says why."""

    def __init__(self, text: str, why: str) -> None:
        """Say what is wrong with ``text``."""
        super().__init__(why)
        self.issue = Issue(
            "study.invalid_quantity",
            "",
            f"{text!r} is not a quantity: {why}",
            expected="such as `max von_mises_stress in hole` or `probe temperature at 0.1, 0.2`",
            found=text,
        )


def parse_quantity(text: str) -> Quantity:
    """Read ``KIND FIELD[.COMPONENT] [in REGION | at X, Y[, Z]] [of BLOCK]``."""
    rest, _, block = text.partition(" of ")
    words = rest.split(None, 2)
    if len(words) < 2 or words[0] not in KINDS:
        raise InvalidQuantity(text, f"it starts with one of {', '.join(KINDS)}, then a field")
    kind, name = words[0], words[1]
    where = words[2].strip() if len(words) > 2 else ""
    of, _, component = name.partition(".")
    region: str | None = None
    point: tuple[float | str, ...] | None = None
    if kind == "probe":
        if not where.startswith("at "):
            raise InvalidQuantity(text, "a probe needs its point, as in `at 0.1, 20 mm`")
        point = tuple(_coordinate(c.strip()) for c in where[3:].split(","))
    elif where:
        if not where.startswith("in ") or len(where.split()) != 2:
            raise InvalidQuantity(text, f"{where!r} is not a region, as in `in hole`")
        region = where.split()[1]
    return Quantity(text, kind, of, component or None, region, point, block.strip() or None)


def _coordinate(text: str) -> float | str:
    """Return a coordinate as a number, or as it is written, for its unit."""
    try:
        return float(text)
    except ValueError:
        return text


def measure(run: RunResult, quantity: Quantity) -> tuple[float, str]:
    """Return the value of ``quantity`` in a run, and its unit."""
    record, directory = run.record, run.directory
    folder = block_of(record, quantity.kind, quantity.block)
    if folder is not None:
        directory = directory / folder
        record = json.loads((directory / "run.json").read_text("utf-8"))
    if quantity.kind == "probe":
        assert quantity.point is not None
        found = probe(directory, record, quantity.field, [quantity.point], None)
        return _component(quantity, found["values"], "value"), found["unit"]
    if quantity.kind == "integral":
        found = integral(directory, record, quantity.field, quantity.region, None)
        return _component(quantity, found["integrals"], "value"), found["integral_unit"]
    if quantity.kind == "final" or _of_a_system(record):
        found = history(directory, record, quantity.field)
        if quantity.region is not None or quantity.component is not None:
            raise InvalidQuantity(quantity.text, "a state has no region and no component")
        return found["last" if quantity.kind == "final" else quantity.kind], found["unit"]
    found = stats(directory, record, quantity.field, quantity.region, None)
    return _component(quantity, found["statistics"], quantity.kind), found["unit"]


def _of_a_system(record: dict[str, Any]) -> bool:
    return any(f["physics"] == PHYSICS for r in record["results"] for f in r["fields"])


def _component(quantity: Quantity, rows: list[dict[str, Any]], key: str) -> float:
    names = [row["component"] for row in rows]
    wanted = quantity.component or (names[0] if len(names) == 1 else None)
    if wanted not in names:
        named = "no component" if wanted is None else f"the component {wanted!r}"
        raise InvalidQuantity(
            quantity.text, f"{quantity.field} has several and it names {named}: {', '.join(names)}"
        )
    value = rows[names.index(wanted)][key]
    if value is None or not math.isfinite(value):
        raise InvalidQuantity(quantity.text, "its value is not a finite number")
    return float(value)


# --- the estimate --------------------------------------------------------------------------


@dataclass
class Estimate:
    """What three values on ever finer meshes say about the finest."""

    verdict: str
    """``converging``, ``resolved``, ``oscillating``, ``diverging`` or ``not_asymptotic``."""
    reason: str
    order: float | None = None
    extrapolated: float | None = None
    index: float | None = None
    """The grid convergence index, in the unit of the value: half the width of the band."""
    factor: float | None = None


def observed_order(sizes: Sequence[float], values: Sequence[float]) -> float | None:
    """Return the order p for which ``f = f0 + C h^p`` passes through three values.

    ``sizes`` and ``values`` go from coarse to fine. None when the differences do not fall
    as they would for any order above 0.
    """
    coarse, fine = values[0] - values[1], values[1] - values[2]
    if fine == 0 or coarse / fine <= 0:
        return None
    wide, narrow = math.log(sizes[0] / sizes[1]), math.log(sizes[1] / sizes[2])

    def excess(p: float) -> float:  # grows with p
        scale = math.expm1(p * wide) / -math.expm1(-p * narrow)
        return math.log(scale) - math.log(coarse / fine)

    low, high = 1e-6, 50.0
    if excess(low) >= 0:
        return None
    if excess(high) <= 0:
        return high
    for _ in range(200):
        middle = (low + high) / 2
        low, high = (middle, high) if excess(middle) < 0 else (low, middle)
    return (low + high) / 2


def estimate(sizes: Sequence[float], values: Sequence[float], expected: float) -> Estimate:
    """Judge the three finest of ``values``, given the order ``expected`` of the method."""
    h, f = list(sizes)[-3:], list(values)[-3:]
    largest = max(abs(v) for v in f)
    if max(f) - min(f) <= SAME * largest:
        return Estimate(
            "resolved",
            "the value is the same on the three finest meshes but for round-off",
            extrapolated=f[2],
            index=max(f) - min(f),
        )
    if (f[0] - f[1]) * (f[1] - f[2]) < 0:
        return Estimate(
            "oscillating",
            "the value goes up and down from one mesh to the next, not one way; the last two "
            f"differ by {abs(f[1] - f[2]):.3g}",
        )
    order = observed_order(h, f)
    if order is None:
        return Estimate(
            "diverging",
            "the value changes as much on finer meshes as on coarser ones: it may have no "
            "limit, as a stress at a sharp corner has none; the last two differ by "
            f"{abs(f[1] - f[2]):.3g}",
        )
    if not expected / 2 <= order <= expected + ABOVE:
        return Estimate(
            "not_asymptotic",
            f"the observed order, {order:.3g}, is far from the {expected:g} of the method: "
            + (
                "the values of the two finest meshes may be close by chance"
                if order > expected
                else "the meshes are too coarse, or the exact solution is not smooth there"
            )
            + f"; the last two differ by {abs(f[1] - f[2]):.3g}",
            order=order,
        )
    gain = math.expm1(order * math.log(h[1] / h[2]))
    close = abs(order - expected) <= CLOSE * expected
    factor = FACTORS[0] if close else FACTORS[1]
    used = expected if close else min(max(LEAST_ORDER, order), expected)
    index = factor * abs(f[1] - f[2]) / math.expm1(used * math.log(h[1] / h[2]))
    return Estimate(
        "converging",
        f"the observed order, {order:.3g}, is "
        + ("close to" if close else "not far from")
        + f" the {expected:g} of the method",
        order=order,
        extrapolated=f[2] - (f[1] - f[2]) / gain,
        index=index,
        factor=factor,
    )


def expected_order(case: dict[str, Any], quantity: Quantity) -> float:
    """Return the order the method converges with for smooth solutions."""
    return float((case["mesh"].get("order") or 1) + (quantity.field in PRIMARY))


# --- the meshes ----------------------------------------------------------------------------


def scaled(text: str, factors: Sequence[float], directory: Path) -> tuple[list[Any], list[Issue]]:
    """Return the case with its element sizes times each factor, or the issues."""
    checked = validate_case_text(text, directory=directory)
    errors = [i for i in checked.issues if i.severity == "error"]
    if errors or checked.data is None:
        return [], errors
    data = checked.data
    if checked.kind != "field":
        return [], [
            Issue(
                "study.no_mesh",
                "/problem/kind",
                "a dynamic system has no mesh to refine; every run of one checks how much its "
                "result depends on the tolerance",
                fix="use `omsys run`, and read the check `tolerance`",
            )
        ]
    mesh = data["mesh"]
    if "size" not in mesh:
        return [], [
            Issue(
                "study.mesh_fixed",
                "/mesh",
                "a mesh study makes meshes of other sizes, and the case's mesh has no `size`",
                fix="give the geometry with `mesh: {generator: gmsh, size: ...}`",
            )
        ]
    pointers = ["/mesh/size"]
    pointers += [f"/mesh/refine/{i}/size" for i in range(len(mesh.get("refine") or []))]
    si = {c.pointer: c.si_value for c in checked.conversions if c.si_value is not None}
    made = []
    for factor in factors:
        case = copy.deepcopy(data)
        for pointer in pointers:
            _put(case, tokens(pointer), f"{si[pointer] * factor!r} m")
        made.append(case)
    return made, []


def _put(data: Any, path: list[str], value: Any) -> None:
    for token in path[:-1]:
        data = data[int(token)] if isinstance(data, list) else data[token]
    data[path[-1]] = value


@dataclass
class StudyResult:
    """What :func:`study_case` found: its result, or None, and the issues."""

    result: dict[str, Any] | None
    issues: list[Issue] = field(default_factory=list)


def study_case(
    case_file: Path,
    directory: Path,
    *,
    quantities: Sequence[str],
    mesher: Component,
    backend: Backends,
    levels: int = LEVELS,
    ratio: float = RATIO,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
) -> StudyResult:
    """Solve ``case_file`` on ``levels`` meshes into the new or empty ``directory``.

    The last level is the case's own mesh; each one before has elements ``ratio`` times
    larger. ``study.json`` and its report are written beside the levels' runs.
    """
    try:
        asked = [parse_quantity(text) for text in quantities]
        modules()
    except InvalidQuantity as err:
        return StudyResult(None, [err.issue])
    except ReaderUnavailable as err:
        return StudyResult(None, [err.issue])
    if not asked or levels < 3 or not ratio >= LEAST_RATIO:
        return StudyResult(None, [_refused(len(asked), levels, ratio)])
    factors = [ratio**k for k in reversed(range(levels))]
    cases, issues = scaled(case_file.read_text("utf-8"), factors, case_file.absolute().parent)
    if issues:
        return StudyResult(None, issues)
    directory = directory.absolute()
    claim(directory, "study", "cases")
    runs: list[RunResult] = []
    for n, case in enumerate(cases, start=1):
        level = directory / "cases" / f"level-{n}.json"
        level.write_text(json.dumps(case, indent=2) + "\n", "utf-8")
        run = run_case(
            level,
            directory / f"level-{n}",
            mesher=mesher,
            backend=backend,
            limits=limits,
            requested_wall_time=requested_wall_time,
            source_directory=case_file.absolute().parent,
        )
        runs.append(run)
        if not run.ok:  # the finer ones cost more and cannot make up for it
            issues.append(
                Issue(
                    "study.level_failed",
                    "",
                    f"level {n}, with elements {factors[n - 1]:.3g} times those of the case, did "
                    f"not succeed: the run {run.record['status']}"
                    + "".join(
                        f"; {i.code}: {i.message}" for i in run.issues if i.severity == "error"
                    ),
                    fix=f"read the issues in level-{n}/run.json",
                )
            )
            break
    made = [_level(n, factors[n - 1], run) for n, run in enumerate(runs, start=1)]
    if not issues:
        issues += _unrefined([level["h"] for level in made])
    rows = []
    if not issues:
        for quantity in asked:
            row, found = _study(quantity, cases[-1], runs, [level["h"] for level in made])
            rows.append(row)
            issues += found
    record = {
        "status": "failed" if any(i.severity == "error" for i in issues) else "done",
        "case": str(case_file),
        "directory": str(directory),
        "ratio": ratio,
        "levels": made,
        "quantities": rows,
    }
    _write(directory, record)
    if rows:  # the finest level is the run of the case itself: say there what is now known
        known = [_evidence(row) for row in rows]
        add_evidence(runs[-1].directory, "mesh_study", known, run_record_schema())
    return StudyResult(record, issues)


def _evidence(row: dict[str, Any]) -> dict[str, Any]:
    """Return what a mesh study says of a quantity, for its run's credibility summary."""
    status, reason = "warning", f"no estimate of the error: {row['reason']}"
    if row["gci"] is not None:
        unit = "" if row["unit"] is None else f" {row['unit']}"
        value, band = f"{row['values'][-1]:.6g}{unit}", f"{row['gci']:.2g}{unit}"
        status, reason = "passed", f"{value}, within {band} of that of an ever finer mesh"
    elif row["verdict"] == "not_measured":
        status = "not_evaluated"
    return entry("mesh_study", status, reason, row["quantity"], "../study.json")


def _refused(quantities: int, levels: int, ratio: float) -> Issue:
    if not quantities:
        why, fix = "it names no quantity", "name one, such as `max von_mises_stress`"
    elif levels < 3:
        why, fix = f"{levels} meshes do not give an order", "use 3 levels or more"
    else:
        why = f"a ratio of {ratio:g} between element sizes is too small"
        fix = f"use {LEAST_RATIO} or more; 1.5 to 2 is usual"
    return Issue("study.invalid_request", "", f"the mesh study cannot be made: {why}", fix=fix)


def _level(n: int, factor: float, run: RunResult) -> dict[str, Any]:
    meshes = [run.record.get("mesh")]
    if run.record.get("blocks"):
        meshes = [block["mesh"] for block in run.record["blocks"].values()]
    made = [m for m in meshes if m is not None]
    whole = len(made) == len(meshes)
    cells = sum(m["cells"] for m in made) if whole else None
    return {
        "directory": f"level-{n}",
        "status": run.record["status"],
        "factor": factor,
        "cells": cells,
        "nodes": sum(m["nodes"] for m in made) if whole else None,
        "h": float(cells) ** (-1 / made[0]["dimension"]) if cells else None,
    }


def _unrefined(sizes: list[float]) -> list[Issue]:
    for n in range(len(sizes) - 1):
        if sizes[n] / sizes[n + 1] < LEAST_RATIO:
            return [
                Issue(
                    "study.not_refined",
                    "/mesh/size",
                    f"level {n + 2} has elements only {sizes[n] / sizes[n + 1]:.3g} times smaller "
                    f"than level {n + 1}: the geometry or its file, and not `mesh.size`, sets them",
                    fix="use a smaller `mesh.size`, or a geometry file without sizes of its own",
                )
            ]
    return []


def _study(
    quantity: Quantity, case: dict[str, Any], runs: list[RunResult], sizes: list[float]
) -> tuple[dict[str, Any], list[Issue]]:
    row: dict[str, Any] = {
        "quantity": quantity.text,
        "unit": None,
        "values": None,
        "expected_order": expected_order(case, quantity),
        "orders": None,
        "verdict": "not_measured",
        "reason": "",
        "extrapolated": None,
        "gci": None,
        "relative_gci": None,
        "safety_factor": None,
    }
    try:
        found = [measure(run, quantity) for run in runs]
    except (QueryError, InvalidQuantity) as err:
        return row | {"reason": err.issue.message}, [err.issue]
    values = [value for value, _ in found]
    made = estimate(sizes, values, row["expected_order"])
    row |= {
        "unit": found[0][1],
        "values": values,
        "orders": [
            observed_order(sizes[i : i + 3], values[i : i + 3]) for i in range(len(values) - 2)
        ],
        "verdict": made.verdict,
        "reason": made.reason,
        "extrapolated": made.extrapolated,
        "gci": made.index,
        "relative_gci": None
        if made.index is None or values[-1] == 0
        else made.index / abs(values[-1]),
        "safety_factor": made.factor,
    }
    if made.index is not None:
        return row, []
    message = f"no error estimate for {quantity.text}: {made.reason}"
    return row, [Issue("study.no_estimate", "", message, found=quantity.text)]


# --- the report ----------------------------------------------------------------------------


def _dash(value: Any) -> str:
    return "—" if value is None else number(value)


def study_blocks(record: dict[str, Any]) -> tuple[str, list[Block]]:
    """Return the report's title and its blocks."""
    title = f"Mesh study: {Path(record['case']).name}"
    blocks: list[Block] = [
        Heading(1, title),
        Paragraph(
            (
                "The case solved on ever finer meshes; the last is its own. The grid "
                "convergence index (GCI) is how far the last value may be from that of an "
                "ever finer mesh. It is about the mesh alone: not about the time step, the "
                "model or what was put in.",
            )
        ),
        Heading(2, "Meshes"),
        Table(
            ("Level", "Status", "Element size", "Cells", "Nodes"),
            tuple(
                (
                    (Code(level["directory"]),),
                    (level["status"],),
                    (f"{level['factor']:.3g} times the case's",),
                    (_dash(level["cells"]),),
                    (_dash(level["nodes"]),),
                )
                for level in record["levels"]
            ),
        ),
        Heading(2, "Quantities"),
    ]
    if not record["quantities"]:
        blocks.append(Paragraph(("Not measured: the study did not get that far.",)))
    for q in record["quantities"]:
        unit = "" if q["unit"] is None else f" {q['unit']}"
        lines: list[Text] = [(f"{q['verdict'].replace('_', ' ')}: {q['reason']}",)]
        if q["values"] is not None:
            lines.append((f"on each mesh: {', '.join(number(v) for v in q['values'])}{unit}",))
        if q["gci"] is not None:
            share = "" if q["relative_gci"] is None else f", {100 * q['relative_gci']:.2g} %"
            lines += [
                (f"extrapolated to an element size of zero: {number(q['extrapolated'])}{unit}",),
                (f"GCI of the last mesh: ± {number(q['gci'])}{unit}{share}",),
            ]
        blocks += [Heading(3, q["quantity"]), Bullets(tuple(lines))]
    return title, blocks


def _write(directory: Path, record: dict[str, Any]) -> None:
    title, blocks = study_blocks(record)
    source = "study.json", "ADR 0106"
    texts = (
        json.dumps(record, indent=2, allow_nan=False) + "\n",
        to_markdown(blocks, source),
        to_html(blocks, title, source),
    )
    for name, text in zip(FILES, texts, strict=True):
        temporary = directory / (name + ".tmp")
        temporary.write_text(text, "utf-8")
        os.replace(temporary, directory / name)


register(
    ErrorCode(
        "study.invalid_quantity",
        "error",
        "A quantity of a mesh study or a sweep cannot be read or measured.",
        "Write it as `max von_mises_stress in hole`, `integral heat_flux.x in wall` or "
        "`probe temperature at 0.1, 20 mm`; for a coupled case end with `of BLOCK`. Of a state "
        "of a dynamic system: `max`, `min`, `mean` or `final`, such as `final position`.",
    ),
    ErrorCode(
        "study.invalid_request",
        "error",
        "A mesh study needs a quantity, three meshes or more, and a ratio between them.",
        "Name a quantity; leave the levels and the ratio out for three meshes, each twice as fine.",
    ),
    ErrorCode(
        "study.no_mesh",
        "error",
        "A dynamic system has no mesh, so there is nothing to refine.",
        "Use `omsys run`, which checks how much the result depends on the tolerance.",
    ),
    ErrorCode(
        "study.mesh_fixed",
        "error",
        "The case reads its mesh from a file, so omsys cannot make a coarser one.",
        "Give the geometry and let omsys mesh it, with a `mesh.size`.",
    ),
    ErrorCode(
        "study.level_failed",
        "error",
        "The case could not be solved on one of the meshes of the study.",
        "Read the issues of that level's run. Where the coarsest mesh fails, use a smaller "
        "`mesh.size` or a smaller ratio.",
    ),
    ErrorCode(
        "study.not_refined",
        "error",
        "Two meshes of the study are nearly the same.",
        "Something other than `mesh.size` sets the elements: use a smaller size, or a "
        "geometry file without sizes of its own.",
    ),
    ErrorCode(
        "study.no_estimate",
        "warning",
        "The values on the meshes do not behave as an error estimate needs, so none is given.",
        "Try a smaller `mesh.size`. A maximum at a sharp corner or a point support has no "
        "limit on finer meshes: measure away from it, or round the corner.",
    ),
)
