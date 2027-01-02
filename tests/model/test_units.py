"""Tests for units: dimension checks and conversion to SI (ADR 0013, ADR 0049)."""

import copy
import re
from pathlib import Path
from typing import Any

import pint
import pytest

from omsys.model import dimensions as dimensions_module
from omsys.model.case_text import parse_case_text
from omsys.model.dimensions import DIMENSIONS, Dimension
from omsys.model.material_files import read_material_files
from omsys.model.parameters import substitute
from omsys.model.units import (
    Conversion,
    UnitError,
    case_to_si,
    quantity_to_si,
    unit_to_si,
)

CASES = Path(__file__).parent / "cases"
VALID = [  # the cases of the kind `field`; others have a schema of their own
    p for p in sorted((CASES / "valid").iterdir()) if "dynamic_system" not in p.read_text("utf-8")
]


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = parse_case_text((CASES / "valid" / name).read_text("utf-8"))
    return data


# --- Single quantities ----------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "dimension", "si"),
    [
        (0.05, "length", 0.05),
        (2, "length", 2.0),
        ("2 mm", "length", 0.002),
        ("2mm", "length", 0.002),
        ("1e3 mm", "length", 1.0),
        ({"value": 1, "unit": "km"}, "length", 1000.0),
        ("45 W/(m*K)", "thermal_conductivity", 45.0),
        ("7.85 g/cm^3", "density", 7850.0),
        ("10 W/(m^2*K)", "heat_transfer_coefficient", 10.0),
        ("1 kW/m^3", "power_density", 1000.0),
        ("460 J/(kg*K)", "specific_heat_capacity", 460.0),
        ("-500 W/m^2", "heat_flux", -500.0),
    ],
)
def test_valid_quantities(value: Any, dimension: str, si: float) -> None:
    assert quantity_to_si(value, dimension) == pytest.approx(si)


def test_leading_slash_means_one_over(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(DIMENSIONS, "rate", Dimension("1 / [time]", "1/s"))
    assert quantity_to_si("5 /s", "rate") == pytest.approx(5.0)
    assert quantity_to_si("5 /min", "rate") == pytest.approx(5.0 / 60)
    assert quantity_to_si("5 s^-1", "rate") == pytest.approx(5.0)


@pytest.mark.parametrize(
    ("value", "dimension"),
    [
        ("45 W/m K", "thermal_conductivity"),  # reads as W*K/m
        ("2 m", "temperature"),
        ("100 degC", "length"),
        ("7850 kg", "density"),
        ({"value": 3, "unit": "s"}, "length"),
        ("20 W/m^2", "power_density"),
    ],
)
def test_wrong_dimension(value: Any, dimension: str) -> None:
    with pytest.raises(UnitError) as excinfo:
        quantity_to_si(value, dimension)
    assert excinfo.value.kind == "wrong_dimension"
    assert excinfo.value.expected == DIMENSIONS[dimension].si_unit


@pytest.mark.parametrize(
    "value",
    [
        "3 furlongz",
        "1 __import__('os')",
        "1 m; rm",
        {"value": 1, "unit": ""},
        "1 " + "m" * 80,
        # Chained or long powers: pint would evaluate them with unbounded integers.
        "1 m^9^9^9^9",
        "1 m**9**9**9",
        "1 m^(9^9)",
        "1 m^999",
        "1 m^1.5",
    ],
)
def test_unknown_unit(value: Any) -> None:
    with pytest.raises(UnitError) as excinfo:
        quantity_to_si(value, "length")
    assert excinfo.value.kind == "unknown_unit"


@pytest.mark.parametrize("value", [True, "metre", None, [1, "m"], {"value": "1", "unit": "m"}])
def test_not_a_quantity(value: Any) -> None:
    with pytest.raises(UnitError):
        quantity_to_si(value, "length")


# --- Temperature offsets --------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "si"),
    [
        (293.15, 293.15),  # a bare number is kelvin
        ("293.15 K", 293.15),
        ("20 degC", 293.15),
        ("20 °C", 293.15),
        ("68 degF", 293.15),
        ("-273.15 degC", 0.0),
        ({"value": 100, "unit": "degC"}, 373.15),
    ],
)
def test_absolute_temperature(value: Any, si: float) -> None:
    assert quantity_to_si(value, "temperature") == pytest.approx(si)


@pytest.mark.parametrize(
    ("value", "si"),
    [("5 K", 5.0), ("5 degC", 5.0), ("9 degF", 5.0), ("5 delta_degC", 5.0)],
)
def test_temperature_difference_has_no_offset(value: str, si: float) -> None:
    assert quantity_to_si(value, "temperature_difference") == pytest.approx(si)


def test_offset_unit_inside_a_compound_unit_is_a_difference() -> None:
    assert unit_to_si("W/(m*degC)", "thermal_conductivity") == Conversion(1.0)
    assert unit_to_si("W/(m^2*degC)", "heat_transfer_coefficient") == Conversion(1.0)
    assert unit_to_si("J/(kg*degF)", "specific_heat_capacity").scale == pytest.approx(1.8)


