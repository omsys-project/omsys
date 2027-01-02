"""The spread of a result from uncertain inputs: a case solved for samples (ADR 0132).

Each uncertain parameter has a distribution. The samples are drawn as a Latin hypercube:
each parameter's distribution is cut into as many equally likely parts as there are samples,
and each part is drawn from once.
"""

from __future__ import annotations

import math
import random
import re
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from omsys.model.errors import ErrorCode, Issue, register

from .fields import ReaderUnavailable, modules
from .limits import Limits
from .report import Block, Code, Heading, Paragraph, Table, Text
from .run import Backends, Component, claim
from .study import InvalidQuantity, parse_quantity
from .sweep import MOST_POINTS, Points, cases_of, points_table, table_of, with_unit, write_files

DRAWS = 50
FEWEST_SAMPLES = 10
SEED = 1
PERCENTILES = {"p5": 0.05, "p50": 0.5, "p95": 0.95}


@dataclass(frozen=True)
class Distribution:
    """How a parameter is distributed, as written and as a function."""

    name: str
    text: str
    unit: str
    value: Callable[[float], float]
    """The value below which a share of the distribution lies, for a share between 0 and 1."""


@dataclass
class UncertaintyResult:
    """What :func:`uncertainty_of` found: its result, or None, and the issues."""

    result: dict[str, Any] | None
    issues: list[Issue] = field(default_factory=list)


class InvalidUncertainty(Exception):
    """The samples cannot be drawn; the issue says why."""

    def __init__(self, why: str, expected: str, found: str | None = None) -> None:
        """Keep the issue to report."""
        super().__init__(why)
        self.issue = Issue("uncertainty.invalid_request", "", why, expected=expected, found=found)


_FORM = "`k=normal(45 W/(m*K), 3 W/(m*K))`, `size=uniform(9 mm, 11 mm)` or a lognormal one"
_NUMBER = re.compile(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*?)\s*")


def parse_distribution(text: str) -> Distribution:
    """Read ``NAME=normal(MEAN, DEVIATION)``, ``uniform(LOW, HIGH)`` or ``lognormal(MEDIAN, S)``."""
    name, equals, given = (part.strip() for part in text.partition("="))
    kind, opened, rest = given.partition("(")
    kind = kind.strip()
    numbers = rest[:-1].split(",") if rest.endswith(")") else []
    if not equals or not name or not opened or len(numbers) != 2:
        raise InvalidUncertainty(f"{text!r} gives a parameter no distribution", _FORM, text)
    (a, unit), (b, other) = (_quantity(n, text) for n in numbers)
    if kind == "lognormal":
        if other or a <= 0 or b <= 0:
            raise InvalidUncertainty(
                f"{text!r} is not a lognormal distribution",
                "its median, above 0, and the standard deviation of its logarithm, above 0 and "
                "without a unit, as in `k=lognormal(45 W/(m*K), 0.1)`",
                text,
            )
        bell = statistics.NormalDist(0, b)
        return Distribution(name, given, unit, lambda u: a * math.exp(bell.inv_cdf(u)))
    if unit != other:
        raise InvalidUncertainty(
            f"the two values of {text!r} have different units",
            "the same unit for both",
            text,
        )
    if kind == "normal":
        if b <= 0:
            raise InvalidUncertainty(
                f"the standard deviation of {text!r} is not above 0", "a positive one", text
            )
        return Distribution(name, given, unit, statistics.NormalDist(a, b).inv_cdf)
    if kind == "uniform":
        if b <= a:
            raise InvalidUncertainty(
                f"the limits of {text!r} are not in order", "the lower one first", text
            )
        return Distribution(name, given, unit, lambda u: a + u * (b - a))
    raise InvalidUncertainty(f"there is no distribution {kind!r}", _FORM, kind)


def _quantity(text: str, whole: str) -> tuple[float, str]:
    found = _NUMBER.fullmatch(text)
    value = float(found[1]) if found else math.inf
    if found is None or not math.isfinite(value):
        raise InvalidUncertainty(f"{text.strip()!r} in {whole!r} is not a number", _FORM, text)
    return value, found[2]


