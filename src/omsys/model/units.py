"""Units: dimension checks and conversion to SI with pint (ADR 0013, ADR 0049).

Backends only ever see SI values. This module converts every quantity in a case
file to SI, checks its dimension against the one the schema or the physics
catalog expects, and reports problems with a JSON pointer to the offending value.

A quantity is a number (already SI), a string such as ``"2 mm"``, or an object
``{value, unit}``. Expressions keep their formula; their unit becomes an affine
conversion ``SI = scale * result + offset``, recorded in ``conversions`` and applied
when they are evaluated (ADR 0051).
"""

import copy
import difflib
import math
import re
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal

import pint

from omsys.model.catalog import CATALOG_KEY, catalog_entries
from omsys.model.dimensions import ANY, DIMENSIONS, OF_THE_UNKNOWN
from omsys.model.domains import domains_of
from omsys.model.pointers import escape
from omsys.model.schema import case_validator, load_schema

IssueKind = Literal[
    "unknown_unit",
    "wrong_dimension",
    "delta_for_absolute",
    "below_absolute_zero",
    "not_finite",
    "unknown_property",
    "unused_material",
    "bare_number",
    "not_schema_valid",
    "offset_unit",
]

_NUMBER_AND_UNIT = re.compile(
    r"^\s*(?P<number>[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*(?P<unit>\S.*?)\s*$"
)
_UNIT_CHARACTERS = re.compile(r"^[A-Za-z0-9_°µμΩ*/^().\s+\-]{1,64}$")
_POWER = re.compile(r"\^|\*\*")
_SHORT_EXPONENT = re.compile(r"\s*[-+]?\d{1,2}(?!\s*(?:\^|\*\*|\d|\.))")
"""An exponent must be one short integer: pint evaluates chained powers such as
``m^9^9^9`` with Python integers, which would take unbounded time (ADR 0028)."""
_QUANTITY_REF = "#/$defs/quantity"
_EXPRESSION_REF = "#/$defs/expression"
_WEAK_FORM_REF = "#/$defs/weak_form"
_VECTOR_REFS = ("#/$defs/vector_field", "#/$defs/gravity")


class UnitError(ValueError):
    """A quantity or unit that cannot be converted to the expected dimension."""

    def __init__(
        self, kind: IssueKind, message: str, expected: str | None = None, found: str | None = None
    ) -> None:
        """Create the error; ``kind`` is stable, ``message`` is for people."""
        super().__init__(message)
        self.kind: IssueKind = kind
        self.expected = expected
        self.found = found


@dataclass(frozen=True)
class Conversion:
    """An affine conversion to SI: ``si = scale * value + offset``."""

    scale: float
    offset: float = 0.0

    def apply(self, value: float) -> float:
        """Convert a value in the original unit to SI."""
        return self.scale * value + self.offset


@dataclass(frozen=True)
class UnitIssue:
    """A problem found while converting a case to SI."""

    kind: IssueKind
    severity: Literal["error", "warning"]
    pointer: str
    """JSON pointer (RFC 6901) to the value in the case file."""
    message: str
    expected: str | None = None
    found: str | None = None
    alternatives: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConvertedValue:
    """A record of one conversion, for the run record and report (ADR 0039)."""

    pointer: str
    dimension: str
    original: Any
    si_value: float | None
    """The SI value, or None for an expression (see ``conversion``)."""
    si_unit: str
    conversion: Conversion