def test_affine_conversion_for_offset_units() -> None:
    celsius = unit_to_si("degC", "temperature")
    assert celsius == Conversion(1.0, 273.15)
    fahrenheit = unit_to_si("degF", "temperature")
    assert fahrenheit.scale == pytest.approx(5 / 9)
    assert fahrenheit.apply(32) == pytest.approx(273.15)


def test_difference_unit_for_an_absolute_temperature() -> None:
    with pytest.raises(UnitError) as excinfo:
        quantity_to_si("20 delta_degC", "temperature")
    assert excinfo.value.kind == "delta_for_absolute"


@pytest.mark.parametrize("value", ["-300 degC", "-1 K", -5, "-500 degF"])
def test_below_absolute_zero(value: Any) -> None:
    with pytest.raises(UnitError) as excinfo:
        quantity_to_si(value, "temperature")
    assert excinfo.value.kind == "below_absolute_zero"


# --- The dimension list ---------------------------------------------------------


@pytest.mark.parametrize("name", list(DIMENSIONS))
def test_si_unit_matches_dimension_with_factor_one(name: str) -> None:
    dimension = DIMENSIONS[name]
    ureg = pint.UnitRegistry()
    unit = ureg.parse_units(dimension.si_unit)
    assert unit.dimensionality == ureg.get_dimensionality(dimension.pint)
    assert ureg.Quantity(1.0, unit).to_base_units().magnitude == pytest.approx(1.0)


def test_only_temperature_is_absolute() -> None:
    absolute = {name for name, dim in dimensions_module.DIMENSIONS.items() if dim.absolute}
    assert absolute == {"temperature"}


# --- Whole case files -----------------------------------------------------------

_QUANTITY_TEXT = re.compile(r"^\s*[-+]?(\d|\.\d)")


def strings_outside_expressions(node: Any, key: str = "") -> list[str]:
    if isinstance(node, dict):
        return [
            s
            for k, v in node.items()
            if k != "expression"
            for s in strings_outside_expressions(v, k)
        ]
    if isinstance(node, list):
        return [s for v in node for s in strings_outside_expressions(v, key)]
    return [node] if isinstance(node, str) else []


def has_unit_key(node: Any) -> bool:
    if isinstance(node, dict):
        if "unit" in node and ("value" in node or "expression" in node):
            return True
        return any(has_unit_key(v) for v in node.values())
    if isinstance(node, list):
        return any(has_unit_key(v) for v in node)
    return False


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.name)
def test_every_valid_example_converts(path: Path) -> None:
    case = substitute(parse_case_text(path.read_text("utf-8"))).data  # placeholders resolved
    case = read_material_files(case, path.parent).data  # material files read
    original = copy.deepcopy(case)
    result = case_to_si(case)
    assert result.ok, result.issues
    assert result.issues == []  # no warnings outside strict mode
    assert case == original, "the input must not be modified"
    assert list(result.data) == list(case)
    # No quantity is left as text, and no unit survives.
    leftovers = [s for s in strings_outside_expressions(result.data) if _QUANTITY_TEXT.match(s)]
    assert leftovers == []
    assert not has_unit_key(result.data)


def test_allowed_powers() -> None:
    assert quantity_to_si("1 m^3/m^2", "length") == pytest.approx(1.0)
    assert quantity_to_si("1 kg*m**-3", "density") == pytest.approx(1.0)
    assert quantity_to_si("1 W/(m^2 * K)", "heat_transfer_coefficient") == pytest.approx(1.0)


def test_a_value_matching_no_quantity_form_is_an_error() -> None:
    # Data that is not schema-valid must not convert silently.
    case = load("unit_square.yaml")
    case["geometry"] = {"shape": "circle", "radius": 1}
    result = case_to_si(case)
    assert not result.ok
    assert [(i.pointer, i.kind) for i in result.issues] == [("/geometry", "not_schema_valid")]


def test_converted_values_in_a_case() -> None:
    data = case_to_si(load("unit_cube_with_regions.yaml")).data
    assert data["geometry"]["max"] == [1.0, 1.0, 1.0]
    assert data["mesh"]["size"] == pytest.approx(0.05)
    assert data["regions"]["mid_plane"]["select"]["plane"]["point"] == [0.5, 0, 0]
    bcs = data["physics"]["body"]["boundary_conditions"]
    assert bcs[1]["ambient"] == pytest.approx(293.15)
    assert data["materials"]["steel"]["conductivity"] == 45.0


