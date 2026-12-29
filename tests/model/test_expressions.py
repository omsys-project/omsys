"""Tests for the expression parser and tree (ADR 0047, ADR 0056)."""

import math
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from omsys.model.case_text import parse_case_text
from omsys.model.expressions import (
    FUNCTIONS,
    MAX_DEPTH,
    MAX_HEIGHT,
    BinaryNode,
    CallNode,
    ExpressionError,
    ExpressionNode,
    NegateNode,
    NumberNode,
    VariableNode,
    evaluate,
    parse_expression,
    variables_of,
)
from omsys.model.validation import validate_case
from omsys.pipeline.interfaces import ExpressionConversion

CASES = Path(__file__).parent / "cases"
TREE = TypeAdapter(ExpressionNode)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1 + 2 * 3", 7.0),
        ("(1 + 2) * 3", 9.0),
        ("2 ^ 3 ^ 2", 512.0),  # right-associative
        ("-2 ^ 2", -4.0),  # ^ binds tighter than unary minus
        ("2 ^ -1", 0.5),
        ("8 / 4 / 2", 1.0),  # left-associative
        ("10 - 4 - 3", 3.0),
        ("+3", 3.0),
        ("--3", 3.0),
        ("1e3 * 2.5E-1", 250.0),
        (".5 + 5.", 5.5),
        ("pi", math.pi),
        ("sqrt(abs(-16))", 4.0),
        ("exp(log(3))", 3.0),
        ("  2*x + y\t- z ", 2 * 1.5 + 2.0 - 3.0),
    ],
)
def test_parse_and_evaluate(text: str, expected: float) -> None:
    assert evaluate(parse_expression(text), x=1.5, y=2.0, z=3.0) == pytest.approx(expected)


def test_every_function() -> None:
    for name in FUNCTIONS:
        tree = parse_expression(f"{name}(0.5)")
        assert tree == CallNode(function=name, argument=NumberNode(value=0.5))  # type: ignore[arg-type]
        value = math.fabs(0.5) if name == "abs" else getattr(math, name)(0.5)
        assert evaluate(tree) == pytest.approx(value)


def test_tree_shape() -> None:
    assert parse_expression("-x*2") == BinaryNode(
        op="*", left=NegateNode(operand=VariableNode(name="x")), right=NumberNode(value=2.0)
    )


@pytest.mark.parametrize(
    ("text", "code", "column", "found"),
    [
        ("", "expression.syntax_error", 1, None),
        ("   ", "expression.syntax_error", 1, None),
        ("2*(x + 1", "expression.syntax_error", 9, None),
        ("x +", "expression.syntax_error", 4, None),
        ("2 x", "expression.syntax_error", 3, "x"),
        ("x)", "expression.syntax_error", 2, ")"),
        ("()", "expression.syntax_error", 2, ")"),
        ("sin", "expression.syntax_error", 1, "sin"),
        ("1e999", "expression.syntax_error", 1, "1e999"),
        ("os + x", "expression.unknown_name", 1, "os"),
        ("T0 * x", "expression.unknown_name", 1, "T0"),
        ("__import__", "expression.unknown_name", 1, "__import__"),
        ("max(x)", "expression.unknown_function", 1, "max"),
        ("log10(x)", "expression.unknown_function", 1, "log10"),
        ("x.real", "expression.syntax_error", 2, "."),
        ("x ** 2", "expression.syntax_error", 4, "*"),
    ],
)
def test_errors(text: str, code: str, column: int, found: str | None) -> None:
    with pytest.raises(ExpressionError) as failed:
        parse_expression(text)
    assert (failed.value.code, failed.value.column, failed.value.found) == (code, column, found)


def test_limits() -> None:
    deep = "(" * (MAX_DEPTH + 1) + "1" + ")" * (MAX_DEPTH + 1)
    with pytest.raises(ExpressionError, match="nested") as failed:
        parse_expression(deep)
    assert failed.value.code == "expression.too_complex"
    with pytest.raises(ExpressionError) as failed:
        parse_expression("x+" * 1500 + "x")
    assert failed.value.code == "expression.too_complex"
    parse_expression("(" * MAX_DEPTH + "1" + ")" * MAX_DEPTH)
    parse_expression("-" * MAX_DEPTH + "1")


def test_the_tallest_tree_accepted_survives_the_messages_between_processes() -> None:
    # A sum nests to the left: 400 terms used to pass here and crash the run.
    longest = "+".join(["x"] * (MAX_HEIGHT + 1))
    with pytest.raises(ExpressionError, match="group a long sum") as failed:
        parse_expression(longest + "+x")
    assert failed.value.code == "expression.too_complex"
    entry = ExpressionConversion(
        dimension="length", scale=1.0, formula=longest, tree=parse_expression(longest)
    )
    assert ExpressionConversion.from_json(entry.to_json()) == entry
    grouped = "+".join(["(" + "+".join(["x"] * 100) + ")"] * 5)
    parse_expression(grouped)


@pytest.mark.parametrize("text", ["sqrt(-1)", "1/0", "(-1)^0.5", "abs((-1)^0.5)", "10^400"])
def test_a_formula_without_a_real_value_raises(text: str) -> None:
    with pytest.raises((ValueError, ArithmeticError)):
        evaluate(parse_expression(text))


def test_tree_round_trips_through_json() -> None:
    tree = parse_expression("2*pi^2*sin(pi*x)*cos(pi*y) - exp(-t/60)")
    assert TREE.validate_json(TREE.dump_json(tree)) == tree
    data = TREE.dump_python(tree, mode="json")
    assert data["kind"] == "binary"


def test_variables() -> None:
    tree = parse_expression("1 + sin(pi*x)*cos(pi*y)")
    assert variables_of(tree) == {"x", "y"}


def test_every_expression_in_the_examples_parses() -> None:
    seen = 0
    for path in sorted((CASES / "valid").iterdir()):
        result = validate_case(parse_case_text(path.read_text("utf-8")), directory=path.parent)
        assert result.ok, (path.name, result.issues)
        expressions = [c for c in result.conversions if c.si_value is None]
        assert set(result.expressions) == {c.pointer for c in expressions}
        seen += len(expressions)
    assert seen >= 9


def test_manufactured_solution_values() -> None:
    case = parse_case_text((CASES / "valid" / "manufactured_solution.yaml").read_text("utf-8"))
    result = validate_case(case)
    source = result.expressions["/physics/conduction/source"]
    assert evaluate(source, x=0.25, y=0.0) == pytest.approx(
        2 * math.pi**2 * math.sin(math.pi * 0.25)
    )
