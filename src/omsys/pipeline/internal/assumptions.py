"""Whether the assumptions of each physics hold in the results (ADR 0105).

A solve can converge and balance and still be of a model that does not fit. The catalog
says what can be seen of that in the results, with its limits and where they come from;
this module measures it. Nothing here judges the solve, which
:mod:`omsys.pipeline.internal.checks` does, and no result is changed or held back.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from omsys.model.catalog import CATALOG_KEY, catalog_entries
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.pointers import escape

from ..interfaces import SICase
from .fields import ReaderUnavailable, at_nodes, evaluate_array, modules, property_at
from .query import FieldOf, QueryError, _times, fields_of, read

Block = dict[str, Any]
Found = tuple[float, float | None]
"""The value measured, and the limit of it where the material gives one."""
Warmer = Callable[[Any], Any] | None
"""How far an elastic body's temperature is above the reference, at points; None without
thermal expansion."""


HOOKE = ("youngs_modulus", "poisson_ratio")


class NotEvaluated(Exception):
    """The assumption cannot be checked; the message says why."""


def _field(fields: dict[str, FieldOf], name: str) -> FieldOf:
    if name not in fields:
        raise NotEvaluated(f"the run has no {name} result")
    return fields[name]


Material = dict[str, Any]
"""The block's material as the case gives it in SI; a property that varies with the position
is the function of the points that gives it (ADR 0110)."""


def _material(si: SICase, name: str, given: Block) -> Material:
    """Return a material whose varying properties can be evaluated at points."""
    return {
        prop: (lambda points, prop=prop: property_at(si, name, prop, points))
        if si.property_form(name, prop) == "position"
        else value
        for prop, value in given.items()
    }


def _at(material: Material, name: str, points: Any) -> Any:
    """Return a property at the points: a number where it is constant."""
    value = material.get(name)
    return value(points) if callable(value) else _given(material, name)


def _given(material: Material, name: str) -> float:
    value = material.get(name)
    if not isinstance(value, int | float):
        raise NotEvaluated(f"the material gives no `{name}`")
    return float(value)


def displacement(fields: dict[str, FieldOf], material: Block, warmer: Warmer = None) -> Found:
    """Return how far the body moves relative to itself, over its size."""
    np, _ = modules()
    del material, warmer
    data = read(_field(fields, "displacement"), None)
    size = float(np.linalg.norm(np.ptp(data.points, axis=0)))
    return float(np.linalg.norm(np.ptp(data.values, axis=0))) / size, None


def strain(fields: dict[str, FieldOf], material: Block, warmer: Warmer = None) -> Found:
    """Return the largest principal strain in size, by Hooke's law from the stress.

    The expansion with the temperature is part of it (ADR 0108).
    """
    np, _ = modules()
    data = read(_field(fields, "stress"), None)
    at = data.points
    e, nu = (np.broadcast_to(_at(material, p, at), len(at))[:, None, None] for p in HOOKE)
    stress = data.values.reshape(-1, 3, 3)
    trace = np.trace(stress, axis1=1, axis2=2)
    strains = ((1 + nu) * stress - nu * trace[:, None, None] * np.eye(3)) / e
    if warmer is not None:
        expansion = _at(material, "thermal_expansion", at) * warmer(at)
        strains = strains + expansion[:, None, None] * np.eye(3)
    if not np.all(np.isfinite(strains)):
        return math.nan, None
    return float(np.max(np.abs(np.linalg.eigvalsh(strains)))), None


def von_mises(fields: dict[str, FieldOf], material: Block, warmer: Warmer = None) -> Found:
    """Return the largest von Mises stress, and the yield strength."""
    del warmer
    np, _ = modules()
    limit = _given(material, "yield_strength")
    return float(np.max(read(_field(fields, "von_mises_stress"), None).values)), limit


def _temperatures(fields: dict[str, FieldOf], best: Callable[..., Any]) -> float:
    """Return the extreme temperature over every step the run wrote."""
    of = _field(fields, "temperature")
    return float(best([float(best(read(of, t).values.ravel())) for t in _times(of.file)]))


def highest(fields: dict[str, FieldOf], material: Block, warmer: Warmer = None) -> Found:
    """Return the highest temperature, and the highest the properties are valid at."""
    del warmer
    limit = _given(material, "highest_temperature")
    return _temperatures(fields, modules()[0].max), limit


def lowest(fields: dict[str, FieldOf], material: Block, warmer: Warmer = None) -> Found:
    """Return the lowest temperature, and the lowest the properties are valid at."""
    del warmer
    limit = _given(material, "lowest_temperature")
    return _temperatures(fields, modules()[0].min), limit


MEASURES: dict[str, Callable[[dict[str, FieldOf], Block, Warmer], Found]] = {
    "small_displacement": displacement,
    "small_strain": strain,
    "below_yield": von_mises,
    "below_highest_temperature": highest,
    "above_lowest_temperature": lowest,
}


def assumptions(
    directory: Path, si: SICase, record: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[Issue]]:
    """Check the assumptions of each physics; return what run.json records, and the issues."""
    case = si.model_dump(mode="json")["case"]
    made: list[dict[str, Any]] = []
    issues: list[Issue] = []
    for name, block in sorted((case.get("physics") or {}).items()):
        entry = catalog_entries()[block["type"]][CATALOG_KEY]
        warmer = _warmer(si, name, block)
        for check in entry.get("assumption_checks", []):
            material = _material(si, block["material"], case["materials"][block["material"]])
            row = _evaluate(directory, record, material, check, warmer)
            made.append({"assumption": check["name"], "physics": name, **row})
            if row["status"] == "may_not_hold":
                issues.append(
                    Issue(f"assumption.{check['name']}", f"/physics/{name}", row["reason"])
                )
    return made, issues


def _warmer(si: SICase, name: str, block: Block) -> Warmer:
    """Return the temperature above the reference, as a function of the points."""
    if block["type"] != "linear_elasticity" or block.get("temperature") is None:
        return None
    reference, given = block["reference_temperature"], block["temperature"]
    pointer = f"/physics/{escape(name)}/temperature"
    conversion, computed = si.expressions.get(pointer), si.given.get(pointer)

    def at(points: Any) -> Any:
        np, _ = modules()
        if computed is not None:
            return at_nodes(computed.file, computed.field, points) - reference
        if conversion is None:
            return np.full(len(points), float(given) - reference)
        found = conversion.scale * evaluate_array(conversion.tree, points, 0.0)
        return np.broadcast_to(found + conversion.offset - reference, (len(points),))

    return at


def _evaluate(
    directory: Path, record: dict[str, Any], material: Block, check: Block, warmer: Warmer
) -> Block:
    row: Block = {
        "status": "not_evaluated",
        "measure": check["measure"],
        "value": None,
        "limit": check.get("limit"),
        "unit": check["unit"],
        "source": check["source"],
        "reason": "",
    }
    try:
        value, limit = MEASURES[check["name"]](fields_of(directory, record), material, warmer)
        if not math.isfinite(value):
            raise NotEvaluated(f"the {check['measure']} is not a finite number")
    except NotEvaluated as err:
        return row | {"reason": str(err)}
    except (QueryError, ReaderUnavailable) as err:
        return row | {"reason": err.issue.message}
    limit = check["limit"] if limit is None else limit
    below = check["bound"] == "at_most"
    holds = value <= limit if below else value >= limit
    unit = f" {check['unit']}" if check["unit"] else ""
    side = ("above", "up to") if below else ("below", "down to")
    reason = f"the {check['measure']} is {value:.3g}{unit}, "
    reason += (
        f"within the limit of {limit:.3g}{unit}"
        if holds
        else f"{side[0]} the limit of {limit:.3g}{unit} the model holds {side[1]}: {check['means']}"
    )
    status = "holds" if holds else "may_not_hold"
    return row | {"status": status, "value": value, "limit": limit, "reason": reason}


register(
    ErrorCode(
        "assumption.small_displacement",
        "warning",
        "The body moves far enough for its change of shape to matter, which the model leaves out.",
        "Check the loads, their units and the stiffness. If they are right, the problem needs a "
        "model with large displacements, which omsys does not have yet.",
    ),
    ErrorCode(
        "assumption.small_strain",
        "warning",
        "The strain is larger than the small strains the model takes.",
        "Check the loads, their units and the stiffness. A strain that grows as the mesh gets "
        "finer is that of a sharp corner or a point support, not of the body.",
    ),
    ErrorCode(
        "assumption.below_yield",
        "warning",
        "The von Mises stress is above the material's yield strength, where it is not elastic.",
        "Read the stresses above the yield strength as a sign of yielding, not as values. A "
        "stress that grows as the mesh gets finer is that of a sharp corner.",
    ),
    ErrorCode(
        "assumption.below_highest_temperature",
        "warning",
        "The temperature goes above the highest the material's properties are given for.",
        "Use properties for the temperatures of the result.",
    ),
    ErrorCode(
        "assumption.above_lowest_temperature",
        "warning",
        "The temperature goes below the lowest the material's properties are given for.",
        "Use properties for the temperatures of the result.",
    ),
)