def samples_of(
    distributions: Sequence[Distribution], count: int, seed: int
) -> list[dict[str, float]]:
    """Draw ``count`` samples as a Latin hypercube; the same seed draws the same ones."""
    source = random.Random(seed)
    columns = []
    for distribution in distributions:
        parts = list(range(count))
        source.shuffle(parts)
        shares = ((part + source.random()) / count for part in parts)
        columns.append([distribution.value(min(max(u, 1e-12), 1 - 1e-12)) for u in shares])
    names = [d.name for d in distributions]
    return [dict(zip(names, drawn, strict=True)) for drawn in zip(*columns, strict=True)]


def uncertainty_of(
    case_file: Path,
    directory: Path,
    *,
    vary: Sequence[str],
    quantities: Sequence[str],
    samples: int = DRAWS,
    seed: int = SEED,
    mesher: Component,
    backend: Backends,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
) -> UncertaintyResult:
    """Solve ``case_file`` for samples of its uncertain parameters into ``directory``.

    Every sample is validated before the first is solved. When one fails the
    command stops, without statistics: the others would leave out a part of the distribution.
    """
    try:
        distributions = _distributions(vary, samples)
        asked = [parse_quantity(text) for text in quantities]
        if not asked:
            raise InvalidUncertainty("no quantity is named", "such as `max temperature`")
        modules()
    except (InvalidUncertainty, InvalidQuantity, ReaderUnavailable) as err:
        return UncertaintyResult(None, [err.issue])
    drawn = samples_of(distributions, samples, seed)
    units = {d.name: d.unit for d in distributions}
    points: list[dict[str, float | str]] = [
        {name: f"{value!r} {units[name]}" if units[name] else value for name, value in s.items()}
        for s in drawn
    ]
    source = case_file.absolute().parent
    cases, issues = cases_of(case_file.read_text("utf-8"), points, source)
    if issues:
        return UncertaintyResult(None, issues)
    directory = directory.absolute()
    claim(directory, "uncertainty", "cases")
    made = Points(
        directory,
        source,
        asked,
        mesher=mesher,
        backend=backend,
        limits=limits,
        requested_wall_time=requested_wall_time,
    )
    record: dict[str, Any] = {
        "status": "failed",
        "case": str(case_file),
        "directory": str(directory),
        "parameters": [{"name": d.name, "distribution": d.text} for d in distributions],
        "samples": samples,
        "seed": seed,
        "quantities": [{**column, "statistics": None} for column in made.columns],
        "points": made.rows,
    }
    for point, case in zip(points, cases, strict=True):
        made.solve(point, case)
        for shown, column in zip(record["quantities"], made.columns, strict=True):
            shown["unit"] = column["unit"]
        _write(directory, record)
        if made.issues:  # without this sample there are no statistics, so the others are no use
            break
    if not made.issues:
        record["status"] = "done"
        for k, shown in enumerate(record["quantities"]):
            shown["statistics"] = _statistics([row["values"][k] for row in made.rows], drawn)
        _write(directory, record)
    return UncertaintyResult(record, made.issues)


def _distributions(vary: Sequence[str], samples: int) -> list[Distribution]:
    made = [parse_distribution(text) for text in vary]
    if not made:
        raise InvalidUncertainty("no parameter is uncertain", _FORM)
    names = [d.name for d in made]
    for name in names:
        if names.count(name) > 1:
            raise InvalidUncertainty(f"{name!r} has two distributions", "one for each", name)
    if not FEWEST_SAMPLES <= samples <= MOST_POINTS:
        raise InvalidUncertainty(
            f"{samples} samples are not possible",
            f"{FEWEST_SAMPLES} to {MOST_POINTS}",
            str(samples),
        )
    return made


