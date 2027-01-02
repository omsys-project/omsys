"""Material properties that vary, as the core evaluates them (ADR 0110)."""

from pathlib import Path

import numpy as np
import pytest

from omsys.model.catalog import character_of
from omsys.model.expressions import (
    PROPERTY_VARIABLES,
    ExpressionError,
    evaluate,
    in_kelvin,
    parse_expression,
)
from omsys.model.validation import validate_case_text
from omsys.pipeline.interfaces import SICase
from omsys.pipeline.internal.fields import property_at

CASE = Path(__file__).parent / "model" / "cases" / "valid" / "property_forms.yaml"


@pytest.fixture
def case() -> SICase:
    return SICase.from_validation(validate_case_text(CASE.read_text("utf-8")))


def test_temperature_is_read_in_its_unit() -> None:
    formula = "sin(-T) + 2*T^2 + x + pi"
    tree = parse_expression(formula, PROPERTY_VARIABLES)
    for scale, offset, kelvin, unit in [(1.0, 273.15, 293.15, 20.0), (1.0, 0.0, 300.0, 300.0)]:
        rewritten = in_kelvin(tree, scale, offset)
        assert evaluate(rewritten, x=3.0, T=kelvin) == pytest.approx(evaluate(tree, x=3.0, T=unit))
    fahrenheit = in_kelvin(parse_expression("T", PROPERTY_VARIABLES), 5 / 9, 459.67 * 5 / 9)
    assert evaluate(fahrenheit, T=373.15) == pytest.approx(212.0)


def test_temperature_is_not_a_name_elsewhere() -> None:
    with pytest.raises(ExpressionError) as excinfo:
        parse_expression("1 + T")
    assert "T" not in excinfo.value.alternatives


def test_each_form_is_evaluated_at_points(case: SICase) -> None:
    points = np.array([[0.0, 0.0, 0.0], [1.0, 2.0, 0.0]])
    at = np.array([273.15, 500.0])
    assert property_at(case, "m", "conductivity", points, at) == pytest.approx([45.0, 40.0])
    middle = np.full(2, (273.15 + 500.0) / 2)
    assert property_at(case, "m", "conductivity", points, middle) == pytest.approx([42.5, 42.5])
    assert property_at(case, "m", "density", points) == pytest.approx([7800.0, 7900.0])
    heat = property_at(case, "m", "specific_heat", points, np.full(2, 273.15))
    assert heat == pytest.approx([460 + 16.0, 460 + 16.0 + 2.0])


def test_the_character_follows_the_properties(case: SICase) -> None:
    assert case.changing_properties("body") == ["conductivity", "specific_heat"]
    found = character_of("heat_transfer", "transient", case.changing_properties("body"))
    linear = character_of("heat_transfer", "transient")
    assert found is not None and linear is not None
    assert (found["linearity"], linear["linearity"]) == ("nonlinear", "linear")
    assert found["type"] == "parabolic"