def test_expressions_get_an_affine_conversion() -> None:
    result = case_to_si(load("expression_forms.yaml"))
    body = result.data["physics"]["body"]
    assert body["initial_temperature"] == {"expression": "20 + 5*x"}
    assert body["boundary_conditions"][0]["value"] == {"expression": "300 + 10*sin(2*pi*t/3600)"}
    by_pointer = {c.pointer: c for c in result.conversions if c.si_value is None}
    assert by_pointer["/physics/body/initial_temperature"].conversion == Conversion(1.0, 273.15)
    assert by_pointer["/physics/body/source"].conversion.scale == 1.0
    assert by_pointer["/physics/body/boundary_conditions/0/value"].conversion == Conversion(1.0)


def test_vector_components_take_the_dimension_of_their_property() -> None:
    result = case_to_si(load("elastic_plate.yaml"), strict=True)
    plate = result.data["physics"]["plate"]
    assert plate["body_force"] == {"y": pytest.approx(-77e3)}
    traction = plate["boundary_conditions"][2]["value"]
    assert traction["x"] == pytest.approx(1e7)
    by_pointer = {c.pointer: c for c in result.conversions}
    assert by_pointer["/physics/plate/boundary_conditions/2/value/y"].conversion == Conversion(1e6)
    assert by_pointer["/physics/plate/boundary_conditions/2/value/y"].dimension == "stress"
    assert result.data["materials"]["steel"]["youngs_modulus"] == pytest.approx(2.1e11)
    # A ratio needs no unit, so strict mode does not warn about a bare Poisson's ratio.
    warned = {issue.pointer for issue in result.issues}
    assert warned and all(p.startswith(("/geometry", "/mesh")) for p in warned)


def test_conversions_are_recorded_for_the_report() -> None:
    result = case_to_si(load("plate_step.yaml"))
    by_pointer = {c.pointer: c for c in result.conversions}
    record = by_pointer["/physics/body/initial_temperature"]
    assert record.original == "20 degC"
    assert record.si_value == pytest.approx(293.15)
    assert record.si_unit == "K"
    assert by_pointer["/materials/steel/specific_heat"].original == {
        "value": 460,
        "unit": "J/(kg*K)",
    }


def test_strict_mode_warns_about_bare_numbers() -> None:
    result = case_to_si(load("unit_square.yaml"), strict=True)
    assert result.ok
    warned = {issue.pointer for issue in result.issues}
    assert {i.kind for i in result.issues} == {"bare_number"}
    assert {i.severity for i in result.issues} == {"warning"}
    assert warned == {
        "/geometry/min/0",
        "/geometry/min/1",
        "/geometry/max/0",
        "/geometry/max/1",
        "/mesh/size",
        "/physics/body/boundary_conditions/0/value",
    }


def test_strict_mode_does_not_warn_about_quantities_with_units() -> None:
    result = case_to_si(load("plate_step.yaml"), strict=True)
    warned = {issue.pointer for issue in result.issues}
    assert "/mesh/size" not in warned
    assert "/materials/steel/conductivity" not in warned
    assert "/regions/left/select/plane/point/0" in warned


def test_errors_are_all_collected_with_pointers() -> None:
    case = load("plate_step.yaml")
    case["mesh"]["size"] = "2 kg"
    case["physics"]["body"]["initial_temperature"] = "-400 degC"
    case["physics"]["body"]["boundary_conditions"][1]["value"] = "0 W/m"
    case["materials"]["steel"]["conductivity"] = "45 furlongz"
    result = case_to_si(case)
    assert not result.ok
    assert {(i.pointer, i.kind) for i in result.issues} == {
        ("/mesh/size", "wrong_dimension"),
        ("/physics/body/initial_temperature", "below_absolute_zero"),
        ("/physics/body/boundary_conditions/1/value", "wrong_dimension"),
        ("/materials/steel/conductivity", "unknown_unit"),
    }
    assert all(i.severity == "error" for i in result.issues)


def test_expression_with_a_wrong_unit() -> None:
    case = load("expression_forms.yaml")
    case["physics"]["body"]["source"]["unit"] = "W/m^2"
    result = case_to_si(case)
    assert [(i.pointer, i.kind) for i in result.issues] == [
        ("/physics/body/source/unit", "wrong_dimension")
    ]


def test_material_property_typo_is_an_error() -> None:
    case = load("plate_step.yaml")
    case["materials"]["steel"]["conductivty"] = case["materials"]["steel"].pop("conductivity")
    result = case_to_si(case)
    (issue,) = result.issues
    assert (issue.pointer, issue.kind) == ("/materials/steel/conductivty", "unknown_property")
    assert "conductivity" in issue.message


def test_unused_material_is_an_error() -> None:
    case = load("plate_step.yaml")
    case["materials"]["copper"] = {"conductivity": 400}
    (issue,) = case_to_si(case).issues
    assert (issue.pointer, issue.kind) == ("/materials/copper", "unused_material")


def test_pointer_escapes_special_characters() -> None:
    case = load("plate_step.yaml")
    case["materials"]["a/b~c"] = {"conductivity": 1}
    (issue,) = case_to_si(case).issues
    assert issue.pointer == "/materials/a~1b~0c"