@dataclass
class SIResult:
    """A case converted to SI, with the issues found and every conversion made."""

    data: Any
    issues: list[UnitIssue] = field(default_factory=list)
    conversions: list[ConvertedValue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when there are no errors; warnings are allowed."""
        return not any(issue.severity == "error" for issue in self.issues)


@cache
def _registry() -> pint.UnitRegistry:
    # A private registry: case files can never define units or change settings.
    return pint.UnitRegistry()


def _dimension(name: str) -> Any:
    return _registry().get_dimensionality(DIMENSIONS[name].pint)


def _parse(unit: str, expected: str | None) -> Any:
    """Return pint's unit for ``unit``, or raise UnitError."""
    text = unit.strip()
    if text.startswith("/"):
        text = "1" + text  # "/s" means "1/s" (ADR 0046)
    if not _UNIT_CHARACTERS.match(text) or any(
        not _SHORT_EXPONENT.match(text, power.end()) for power in _POWER.finditer(text)
    ):
        raise UnitError("unknown_unit", f"{unit!r} is not a unit", expected, unit)
    try:
        return _registry().parse_units(text)
    except Exception as exc:  # pint raises several types, including AssertionError
        raise UnitError("unknown_unit", f"unknown unit {unit!r}", expected, unit) from exc


def dimensionality(name: str) -> Any:
    """Return the dimension of a name in ``DIMENSIONS``, to calculate with (ADR 0129)."""
    return _dimension(name)


def any_to_si(value: Any) -> tuple[float, Conversion, str, Any]:
    """Convert a quantity of whatever dimension its own unit has (ADR 0129).

    Return its SI value, the conversion, the SI unit and the dimension. A number without a
    unit has no dimension. A unit with an offset, such as degC, is refused: nothing says
    whether a temperature or a difference is meant.
    """
    number, unit = _split(value)
    parsed = _parse(unit or "dimensionless", None)
    one = _registry().Quantity(1.0, parsed)
    if not one._is_multiplicative:
        raise UnitError(
            "offset_unit",
            f"{unit!r} may be a temperature or a difference of two; give it in K",
            "K",
            unit,
        )
    base = one.to_base_units()
    conversion = Conversion(float(base.magnitude))
    si = conversion.apply(number)
    if not math.isfinite(si):
        raise UnitError(
            "not_finite", f"{value!r} is not a finite number in SI", "a finite number", str(value)
        )
    written = f"{base.units:~C}".replace("**", "^") or "1"
    return si, conversion, written, parsed.dimensionality


def unit_to_si(unit: str, dimension: str) -> Conversion:
    """Return the conversion from ``unit`` to SI for a quantity of ``dimension``.

    Raises UnitError if the unit is unknown or has the wrong dimension.
    """
    expected = DIMENSIONS[dimension]
    ureg = _registry()
    parsed = _parse(unit, expected.si_unit)
    if parsed.dimensionality != _dimension(dimension):
        raise UnitError(
            "wrong_dimension",
            f"{unit!r} is not a unit of {dimension.replace('_', ' ')} (expected e.g. "
            f"{expected.si_unit!r})",
            expected.si_unit,
            str(parsed.dimensionality),
        )

    one = ureg.Quantity(1.0, parsed)
    # pint has no public test for offset units; the tests cover this attribute.
    if not one._is_multiplicative:  # degC, degF: a unit with an offset
        if expected.absolute:
            offset = float(ureg.Quantity(0.0, parsed).to_base_units().magnitude)
            scale = float(one.to_base_units().magnitude) - offset
            return Conversion(scale, offset)
        delta = ureg.parse_units(f"delta_{parsed}")
        return Conversion(float(ureg.Quantity(1.0, delta).to_base_units().magnitude))

    if expected.absolute and "delta_" in str(parsed):
        raise UnitError(
            "delta_for_absolute",
            f"{unit!r} is a temperature difference; an absolute temperature needs K, degC or degF",
            expected.si_unit,
            unit,
        )
    return Conversion(float(one.to_base_units().magnitude))


def _split(value: Any) -> tuple[float, str | None]:
    """Return the number and unit of a quantity; unit None for a bare number (SI)."""
    if isinstance(value, bool):
        raise UnitError("unknown_unit", f"{value!r} is not a quantity")
    if isinstance(value, int | float):
        return float(value), None
    if isinstance(value, dict) and set(value) == {"value", "unit"}:
        number, unit = value["value"], value["unit"]
        if (
            isinstance(number, int | float)
            and not isinstance(number, bool)
            and isinstance(unit, str)
        ):
            return float(number), unit
    if isinstance(value, str) and (match := _NUMBER_AND_UNIT.match(value)):
        return float(match["number"]), match["unit"]
    raise UnitError("unknown_unit", f"{value!r} is not a quantity")


def quantity_to_si(value: Any, dimension: str) -> float:
    """Convert one quantity to an SI number, checking its dimension.

    A bare number is already SI. Raises UnitError for unknown units, a wrong
    dimension, an absolute temperature below absolute zero, or a value too large for
    a float.
    """
    return _convert(value, dimension)[0]


def converted(value: Any, dimension: str) -> tuple[float, Conversion, bool]:
    """Return a quantity's SI value, its conversion and whether it had a unit (ADR 0130)."""
    return _convert(value, dimension)


def _convert(value: Any, dimension: str) -> tuple[float, Conversion, bool]:
    """Return the SI value of a quantity, its conversion, and whether it had a unit."""
    number, unit = _split(value)
    conversion = Conversion(1.0) if unit is None else unit_to_si(unit, dimension)
    si = conversion.apply(number)
    if not math.isfinite(si):
        raise UnitError(
            "not_finite", f"{value!r} is not a finite number in SI", "a finite number", str(value)
        )
    if DIMENSIONS[dimension].absolute and si < 0:
        raise UnitError(
            "below_absolute_zero",
            f"{value!r} is below absolute zero ({si:g} K)",
            "a temperature of at least 0 K",
            str(value),
        )
    return si, conversion, unit is not None


# --- Whole case files ----------------------------------------------------------


class _Converter:
    def __init__(self, strict: bool, schema: dict[str, Any]) -> None:
        self.strict = strict
        self.defs: dict[str, Any] = schema["$defs"]
        self.issues: list[UnitIssue] = []
        self.conversions: list[ConvertedValue] = []
        self.unknown = ""
        """The dimension of the unknown of the weak form being converted."""

    def error(self, pointer: str, err: UnitError) -> None:
        self.issues.append(UnitIssue(err.kind, "error", pointer, str(err), err.expected, err.found))

    def coefficient(self, value: Any, pointer: str) -> Any:
        """Convert a coefficient of a weak form, which has the dimension of its own unit."""
        try:
            si, conversion, unit, _ = any_to_si(value)
        except UnitError as err:
            self.error(pointer, err)
            return value
        self.conversions.append(ConvertedValue(pointer, ANY, value, si, unit, conversion))
        return si

    def quantity(self, value: Any, dimension: str, pointer: str) -> Any:
        if dimension == ANY:
            return self.coefficient(value, pointer)
        try:
            si, conversion, has_unit = _convert(value, dimension)
        except UnitError as err:
            self.error(pointer, err)
            return value
        if not has_unit and self.strict and dimension != "dimensionless":
            self.issues.append(
                UnitIssue(
                    "bare_number",
                    "warning",
                    pointer,
                    f"plain number {value!r} read as {DIMENSIONS[dimension].si_unit}; "
                    "give a unit to make it explicit",
                    DIMENSIONS[dimension].si_unit,
                    None,
                )
            )
        si_unit = DIMENSIONS[dimension].si_unit
        self.conversions.append(ConvertedValue(pointer, dimension, value, si, si_unit, conversion))
        return si

    def expression(self, value: dict[str, Any], dimension: str, pointer: str) -> Any:
        unit = value.get("unit")
        if unit is None:
            conversion = Conversion(1.0)
            if self.strict and dimension != "dimensionless":
                self.issues.append(
                    UnitIssue(
                        "bare_number",
                        "warning",
                        pointer,
                        f"expression without a unit read as {DIMENSIONS[dimension].si_unit}",
                        DIMENSIONS[dimension].si_unit,
                        None,
                    )
                )
        else:
            try:
                conversion = unit_to_si(unit, dimension)
            except UnitError as err:
                self.error(pointer + "/unit", err)
                return value
        si_unit = DIMENSIONS[dimension].si_unit
        self.conversions.append(
            ConvertedValue(pointer, dimension, value, None, si_unit, conversion)
        )
        # The formula is kept as written; its conversion to SI is in `conversions`.
        return {k: v for k, v in value.items() if k in ("expression", "temperature_unit")}

    def material_property(self, value: Any, dimension: str, pointer: str) -> Any:
        """Convert a property: a constant, a formula, or a table against temperature."""
        if not isinstance(value, dict) or "value" in value:
            return self.quantity(value, dimension, pointer)
        if "table" in value:
            columns = ("temperature", dimension)
            return {
                "table": [
                    [
                        self.quantity(cell, columns[j], f"{pointer}/table/{i}/{j}")
                        for j, cell in enumerate(row)
                    ]
                    for i, row in enumerate(value["table"])
                ]
            }
        if "temperature_unit" in value:
            try:
                unit_to_si(value["temperature_unit"], "temperature")
            except UnitError as err:
                self.error(f"{pointer}/temperature_unit", err)
        return self.expression(value, dimension, pointer)

    def walk(self, value: Any, node: dict[str, Any], pointer: str, dimension: str | None) -> Any:
        dimension = node.get("x-omsys-dimension", dimension)
        ref = node.get("$ref")
        if ref is not None:
            node = self.defs[ref.removeprefix("#/$defs/")]
            if ref == _WEAK_FORM_REF:
                self.unknown = value["quantity"]
        dimension = node.get("x-omsys-dimension", dimension)
        if dimension == OF_THE_UNKNOWN:
            dimension = self.unknown
        if ref in (_QUANTITY_REF, _EXPRESSION_REF):
            if dimension is None:
                raise AssertionError(f"schema gives no dimension for {pointer}")
            if ref == _QUANTITY_REF:
                return self.quantity(value, dimension, pointer)
            return self.expression(value, dimension, pointer)
        if "oneOf" in node:
            for branch in node["oneOf"]:
                if case_validator().evolve(schema=branch).is_valid(value):
                    return self.walk(value, branch, pointer, dimension)
            # The case is not schema-valid here. Never skip a value silently: schema
            # validation reports the details, and conversion fails.
            self.error(
                pointer,
                UnitError("not_schema_valid", "value does not match the schema; validate first"),
            )
            return value
        if isinstance(value, dict):
            properties: dict[str, Any] = node.get("properties", {})
            extra = node.get("additionalProperties")
            out = {}
            for key, item in value.items():
                child = properties.get(key, extra if isinstance(extra, dict) else None)
                path = f"{pointer}/{escape(key)}"
                # A vector's components take the dimension its property names; nothing
                # else inherits one, so a quantity missing its dimension is caught.
                inherited = dimension if ref in _VECTOR_REFS else None
                out[key] = item if child is None else self.walk(item, child, path, inherited)
            return out
        if isinstance(value, list) and isinstance(node.get("items"), dict):
            items = node["items"]
            return [self.walk(v, items, f"{pointer}/{i}", dimension) for i, v in enumerate(value)]
        return value

    def materials(self, case: dict[str, Any]) -> dict[str, Any]:
        """Convert material properties, with dimensions from the physics using each one."""
        entries = catalog_entries()
        dimensions: dict[str, dict[str, str]] = {}
        for block in case.get("physics", {}).values():
            entry = entries.get(block.get("type"))
            if entry is None:
                continue
            for material in domains_of(block).values():
                props = dimensions.setdefault(material, {})
                for prop in entry[CATALOG_KEY]["material_properties"]:
                    props[prop["name"]] = prop["dimension"]

        out: dict[str, Any] = {}
        for name, properties in case.get("materials", {}).items():
            pointer = f"/materials/{escape(name)}"
            if name not in dimensions:
                self.error(
                    pointer,
                    UnitError("unused_material", f"material {name!r} is not used by any physics"),
                )
                out[name] = properties
                continue
            converted = {}
            for prop, value in properties.items():
                path = f"{pointer}/{escape(prop)}"
                if prop not in dimensions[name]:
                    known = sorted(dimensions[name])
                    close = tuple(difflib.get_close_matches(prop, known, n=3))
                    self.issues.append(
                        UnitIssue(
                            "unknown_property",
                            "error",
                            path,
                            f"no physics using {name!r} has a property {prop!r}; "
                            f"known: {', '.join(known)}",
                            None,
                            prop,
                            close or tuple(known),
                        )
                    )
                    converted[prop] = value
                else:
                    converted[prop] = self.material_property(value, dimensions[name][prop], path)
            out[name] = converted
        return out


def case_to_si(case: dict[str, Any], *, strict: bool = False) -> SIResult:
    """Convert every quantity in a schema-valid case to SI.

    Returns the converted data, every issue found (errors and, in strict mode,
    warnings for numbers and expressions without a unit) and a record of each
    conversion. The input is not modified. Quantities become numbers; expressions
    keep only their formula, and their conversion is the record in ``conversions``
    with ``si_value`` None. The data is a valid case file whose numbers are SI; the
    formulas are not, until their conversion is applied (ADR 0051).
    """
    schema = load_schema()
    converter = _Converter(strict, schema)
    case = copy.deepcopy(case)  # the result shares nothing with the input
    without_materials = {k: v for k, v in case.items() if k != "materials"}
    data = converter.walk(without_materials, schema, "", None)
    if "materials" in case:
        data["materials"] = converter.materials(case)
        data = {key: data[key] for key in case}  # keep the original key order
    return SIResult(data, converter.issues, converter.conversions)
