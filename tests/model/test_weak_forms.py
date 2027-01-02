"""Tests for weak forms: what omsys finds in the integrands (ADR 0129)."""

import math
from typing import Any

import pytest

from omsys.model.expressions import ExpressionError
from omsys.model.validation import validate_case
from omsys.model.weak_forms import is_linear, names_in, parse_integrand
from omsys.pipeline.interfaces import SICase
from omsys.pipeline.internal.solver_choices import choose


def block(*integrals: str, **more: Any) -> dict[str, Any]:
    return {
        "type": "weak_form",
        "region": "domain",
        "quantity": "temperature",
        "coefficients": {"k": "45 W/(m*K)", "h": "10 mW/(mm^2*K)", "T0": "300 K"},
        "integrals": [
            {"over": "domain" if n == 0 else "xmax", "integrand": text}
            for n, text in enumerate(integrals)
        ],
        "boundary_conditions": [{"boundary": "xmin", "type": "value", "value": "20 degC"}],
    } | more


def case(body: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {
        "schema": "omsys/v0.1",
        "problem": {"kind": "field"},
        "geometry": {"shape": "rectangle", "min": [0, 0], "max": [1, 1]},
        "mesh": {"generator": "gmsh", "size": 0.1},
        "physics": {"body": body},
    } | more


CONDUCTION = "k*dot(grad(u), grad(v))"


@pytest.mark.parametrize(
    ("integrand", "linear"),
    [
        (CONDUCTION, True),
        (CONDUCTION + " + h*(u - T0)/1*v*x^0/(x/x^2)", True),
        ("k*(1 + u/T0)*dot(grad(u), grad(v))", False),
        ("k*T0/u*dot(grad(u), grad(v))", False),
        ("k*exp(u/T0)*dot(grad(u), grad(v))", False),
        ("k*sqrt(1 + dot(grad(u), grad(u))*(x/T0)^2)*dot(grad(u), grad(v))", False),
        ("k*u^1/u^0*dot(grad(u), grad(v))/T0", False),
        ("k*(x/x)^2*dot(grad(u), grad(v))", True),
    ],
)
def test_linearity_is_read_from_the_form(integrand: str, linear: bool) -> None:
    assert is_linear(block(integrand)) is linear


def test_the_character_and_the_solver_follow_the_form() -> None:
    for radiates in (False, True):
        edge = "h*(u - T0)*v" if not radiates else "h*(u^2 - T0^2)/T0*v"
        si = SICase.from_validation(validate_case(case(block(CONDUCTION, edge))))
        character = si.character("body")
        assert character is not None
        assert character["linearity"] == ("nonlinear" if radiates else "linear")
        assert character["type"] == "unclassified"
        assert choose(si).linear_method == "direct"


def test_coefficients_become_si_with_the_unit_they_have() -> None:
    result = validate_case(case(block(CONDUCTION, "h*(u - T0)*v")))
    assert result.si is not None
    given = result.si["physics"]["body"]["coefficients"]
    assert math.isclose(given["h"], 10_000.0)
    found = {c.pointer.rsplit("/", 1)[-1]: c.si_unit for c in result.conversions}
    assert found["h"] == "kg/K/s^3"
    assert found["T0"] == "K"
    assert found["value"] == "K"


def test_the_unknown_gives_the_conditions_their_unit() -> None:
    body = block(CONDUCTION, quantity="velocity")
    del body["coefficients"]["h"], body["coefficients"]["T0"]
    (issue,) = validate_case(case(body)).issues
    assert (issue.code, issue.expected) == ("units.wrong_dimension", "m/s")


def test_form_names_and_normals() -> None:
    node = parse_integrand("h*dot(n, grad(u))*v", ["h"], boundary=True)
    assert names_in(node) == {"h", "n", "u", "v"}
    with pytest.raises(ExpressionError, match="no name 'n'"):
        parse_integrand("h*dot(n, grad(u))*v", ["h"], boundary=False)


@pytest.mark.parametrize("text", ["dot(u)", "vector(1)", "grad(u, v)", "sin(x, y)"])
def test_functions_take_their_number_of_arguments(text: str) -> None:
    with pytest.raises(ExpressionError, match="argument"):
        parse_integrand(text, [], boundary=False)


def test_a_form_cannot_be_coupled() -> None:
    other = block(CONDUCTION + " + 0*h*(u - T0)*v/x", region="other")
    coupled = case(
        block(CONDUCTION + " + 0*h*(u - T0)*v/x"),
        coupling={
            "contact": {
                "between": ["body", "more"],
                "interface": "xmax",
                "exchange": [{"field": "temperature", "from": "body"}],
                "strength": "one_way",
            }
        },
    )
    coupled["physics"]["more"] = other
    codes = {i.code for i in validate_case(coupled).issues if i.severity == "error"}
    assert "coupling.unsupported_field" in codes
