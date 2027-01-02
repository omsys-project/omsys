"""Weak forms as data: parsed into a tree and checked, never run as code (ADR 0129).

An integrand uses the grammar of expressions (:mod:`omsys.model.expressions`) with the
unknown ``u``, the test function ``v``, ``grad``, ``dot``, ``vector(a, b[, c])``, on a
boundary its outward normal ``n``, and the coefficients the case names. The check finds
what each part is: a scalar or a vector, its physical dimension, and how ``u`` and ``v``
stand in it. A form that adds a length to a temperature is refused before anything runs.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from omsys.model.errors import Issue
from omsys.model.expressions import (
    CONSTANTS,
    FUNCTIONS,
    MAX_LENGTH,
    ExpressionError,
    Operator,
    _Parser,
    evaluate_constant,
)
from omsys.model.units import any_to_si, dimensionality

COORDINATES = ("x", "y", "z")
UNKNOWN, TEST, NORMAL = "u", "v", "n"
VECTOR_FUNCTIONS = ("grad", "dot", "vector")
RESERVED = frozenset(
    (*COORDINATES, UNKNOWN, TEST, NORMAL, "t", *CONSTANTS, *FUNCTIONS, *VECTOR_FUNCTIONS)
)
"""The names a coefficient cannot have."""

_TOKEN = re.compile(
    r"\s*(?:(?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)|(?P<name>[A-Za-z_]\w*)|(?P<op>[-+*/^(),]))"
)


@dataclass(frozen=True)
class FormNode:
    """A node of an integrand: a number, a name, an operation or a function of its parts."""

    op: str
    """``number``, ``name``, ``negate``, an operator, or the name of a function."""
    parts: tuple[FormNode, ...] = ()
    value: float = 0.0
    name: str = ""


class FormParser(_Parser):
    """The parser of expressions, with the names of a form and functions of several parts."""

    pattern = _TOKEN
    functions: tuple[str, ...] = (*FUNCTIONS, *VECTOR_FUNCTIONS)

    def number(self, value: float) -> Any:
        """Make the node of a number."""
        return FormNode("number", value=value)

    def negate(self, operand: Any) -> Any:
        """Make the node of a part with the other sign."""
        return self.grown(FormNode("negate", (operand,)), operand)  # type: ignore[arg-type]

    def binary(self, op: Operator, left: Any, right: Any) -> Any:
        """Make the node of an operation."""
        return self.grown(FormNode(op, (left, right)), left, right)  # type: ignore[arg-type]

    def name(self) -> Any:
        """Read a name, or a function with its parts."""
        token = self.take()
        if self.token.text == "(":
            if token.text not in self.functions:
                raise ExpressionError(
                    "expression.unknown_function",
                    f"no function {token.text!r}",
                    token.column,
                    found=token.text,
                    alternatives=self.functions,
                )
            self.take()
            parts = [self.nested(self.expression)]
            while self.token.text == ",":
                self.take()
                parts.append(self.nested(self.expression))
            self.expect(")")
            counts = {"dot": (2,), "vector": (2, 3)}.get(token.text, (1,))
            if len(parts) not in counts:
                raise ExpressionError(
                    "expression.syntax_error",
                    f"{token.text!r} takes {' or '.join(map(str, counts))} argument(s), "
                    f"found {len(parts)}",
                    token.column,
                    found=str(len(parts)),
                )
            return self.grown(FormNode(token.text, tuple(parts)), *parts)  # type: ignore[arg-type]
        if token.text in self.variables or token.text in CONSTANTS:
            return FormNode("name", name=token.text)
        raise ExpressionError(
            "expression.unknown_name",
            f"no name {token.text!r}",
            token.column,
            found=token.text,
            alternatives=(*self.variables, *CONSTANTS),
        )


def parse_integrand(text: str, coefficients: Sequence[str], *, boundary: bool) -> FormNode:
    """Parse an integrand; :class:`ExpressionError` if it is not in the grammar."""
    if len(text) > MAX_LENGTH:
        raise ExpressionError(
            "expression.too_complex", f"longer than {MAX_LENGTH} characters", MAX_LENGTH + 1
        )
    names = (UNKNOWN, TEST, *COORDINATES, *((NORMAL,) if boundary else ()), *coefficients)
    tree: FormNode = FormParser(text, names).parse()  # type: ignore[assignment]
    return tree


def names_in(node: FormNode) -> set[str]:
    """Return every name an integrand uses."""
    return {node.name} - {""} | {name for part in node.parts for name in names_in(part)}


# --- what a form means ---------------------------------------------------------------------


class FormError(ValueError):
    """An integrand that parses and means nothing; ``code`` is a registered error code."""

    def __init__(
        self, code: str, message: str, expected: str | None = None, found: str | None = None
    ) -> None:
        """Create the error; ``message`` is for people."""
        super().__init__(message)
        self.code, self.expected, self.found = code, expected, found


@dataclass(frozen=True)
class Meaning:
    """What a part of an integrand is."""

    dimension: Any
    """Its physical dimension, which can be multiplied, divided and raised to a power."""
    vector: bool = False
    size: int | None = None
    """How many components a vector has, where the form says it: those of ``vector(...)``."""
    unknown: Literal[0, 1, 2] = 0
    """0 without ``u``, 1 where it is linear in it, up to a part without it, 2 otherwise."""
    level: bool = False
    """Whether it can change when a constant is added to a ``u`` that is the same everywhere."""
    flat: bool = False
    """Whether it is zero for a ``u`` that is the same everywhere, as ``grad(u)`` is."""
    test: Literal[0, 1] = 0
    """1 where every part has ``v`` once, 0 where none has it."""


def meaning(
    node: FormNode,
    dimensions: Mapping[str, Any],
    one: Any,
    length: Any,
    space: int | None = None,
    *,
    roles: bool = True,
) -> Meaning:
    """Return what an integrand is; :class:`FormError` when its parts do not fit together.

    ``dimensions`` has that of each name; ``one`` and ``length`` are those of a number and a
    length. ``space`` is how many components a gradient has, where that is known. Without
    ``roles``, ``u``, ``v`` and ``n`` are names like any other, as in a dynamic system.
    """

    def walk(n: FormNode) -> Meaning:
        if n.op == "number":
            return Meaning(one)
        if n.op == "name":
            if n.name in CONSTANTS:
                return Meaning(one)
            if not roles:
                return Meaning(dimensions[n.name])
            return Meaning(
                dimensions[n.name],
                vector=n.name == NORMAL,
                size=space if n.name == NORMAL else None,
                unknown=1 if n.name == UNKNOWN else 0,
                level=n.name == UNKNOWN,
                test=1 if n.name == TEST else 0,
            )
        if n.op == "grad":
            return _grad(n.parts[0], walk(n.parts[0]), length, space)
        parts = [walk(part) for part in n.parts]
        if n.op == "negate":
            return parts[0]
        if n.op in "+-" or n.op == "vector":
            return _alike(n, parts)
        if n.op in ("*", "/", "dot"):
            return _product(n.op, *parts)
        if n.op == "^":
            return _power(n.parts[1], *parts)
        return _function(n.op, parts[0], one)

    return walk(node)


def _grad(of: FormNode, found: Meaning, length: Any, space: int | None) -> Meaning:
    if of.op != "name" or of.name not in (UNKNOWN, TEST):
        raise FormError(
            "weak_form.wrong_rank",
            "`grad` is of the unknown `u` or the test function `v` only",
            expected="grad(u) or grad(v)",
        )
    return Meaning(
        found.dimension / length,
        vector=True,
        size=space,
        unknown=found.unknown,
        flat=of.name == UNKNOWN,
        test=found.test,
    )


def _alike(node: FormNode, parts: list[Meaning]) -> Meaning:
    """Check what is added up, or stands side by side in a vector."""
    what = "the components of a vector" if node.op == "vector" else f"the two sides of `{node.op}`"
    first = parts[0]
    if any(p.vector != first.vector for p in parts) or (node.op == "vector" and first.vector):
        raise FormError(
            "weak_form.wrong_rank",
            f"{what} must be "
            + ("scalars" if node.op == "vector" else "two scalars or two vectors"),
        )
    for p in parts[1:]:
        if p.dimension != first.dimension:
            raise FormError(
                "weak_form.wrong_dimension",
                f"{what} have the dimensions {first.dimension} and {p.dimension}",
                expected=str(first.dimension),
                found=str(p.dimension),
            )
        if p.test != first.test:
            raise FormError(
                "weak_form.not_linear_in_v",
                f"of {what}, one has the test function `v` and the other does not",
            )
    sizes = {p.size for p in parts if p.size is not None}
    if len(sizes) > 1:
        raise FormError(
            "weak_form.wrong_rank",
            f"{what} have {' and '.join(map(str, sorted(sizes)))} components",
        )
    return Meaning(
        first.dimension,
        first.vector or node.op == "vector",
        len(parts) if node.op == "vector" else next(iter(sizes), None),
        max(p.unknown for p in parts),
        any(p.level for p in parts),
        all(p.flat for p in parts),
        first.test,
    )


def _product(op: str, a: Meaning, b: Meaning) -> Meaning:
    if op == "dot" and not (a.vector and b.vector):
        raise FormError("weak_form.wrong_rank", "`dot` takes two vectors")
    if op == "*" and a.vector and b.vector:
        raise FormError("weak_form.wrong_rank", "the product of two vectors is `dot(a, b)`")
    if op == "/" and b.vector:
        raise FormError("weak_form.wrong_rank", "nothing can be divided by a vector")
    if op == "dot" and a.size and b.size and a.size != b.size:
        raise FormError(
            "weak_form.wrong_rank", f"`dot` of vectors with {a.size} and {b.size} components"
        )
    if a.test + b.test > 1 or (op == "/" and b.test):
        raise FormError(
            "weak_form.not_linear_in_v",
            "the test function `v` is multiplied by itself or divided by",
        )
    unknown: Any = min(2, a.unknown + (2 * b.unknown if op == "/" else b.unknown))
    return Meaning(
        a.dimension / b.dimension if op == "/" else a.dimension * b.dimension,
        op != "dot" and (a.vector or b.vector),
        None if op == "dot" else a.size or b.size,
        unknown,
        (a.level and not b.flat) or (b.level and not a.flat),
        a.flat or (b.flat and op != "/"),
        max(a.test, b.test),
    )


def _power(exponent: FormNode, base: Meaning, by: Meaning) -> Meaning:
    if base.vector or by.vector:
        raise FormError("weak_form.wrong_rank", "a vector has no power; use `dot(a, a)`")
    if base.test or by.test:
        raise FormError("weak_form.not_linear_in_v", "the test function `v` is in a power")
    fixed = None if names_in(exponent) - set(CONSTANTS) else _number(exponent)
    if fixed is None and not (base.dimension == by.dimension == by.dimension**0):
        raise FormError(
            "weak_form.wrong_dimension",
            "a power that is not a number needs a base and an exponent without dimension",
            expected="dimensionless",
        )
    if fixed == 1:
        return base
    return Meaning(
        base.dimension if fixed is None else base.dimension**fixed,
        unknown=2 if base.unknown or by.unknown else 0,
        level=base.level or by.level,
        flat=base.flat and fixed is not None and fixed > 0,
    )


def _number(node: FormNode) -> float | None:
    """Return the value of a part without names, or None where it has none."""
    if node.op == "number":
        return node.value
    if node.op == "name":
        return evaluate_constant(node.name)
    parts = [_number(part) for part in node.parts]
    if None in parts:
        return None
    a, b = [*parts, 0.0][:2]
    assert a is not None and b is not None
    try:
        if node.op == "negate":
            return -a
        return {"+": a + b, "-": a - b, "*": a * b}.get(node.op) if node.op != "/" else a / b
    except ArithmeticError:
        return None


def _function(name: str, of: Meaning, one: Any) -> Meaning:
    if of.vector:
        raise FormError("weak_form.wrong_rank", f"`{name}` takes a scalar")
    if of.test:
        raise FormError("weak_form.not_linear_in_v", f"the test function `v` is inside `{name}`")
    keeps = {"sqrt": 0.5, "abs": 1}.get(name)
    if keeps is None and of.dimension != one:
        raise FormError(
            "weak_form.wrong_dimension",
            f"`{name}` takes a number without dimension, such as `{name}(x/L)`, and this has the "
            f"dimension {of.dimension}",
            expected="dimensionless",
            found=str(of.dimension),
        )
    dimension = one if keeps is None else of.dimension**keeps
    return Meaning(
        dimension,
        unknown=2 if of.unknown else 0,
        level=of.level,
        flat=of.flat and name in ("sqrt", "abs", "sin", "tan", "asin", "atan", "sinh", "tanh"),
    )


# --- a whole form --------------------------------------------------------------------------


class _Whatever:
    """A dimension that fits every other, where only the shape of a form is asked for."""

    def __mul__(self, _: Any) -> _Whatever:
        return self

    __truediv__ = __pow__ = __mul__

    def __eq__(self, _: object) -> bool:
        return True

    __hash__ = None  # type: ignore[assignment]


def _parsed(block: dict[str, Any]) -> list[FormNode]:
    """Parse every integrand of a schema-valid ``weak_form`` block."""
    return [
        parse_integrand(
            integral["integrand"],
            list(block.get("coefficients") or {}),
            boundary=integral["over"] != block["region"],
        )
        for integral in block["integrals"]
    ]


def _shapes(block: dict[str, Any], space: int | None = None) -> list[Meaning]:
    """Return what each integrand is, whatever its dimension."""
    fits = _Whatever()
    names = {*COORDINATES, UNKNOWN, TEST, NORMAL, *(block.get("coefficients") or {})}
    found = dict.fromkeys(names, fits)
    return [meaning(node, found, fits, fits, space) for node in _parsed(block)]


def is_linear(block: dict[str, Any]) -> bool:
    """Return whether a valid ``weak_form`` block is linear in its unknown."""
    return all(shape.unknown < 2 for shape in _shapes(block))


def size_issues(block: dict[str, Any], base: str, dimension: int) -> list[Issue]:
    """Return the integrands whose vectors do not fit a mesh of ``dimension``."""
    issues = []
    for i, integral in enumerate(block["integrals"]):
        try:
            _shapes({**block, "integrals": [integral]}, dimension)
        except FormError as err:
            if err.code == "weak_form.wrong_rank":
                issues.append(_issue(err, f"{base}/integrals/{i}/integrand", integral["integrand"]))
        except ExpressionError:
            pass  # reported when the form is checked
    return issues


def _issue(err: FormError, pointer: str, text: str) -> Issue:
    return Issue(err.code, pointer, f"{err} in {text!r}", expected=err.expected, found=err.found)


def form_issues(block: dict[str, Any], base: str) -> list[Issue]:
    """Check a ``weak_form`` block whose coefficients are good quantities, as written."""
    coefficients = block.get("coefficients") or {}
    issues = [
        Issue(
            "weak_form.reserved_name",
            f"{base}/coefficients/{name}",
            f"{name!r} already means something in a weak form",
            found=name,
            fix="give the coefficient another name",
        )
        for name in coefficients
        if name in RESERVED
    ]
    if issues:
        return issues
    one, length = dimensionality("dimensionless"), dimensionality("length")
    dimensions = {name: any_to_si(value)[3] for name, value in coefficients.items()}
    dimensions |= dict.fromkeys(COORDINATES, length) | {NORMAL: one, TEST: one}
    dimensions[UNKNOWN] = dimensionality(block["quantity"])
    whole: Any = None
    shapes, used = [], set()
    for i, integral in enumerate(block["integrals"]):
        pointer, text = f"{base}/integrals/{i}/integrand", integral["integrand"]
        inside = integral["over"] == block["region"]
        try:
            node = parse_integrand(text, list(coefficients), boundary=not inside)
            found = meaning(node, dimensions, one, length)
            _whole_integrand(found)
            per_length = found.dimension if inside else found.dimension / length
            if whole is not None and per_length != whole:
                wanted = whole if inside else whole * length
                raise FormError(
                    "weak_form.wrong_dimension",
                    f"the integrand has the dimension {found.dimension}, and the first integral "
                    f"asks for {wanted} here",
                    expected=str(wanted),
                    found=str(found.dimension),
                )
        except ExpressionError as err:
            issues.append(
                Issue(
                    err.code,
                    pointer,
                    f"{err.message} at column {err.column} of {text!r}",
                    found=err.found,
                    alternatives=err.alternatives,
                )
            )
            continue
        except FormError as err:
            issues.append(_issue(err, pointer, text))
            continue
        whole = per_length if whole is None else whole
        used |= names_in(node)
        shapes.append((inside, found))
    if issues:
        return issues
    issues += [
        Issue(
            "model.unused_parameter",
            f"{base}/coefficients/{name}",
            f"no integrand uses the coefficient {name!r}",
            fix="remove it",
        )
        for name in coefficients
        if name not in used
    ]
    if not any(inside and found.unknown for inside, found in shapes):
        issues.append(
            Issue(
                "weak_form.no_unknown",
                f"{base}/integrals",
                f"no integral over {block['region']!r} has the unknown `u`, so nothing determines "
                "it inside",
            )
        )
    elif not block.get("boundary_conditions") and not any(f.level for _, f in shapes):
        issues.append(
            Issue(
                "weak_form.not_determined",
                f"{base}/integrals",
                "only the gradient of `u` decides the integrals and no condition gives a value, so "
                "`u` is known up to a constant only",
                fix="add a `value` condition on some boundary",
            )
        )
    return issues


def _whole_integrand(found: Meaning) -> None:
    """Check what an integrand must be as a whole."""
    if found.vector:
        raise FormError("weak_form.wrong_rank", "the integrand is a vector; it must be a scalar")
    if not found.test:
        raise FormError(
            "weak_form.not_linear_in_v", "the integrand has no test function `v` or `grad(v)`"
        )
