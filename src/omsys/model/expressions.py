"""Expressions: parsed into a tree, never evaluated as code (ADR 0047, ADR 0056).

Grammar (``^`` binds tighter than unary minus and is right-associative)::

    expression := term (("+" | "-") term)*
    term       := unary (("*" | "/") unary)*
    unary      := "-" unary | "+" unary | power
    power      := atom ("^" unary)?
    atom       := NUMBER | NAME | FUNCTION "(" expression ")" | "(" expression ")"

``NAME`` is one of ``x y z`` (metres), ``t`` (seconds) or ``pi``; ``FUNCTION`` one of
:data:`FUNCTIONS`. Numbers are decimal, with an optional exponent (``1e3``, ``.5``).

The tree is what backends receive: each node is a frozen Pydantic model with a
``kind``, so it serializes to JSON and back unchanged.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

VARIABLES = ("x", "y", "z", "t")
PROPERTY_VARIABLES = ("x", "y", "z", "T")
"""What a material property may depend on: the position and the temperature (ADR 0110)."""
CONSTANTS = ("pi",)
FUNCTIONS = (
    "sin",
    "cos",
    "tan",
    "asin",
    "acos",
    "atan",
    "sinh",
    "cosh",
    "tanh",
    "exp",
    "log",
    "sqrt",
    "abs",
)
MAX_LENGTH = 2000
"""Longest expression accepted, in characters."""
MAX_DEPTH = 64
"""Deepest nesting accepted, in parentheses, calls and unary signs."""
MAX_HEIGHT = 160
"""Tallest tree accepted: ``a + b + c`` nests to the left, one level per operator. Pydantic
writes and reads fewer than 200 levels, and backends walk the tree by recursion."""

Variable = Literal["x", "y", "z", "t", "T"]
Function = Literal[
    "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "exp", "log", "sqrt", "abs"
]
Operator = Literal["+", "-", "*", "/", "^"]


class _Node(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class NumberNode(_Node):
    """A number."""

    kind: Literal["number"] = "number"
    value: float


class VariableNode(_Node):
    """A coordinate (metres), time (seconds), or in a material property the temperature (K)."""

    kind: Literal["variable"] = "variable"
    name: Variable


class ConstantNode(_Node):
    """A named constant."""

    kind: Literal["constant"] = "constant"
    name: Literal["pi"]


class NegateNode(_Node):
    """Unary minus."""

    kind: Literal["negate"] = "negate"
    operand: ExpressionNode


class BinaryNode(_Node):
    """An arithmetic operation; ``^`` is a power."""

    kind: Literal["binary"] = "binary"
    op: Operator
    left: ExpressionNode
    right: ExpressionNode


class CallNode(_Node):
    """A function of one argument."""

    kind: Literal["call"] = "call"
    function: Function
    argument: ExpressionNode


ExpressionNode = Annotated[
    NumberNode | VariableNode | ConstantNode | NegateNode | BinaryNode | CallNode,
    Field(discriminator="kind"),
]
"""A node of an expression tree."""

for _model in (NegateNode, BinaryNode, CallNode):
    _model.model_rebuild()


@dataclass(eq=False)
class ExpressionError(ValueError):
    """An expression that does not parse; ``code`` is a registered error code."""

    code: str
    message: str
    column: int
    """1-based position in the expression of the problem."""
    found: str | None = None
    alternatives: tuple[str, ...] = ()

    def __str__(self) -> str:
        """Return the message with the column."""
        return f"{self.message} (column {self.column})"


_TOKEN = re.compile(
    r"\s*(?:(?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)|(?P<name>[A-Za-z_]\w*)|(?P<op>[-+*/^()]))"
)


@dataclass(frozen=True)
class _Token:
    kind: Literal["number", "name", "op", "end"]
    text: str
    column: int


def _tokens(text: str, pattern: re.Pattern[str]) -> list[_Token]:
    tokens: list[_Token] = []
    position = 0
    while position < len(text):
        if text[position:].strip() == "":
            break
        match = pattern.match(text, position)
        if match is None or match.end() == position:
            column = position + len(text[position:]) - len(text[position:].lstrip()) + 1
            raise ExpressionError(
                "expression.syntax_error",
                f"unexpected character {text[column - 1]!r}",
                column,
                found=text[column - 1],
            )
        kind: Literal["number", "name", "op"]
        if match.group("number") is not None:
            kind = "number"
        elif match.group("name") is not None:
            kind = "name"
        else:
            kind = "op"
        tokens.append(_Token(kind, match.group(kind), match.start(kind) + 1))
        position = match.end()
    tokens.append(_Token("end", "", len(text) + 1))
    return tokens


class _Parser:
    """The parser of expressions; that of weak forms adds to it (ADR 0129)."""

    pattern = _TOKEN

    def __init__(self, text: str, variables: tuple[str, ...] = VARIABLES) -> None:
        self.variables = variables
        self.tokens = _tokens(text, self.pattern)
        self.index = 0
        self.depth = 0
        self.heights: dict[int, int] = {}
        """The height of each operation and call made so far, by ``id``; a leaf has 0."""

    @property
    def token(self) -> _Token:
        return self.tokens[self.index]

    def take(self) -> _Token:
        token = self.token
        self.index += 1
        return token

    def expect(self, text: str) -> None:
        if self.token.text != text:
            self.unexpected(f"expected {text!r}")
        self.take()

    def unexpected(self, wanted: str) -> None:
        token = self.token
        shown = "the end" if token.kind == "end" else repr(token.text)
        raise ExpressionError(
            "expression.syntax_error",
            f"{wanted}, found {shown}",
            token.column,
            found=token.text or None,
        )

    def nested(self, parse: Callable[[], ExpressionNode]) -> ExpressionNode:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ExpressionError(
                "expression.too_complex",
                f"nested more than {MAX_DEPTH} levels deep",
                self.token.column,
            )
        try:
            return parse()
        finally:
            self.depth -= 1

    def grown(self, node: ExpressionNode, *children: ExpressionNode) -> ExpressionNode:
        """Return ``node``, made of ``children``, unless the tree is now too tall."""
        height = 1 + max(self.heights.get(id(child), 0) for child in children)
        if height > MAX_HEIGHT:
            raise ExpressionError(
                "expression.too_complex",
                f"more than {MAX_HEIGHT} operations build on one another; group a long sum or "
                "product with parentheses, as in (a + b) + (c + d)",
                self.token.column,
            )
        self.heights[id(node)] = height
        return node

    def binary(self, op: Operator, left: ExpressionNode, right: ExpressionNode) -> ExpressionNode:
        return self.grown(BinaryNode(op=op, left=left, right=right), left, right)

    def number(self, value: float) -> ExpressionNode:
        """Make the node of a number."""
        return NumberNode(value=value)

    def negate(self, operand: ExpressionNode) -> ExpressionNode:
        """Make the node of a part with the other sign."""
        return self.grown(NegateNode(operand=operand), operand)

    def parse(self) -> ExpressionNode:
        node = self.expression()
        if self.token.kind != "end":
            self.unexpected("expected an operator")
        return node

    def expression(self) -> ExpressionNode:
        node = self.term()
        while self.token.text in ("+", "-"):
            op: Operator = "+" if self.take().text == "+" else "-"
            node = self.binary(op, node, self.term())
        return node

    def term(self) -> ExpressionNode:
        node = self.unary()
        while self.token.text in ("*", "/"):
            op: Operator = "*" if self.take().text == "*" else "/"
            node = self.binary(op, node, self.unary())
        return node

    def unary(self) -> ExpressionNode:
        if self.token.text in ("-", "+"):
            sign = self.take().text
            operand = self.nested(self.unary)
            if sign == "+":
                return operand
            return self.negate(operand)
        return self.power()

    def power(self) -> ExpressionNode:
        base = self.atom()
        if self.token.text == "^":
            self.take()
            return self.binary("^", base, self.nested(self.unary))
        return base

    def atom(self) -> ExpressionNode:
        token = self.token
        if token.kind == "number":
            self.take()
            value = float(token.text)
            if not math.isfinite(value):
                raise ExpressionError(
                    "expression.syntax_error", "number too large", token.column, found=token.text
                )
            return self.number(value)
        if token.text == "(":
            self.take()
            node = self.nested(self.expression)
            self.expect(")")
            return node
        if token.kind == "name":
            return self.name()
        self.unexpected("expected a number, a name or '('")
        raise AssertionError("unreachable")

    def name(self) -> ExpressionNode:
        token = self.take()
        if self.token.text == "(":
            if token.text not in FUNCTIONS:
                raise ExpressionError(
                    "expression.unknown_function",
                    f"no function {token.text!r}",
                    token.column,
                    found=token.text,
                    alternatives=FUNCTIONS,
                )
            self.take()
            argument = self.nested(self.expression)
            self.expect(")")
            call = CallNode(function=token.text, argument=argument)  # type: ignore[arg-type]
            return self.grown(call, argument)
        if token.text in self.variables:
            return VariableNode(name=token.text)  # type: ignore[arg-type]
        if token.text in CONSTANTS:
            return ConstantNode(name="pi")
        if token.text in FUNCTIONS:
            raise ExpressionError(
                "expression.syntax_error",
                f"function {token.text!r} needs an argument in parentheses",
                token.column,
                found=token.text,
            )
        raise ExpressionError(
            "expression.unknown_name",
            f"no name {token.text!r}",
            token.column,
            found=token.text,
            alternatives=self.variables + CONSTANTS,
        )


def parse_expression(text: str, variables: tuple[str, ...] = VARIABLES) -> ExpressionNode:
    """Parse an expression into a tree; ExpressionError if it is not in the grammar.

    ``variables`` are the names it may use besides the constants.
    """
    if len(text) > MAX_LENGTH:
        raise ExpressionError(
            "expression.too_complex", f"longer than {MAX_LENGTH} characters", MAX_LENGTH + 1
        )
    if not text.strip():
        raise ExpressionError("expression.syntax_error", "the expression is empty", 1)
    return _Parser(text, variables).parse()


def evaluate_constant(name: str) -> float:
    """Return the value of one of ``CONSTANTS``."""
    assert name in CONSTANTS
    return math.pi


def variables_of(node: ExpressionNode) -> set[str]:
    """Return the variables an expression uses."""
    if isinstance(node, VariableNode):
        return {node.name}
    if isinstance(node, NegateNode):
        return variables_of(node.operand)
    if isinstance(node, BinaryNode):
        return variables_of(node.left) | variables_of(node.right)
    if isinstance(node, CallNode):
        return variables_of(node.argument)
    return set()


_MATH: dict[str, Callable[[float], float]] = {
    name: getattr(math, "fabs" if name == "abs" else name) for name in FUNCTIONS
}


def in_kelvin(node: ExpressionNode, scale: float, offset: float) -> ExpressionNode:
    """Return the tree with T in kelvins, from one with T in a unit of ``scale * T + offset`` K."""
    if isinstance(node, VariableNode) and node.name == "T":
        made: ExpressionNode = node
        if offset != 0.0:
            made = BinaryNode(op="-", left=made, right=NumberNode(value=offset))
        if scale != 1.0:
            made = BinaryNode(op="/", left=made, right=NumberNode(value=scale))
        return made
    if isinstance(node, NegateNode):
        return NegateNode(operand=in_kelvin(node.operand, scale, offset))
    if isinstance(node, BinaryNode):
        left, right = (in_kelvin(n, scale, offset) for n in (node.left, node.right))
        return BinaryNode(op=node.op, left=left, right=right)
    if isinstance(node, CallNode):
        return CallNode(function=node.function, argument=in_kelvin(node.argument, scale, offset))
    return node


def evaluate(
    node: ExpressionNode,
    *,
    x: float = 0.0,
    y: float = 0.0,
    z: float = 0.0,
    t: float = 0.0,
    T: float = 0.0,
) -> float:
    """Evaluate a tree at one point, in plain floating point.

    Raises ValueError or ArithmeticError where the formula has no real value, such as
    ``sqrt(-1)``, ``(-1)^0.5`` or ``1/0``.
    """
    values = {"x": x, "y": y, "z": z, "t": t, "T": T}

    def walk(n: ExpressionNode) -> float:
        if isinstance(n, NumberNode):
            return n.value
        if isinstance(n, VariableNode):
            return values[n.name]
        if isinstance(n, ConstantNode):
            return math.pi
        if isinstance(n, NegateNode):
            return -walk(n.operand)
        if isinstance(n, CallNode):
            return _MATH[n.function](walk(n.argument))
        left, right = walk(n.left), walk(n.right)
        if n.op == "+":
            return left + right
        if n.op == "-":
            return left - right
        if n.op == "*":
            return left * right
        if n.op == "/":
            return left / right
        power = left**right
        if isinstance(power, complex):
            raise ValueError("a negative number to a fractional power is not real")
        return float(power)

    return walk(node)