def _statistics(values: list[float], drawn: list[dict[str, float]]) -> dict[str, Any]:
    deviation = statistics.stdev(values)
    return {
        "mean": statistics.fmean(values),
        "standard_deviation": deviation,
        "standard_error": deviation / math.sqrt(len(values)),
        "minimum": min(values),
        "maximum": max(values),
        "percentiles": {name: _percentile(values, share) for name, share in PERCENTILES.items()},
        "correlations": {name: _correlation([s[name] for s in drawn], values) for name in drawn[0]},
    }


def _percentile(values: list[float], share: float) -> float:
    """Return the value below which ``share`` of the distribution lies.

    The sorted values stand for the middles of equally likely parts, as they were drawn.
    """
    ordered = sorted(values)
    at = min(max(share * len(ordered) - 0.5, 0), len(ordered) - 1)
    low = math.floor(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (at - low) * (ordered[high] - ordered[low])


def _correlation(inputs: list[float], values: list[float]) -> float | None:
    """Return Pearson's correlation, or None for a result that does not change."""
    spread = max(values) - min(values)
    if spread <= 1e-9 * max(map(abs, values)):  # no more than the solver's error
        return None
    return statistics.correlation(inputs, values)


# --- the files -----------------------------------------------------------------------------


def uncertainty_blocks(record: dict[str, Any]) -> tuple[str, list[Block]]:
    """Return the report's title and its blocks."""
    title = f"Uncertainty: {Path(record['case']).name}"
    names = [p["name"] for p in record["parameters"]]
    blocks: list[Block] = [
        Heading(1, title),
        Paragraph(
            (
                f"The case solved for {record['samples']} samples of its uncertain parameters, "
                f"drawn as a Latin hypercube with the seed {record['seed']}. Each sample has a "
                "run directory of its own, with its checks.",
            )
        ),
        Table(
            ("Parameter", "Distribution"),
            tuple(((Code(p["name"]),), (p["distribution"],)) for p in record["parameters"]),
        ),
        Heading(2, "Results"),
    ]
    found = [q for q in record["quantities"] if q["statistics"] is not None]
    if found:
        rows: list[tuple[Text, ...]] = []
        for q in found:
            s = q["statistics"]
            shown = (s["mean"], s["standard_error"], s["standard_deviation"])
            shown += tuple(s["percentiles"][p] for p in PERCENTILES)
            rows.append(((with_unit(q),), *((f"{v:.6g}",) for v in shown)))
        blocks += [
            Table(
                (
                    "Quantity",
                    "Mean",
                    "Its standard error",
                    "Standard deviation",
                    "5 %",
                    "50 %",
                    "95 %",
                ),
                tuple(rows),
            ),
            Heading(2, "What the spread comes from"),
            Paragraph(
                (
                    "The correlation of each parameter with each quantity: near 1 or -1 when the "
                    "quantity follows it along a line, near 0 when it does not.",
                )
            ),
            Table(
                ("Quantity", *names),
                tuple(
                    (
                        (q["quantity"],),
                        *(("—" if r is None else f"{r:.2f}",) for r in _correlations(q)),
                    )
                    for q in found
                ),
            ),
        ]
    else:
        blocks.append(
            Paragraph(("There are no statistics, since a sample did not give its values.",))
        )
    return title, [*blocks, Heading(2, "Samples"), points_table(record, names)]


def _correlations(quantity: dict[str, Any]) -> list[float | None]:
    return list(quantity["statistics"]["correlations"].values())


def _write(directory: Path, record: dict[str, Any]) -> None:
    table = table_of(record, [p["name"] for p in record["parameters"]])
    write_files(directory, "uncertainty", record, table, uncertainty_blocks(record), "ADR 0132")


register(
    ErrorCode(
        "uncertainty.invalid_request",
        "error",
        "An uncertainty run needs a distribution for each uncertain parameter, a quantity to "
        f"measure, and {FEWEST_SAMPLES} to {MOST_POINTS} samples.",
        "Write a distribution as `k=normal(45 W/(m*K), 3 W/(m*K))`, `size=uniform(9 mm, 11 mm)` "
        "or `k=lognormal(45 W/(m*K), 0.1)`, one for each parameter.",
    ),
)
