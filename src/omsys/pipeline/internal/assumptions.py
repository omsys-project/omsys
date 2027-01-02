"""Whether the assumptions of each physics hold in the results (ADR 0105).

A solve can converge and balance and still be of a model that does not fit. The catalog
says what can be seen of that in the results, with its limits and where they come from;
this module measures it. Nothing here judges the solve, which
:mod:`omsys.pipeline.internal.checks` does, and no result is changed or held back.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from omsys.model.catalog import CATALOG_KEY, catalog_entries
from omsys.model.domains import domains_of
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.pointers import escape

from ..interfaces import SICase
from .fields import ReaderUnavailable, at_nodes, evaluate_array, modules, property_at
from .query import FieldOf, QueryError, Read, _times, fields_of, read, region_of

Block = dict[str, Any]
Found = tuple[float, float | None]
"""The value measured, and the limit of it where the material gives one."""
Material = dict[str, Any]
"""A material as the case gives it in SI; a property that varies with the position is the
function of the points that gives it (ADR 0110)."""
Warmer = Callable[[Any, float], Any] | None
"""How far an elastic body's temperature is above the reference, at points and a time; None without
thermal expansion."""


HOOKE = ("youngs_modulus", "poisson_ratio")


@dataclass(frozen=True)
class Part:
    """A domain of a physics, as the measures see it (ADR 0111)."""

    material: Material
    warmer: Warmer = None
    region: str | None = None
    """Its name, when the physics has several."""
    nodes: Callable[[Read], Any] = lambda data: slice(None)
    """The nodes of a result that lie on it."""

    @property
    def named(self) -> str:
        """Say which domain is meant, when there are several."""
        return f" in {self.region!r}" if self.region else ""


class NotEvaluated(Exception):
    """The assumption cannot be checked; the message says why."""


def _field(fields: dict[str, FieldOf], name: str) -> FieldOf:
    if name not in fields:
        raise NotEvaluated(f"the run has no {name} result")
    return fields[name]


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


def displacement(fields: dict[str, FieldOf], part: Part) -> Found:
    """Return how far the body moves relative to itself, over its size."""
    np, _ = modules()
    del part
    steps = _steps(_field(fields, "displacement"))
    size = float(np.linalg.norm(np.ptp(steps[0].points, axis=0)))
    return max(float(np.linalg.norm(np.ptp(s.values, axis=0))) for s in steps) / size, None


def strain(fields: dict[str, FieldOf], part: Part) -> Found:
    """Return the largest principal strain in size, by Hooke's law from the stress.

    The expansion with the temperature is part of it (ADR 0108).
    """
    np, _ = modules()
    return float(np.max([_strain(d, part) for d in _steps(_field(fields, "stress"))])), None


def _strain(data: Read, part: Part) -> float:
    np, _ = modules()
    nodes = part.nodes(data)
    at = data.points[nodes]
    e, nu = (np.broadcast_to(_at(part.material, p, at), len(at))[:, None, None] for p in HOOKE)
    stress = data.values[nodes].reshape(-1, 3, 3)
    trace = np.trace(stress, axis1=1, axis2=2)
    strains = ((1 + nu) * stress - nu * trace[:, None, None] * np.eye(3)) / e
    if part.warmer is not None:
        expansion = _at(part.material, "thermal_expansion", at) * part.warmer(at, data.time or 0.0)
        strains = strains + expansion[:, None, None] * np.eye(3)
    if not np.all(np.isfinite(strains)):
        return math.nan
    return float(np.max(np.abs(np.linalg.eigvalsh(strains))))


def plastic_strain(fields: dict[str, FieldOf], part: Part) -> Found:
    """Return the largest equivalent plastic strain."""
    np, _ = modules()
    steps = _steps(_field(fields, "equivalent_plastic_strain"))
    return max(float(np.max(s.values[part.nodes(s)])) for s in steps), None


def von_mises(fields: dict[str, FieldOf], part: Part) -> Found:
    """Return the largest von Mises stress, and the yield strength."""
    np, _ = modules()
    limit = _given(part.material, "yield_strength")
    steps = _steps(_field(fields, "von_mises_stress"))
    return max(float(np.max(s.values[part.nodes(s)])) for s in steps), limit


def _steps(of: FieldOf) -> list[Read]:
    """Read a field at every time the run wrote; once for a steady run."""
    return [read(of, t) for t in _times(of.file)]


def _temperatures(fields: dict[str, FieldOf], part: Part, best: Callable[..., Any]) -> float:
    """Return the extreme temperature over every step the run wrote."""
    of = _field(fields, "temperature")
    steps = [read(of, t) for t in _times(of.file)]
    return float(best([float(best(s.values[part.nodes(s)].ravel())) for s in steps]))


def highest(fields: dict[str, FieldOf], part: Part) -> Found:
    """Return the highest temperature, and the highest the properties are valid at."""
    limit = _given(part.material, "highest_temperature")
    return _temperatures(fields, part, modules()[0].max), limit


def lowest(fields: dict[str, FieldOf], part: Part) -> Found:
    """Return the lowest temperature, and the lowest the properties are valid at."""
    limit = _given(part.material, "lowest_temperature")
    return _temperatures(fields, part, modules()[0].min), limit


def density_change(fields: dict[str, FieldOf], part: Part) -> Found:
    """Return the largest relative change of the density with the temperature."""
    np, _ = modules()
    assert part.warmer is not None, "checked with gravity only"
    above = part.warmer(
        np.array([_temperatures(fields, part, best) for best in (np.min, np.max)]), 0.0
    )
    return float(np.max(np.abs(above))) * abs(_given(part.material, "volumetric_expansion")), None


MEASURES: dict[str, Callable[[dict[str, FieldOf], Part], Found]] = {
    "small_displacement": displacement,
    "small_strain": strain,
    "small_plastic_strain": plastic_strain,
    "below_yield": von_mises,
    "below_highest_temperature": highest,
    "small_density_change": density_change,
    "above_lowest_temperature": lowest,
}


OF_THE_WHOLE_BODY = {"small_displacement"}
"""The assumptions that are about the body, not about one of its materials."""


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
        if block.get("gravity") is not None:
            warmer = _above(block["reference_temperature"])
        for check in entry.get("assumption_checks", []):
            if "input" in check and block.get(check["input"]) is None:
                continue  # of a part of the model the case does not use
            parts = _parts(directory, record, si, block, case["materials"], warmer)
            if check["name"] in OF_THE_WHOLE_BODY:
                parts = [Part({})]
            row = _worst([_evaluate(directory, record, part, check) for part in parts], check)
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

    def at(points: Any, t: float) -> Any:
        np, _ = modules()
        if computed is not None:
            return at_nodes(computed.file, computed.field, points) - reference
        if conversion is None:
            return np.full(len(points), float(given) - reference)
        found = conversion.scale * evaluate_array(conversion.tree, points, t)
        return np.broadcast_to(found + conversion.offset - reference, (len(points),))

    return at


def _above(reference: float) -> Warmer:
    """Return how far temperatures, not points, are above the reference."""

    def above(temperatures: Any, t: float) -> Any:
        del t  # the temperatures are those of a time already
        return temperatures - reference

    return above


def _parts(
    directory: Path,
    record: dict[str, Any],
    si: SICase,
    block: Block,
    materials: Block,
    warmer: Warmer,
) -> list[Part]:
    """Return each domain of a physics with its material; the whole mesh when it is the one."""
    domains = domains_of(block)

    def within(region: str) -> Callable[[Read], Any]:
        def nodes(data: Read) -> Any:
            np, _ = modules()
            blocks = region_of(directory, record, data, region).blocks
            return np.unique(np.concatenate([cells.ravel() for cells in blocks]))

        return nodes

    return [
        Part(
            _material(si, name, materials[name]),
            warmer,
            region if len(domains) > 1 else None,
            within(region) if len(domains) > 1 else lambda data: slice(None),
        )
        for region, name in domains.items()
    ]


def _worst(rows: list[Block], check: Block) -> Block:
    """Return the row of the domain nearest to its limit, or the first that has no answer."""

    def order(row: Block) -> tuple[int, float]:
        if row["status"] == "not_evaluated":
            return 1, 0.0
        gap = row["value"] - row["limit"] if check["bound"] == "at_most" else 0.0
        if check["bound"] != "at_most":
            gap = row["limit"] - row["value"]
        return (0 if row["status"] == "may_not_hold" else 2), -gap / (abs(row["limit"]) or 1.0)

    return min(rows, key=order)


def _evaluate(directory: Path, record: dict[str, Any], part: Part, check: Block) -> Block:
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
        value, limit = MEASURES[check["name"]](fields_of(directory, record), part)
        if not math.isfinite(value):
            raise NotEvaluated(f"the {check['measure']} is not a finite number")
    except NotEvaluated as err:
        return row | {"reason": f"{err}{part.named}"}
    except (QueryError, ReaderUnavailable) as err:
        return row | {"reason": err.issue.message}
    limit = check["limit"] if limit is None else limit
    below = check["bound"] == "at_most"
    holds = value <= limit if below else value >= limit
    unit = f" {check['unit']}" if check["unit"] else ""
    side = ("above", "up to") if below else ("below", "down to")
    reason = f"the {check['measure']}{part.named} is {value:.3g}{unit}, "
    reason += (
        f"within the limit of {limit:.3g}{unit}"
        if holds
        else f"{side[0]} the limit of {limit:.3g}{unit} the model holds {side[1]}: {check['means']}"
    )
    status = "holds" if holds else "may_not_hold"
    return row | {"status": status, "value": value, "limit": limit, "reason": reason}


register(
    ErrorCode(
        "assumption.small_density_change",
        "warning",
        "The density changes too much with the temperature for the Boussinesq approximation, "
        "which counts the change in the fluid's weight only.",
        "Check the temperatures, `reference_temperature` and `volumetric_expansion`. If they are "
        "right, the flow needs a compressible model, which omsys does not have yet.",
    ),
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
        "assumption.small_plastic_strain",
        "warning",
        "The plastic strain is larger than the small strains the model takes.",
        "Check the loads and their units. Where the body does yield that far, the result leaves "
        "out how its shape changes the forces.",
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
