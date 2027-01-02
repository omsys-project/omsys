"""Dynamic systems: states that change in time by equations the case states (ADR 0130).

A case whose ``problem.kind`` is ``dynamic_system`` has no geometry and no mesh. Each state
has its value at the start and a rate, an expression of the states, the constants and the
time. The rates are data: parsed into a tree and checked, never run as code. The check finds
the physical dimension of every part, so a rate that is not the state's dimension over time
is refused before anything runs.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from omsys.model.dimensions import ANY
from omsys.model.errors import Issue
from omsys.model.expressions import CONSTANTS, FUNCTIONS, MAX_LENGTH, ExpressionError
from omsys.model.pointers import escape
from omsys.model.units import ConvertedValue, UnitError, any_to_si, converted, dimensionality
from omsys.model.weak_forms import FormError, FormNode, FormParser, meaning, names_in

KIND = "dynamic_system"
TIME = "t"
RESERVED = frozenset((TIME, *CONSTANTS, *FUNCTIONS))
"""The names a state or a constant cannot have."""
OUTPUTS = 100
"""How many intervals the results are written at when the case does not say."""
MOST_OUTPUTS = 100_000
TOLERANCE = 1e-6

UNIT_CODES = {
    "unknown_unit": "units.unknown_unit",
    "wrong_dimension": "units.wrong_dimension",
    "not_finite": "file.non_finite_number",
    "offset_unit": "units.offset_unit",
}


class _RateParser(FormParser):
    """The parser of expressions, with the names of a system."""

    functions = FUNCTIONS


def parse_rate(text: str, names: Sequence[str]) -> FormNode:
    """Parse a rate of the names given and ``t``; :class:`ExpressionError` if it does not."""
    if len(text) > MAX_LENGTH:
        raise ExpressionError(
            "expression.too_complex", f"longer than {MAX_LENGTH} characters", MAX_LENGTH + 1
        )
    tree: FormNode = _RateParser(text, (*names, TIME)).parse()  # type: ignore[assignment]
    return tree


@dataclass
class SystemResult:
    """A dynamic system in SI, with the issues found and every conversion made."""

    data: dict[str, Any] | None = None
    """The case in SI with its defaults filled in; None when it has errors."""
    issues: list[Issue] = field(default_factory=list)
    conversions: list[ConvertedValue] = field(default_factory=list)


def system_to_si(case: Mapping[str, Any], *, strict: bool = False) -> SystemResult:
    """Convert a dynamic system that passed its schema to SI, and check its equations."""
    result = SystemResult()
    convert = _Converter(result, strict)
    system, solver = case["system"], case["solver"]
    given: dict[str, Any] = system.get("constants") or {}
    result.issues += [
        Issue(
            "system.reserved_name",
            f"/system/{part}/{escape(name)}",
            f"{name!r} "
            + ("already means something in a rate" if name in RESERVED else "is a constant too"),
            found=name,
            fix="give it another name",
        )
        for part, names in (("constants", given), ("states", system["states"]))
        for name in names
        if name in RESERVED or (part == "states" and name in given)
    ]
    constants: dict[str, float] = {}
    dimensions: dict[str, Any] = {TIME: dimensionality("time")}
    for name, value in given.items():
        found = convert.any(value, f"/system/constants/{escape(name)}")
        if found is not None:
            constants[name], dimensions[name], _ = found
    states = {}
    for name, state in system["states"].items():
        at = f"/system/states/{escape(name)}"
        found = convert.any(state["initial"], f"{at}/initial")
        if found is None:
            continue
        initial, dimensions[name], unit = found
        scale = abs(initial)
        if "scale" in state:
            size = convert.any(state["scale"], f"{at}/scale")
            if size is None:
                continue
            scale = size[0]
            if size[1] != dimensions[name]:
                result.issues.append(
                    Issue(
                        "units.wrong_dimension",
                        f"{at}/scale",
                        f"the scale of {name!r} has the dimension {size[1]}, and its initial "
                        f"value {dimensions[name]}",
                        expected=unit,
                        found=size[2],
                    )
                )
        if not scale > 0:
            result.issues.append(_no_scale(at, name, unit, "scale" in state))
        states[name] = {"initial": initial, "scale": scale, "unit": unit, "rate": state["rate"]}
    time = _time(solver["time"], convert, result)
    if time is None or any(i.severity == "error" for i in result.issues):
        return result
    result.issues += rate_issues(system, dimensions)
    if not any(i.severity == "error" for i in result.issues):
        result.data = {
            "kind": KIND,
            "constants": constants,
            "states": states,
            **time,
            "tolerance": float(solver.get("tolerance", TOLERANCE)),
        }
    return result


def _no_scale(at: str, name: str, unit: str, written: bool) -> Issue:
    return Issue(
        "system.no_scale",
        f"{at}/scale" if written else at,
        f"the scale of {name!r} must be more than 0"
        if written
        else f"{name!r} starts from 0, which does not say what size of error matters",
        fix="give `scale`, a typical size of the state, such as `scale: "
        + ("0.1`" if unit == "1" else f"0.1 {unit}`"),
    )


class _Converter:
    """Converts quantities and keeps what it did."""

    def __init__(self, result: SystemResult, strict: bool) -> None:
        self.result, self.strict = result, strict

    def error(self, pointer: str, err: UnitError) -> None:
        self.result.issues.append(
            Issue(
                UNIT_CODES.get(err.kind, "units.unknown_unit"),
                pointer,
                str(err),
                expected=err.expected,
                found=err.found,
            )
        )

    def any(self, value: Any, pointer: str) -> tuple[float, Any, str] | None:
        """Return a quantity in SI, its dimension and its SI unit; None after an error."""
        try:
            si, conversion, unit, dimension = any_to_si(value)
        except UnitError as err:
            self.error(pointer, err)
            return None
        self.result.conversions.append(ConvertedValue(pointer, ANY, value, si, unit, conversion))
        return si, dimension, unit

    def time(self, value: Any, pointer: str) -> float | None:
        """Return a time in seconds; None after an error. A bare number is in seconds."""
        try:
            si, conversion, with_unit = converted(value, "time")
        except UnitError as err:
            self.error(pointer, err)
            return None
        if self.strict and not with_unit:
            message = f"{value!r} has no unit; it is read as a time in s"
            self.result.issues.append(
                Issue("units.bare_number", pointer, message, severity="warning", expected="s")
            )
        self.result.conversions.append(ConvertedValue(pointer, "time", value, si, "s", conversion))
        return si


def _time(
    given: Mapping[str, Any], convert: _Converter, result: SystemResult
) -> dict[str, float] | None:
    read = {key: convert.time(value, f"/solver/time/{key}") for key, value in given.items()}
    start, end = read.get("start", 0.0), read["end"]
    if None in read.values() or start is None or end is None:
        return None
    if end <= start:
        result.issues.append(
            Issue(
                "model.invalid_time_range",
                "/solver/time/end",
                f"the end time ({end:g} s) must be after the start ({start:g} s)",
                expected=f"> {start:g} s",
                found=f"{end:g} s",
            )
        )
        return None
    span = end - start
    every = read.get("every") or (span / OUTPUTS if "every" not in read else 0.0)
    if not span / MOST_OUTPUTS <= every <= span:
        result.issues.append(
            Issue(
                "model.invalid_output_time",
                "/solver/time/every",
                f"results are written at most {MOST_OUTPUTS} times and at least at the end",
                expected=f"{span / MOST_OUTPUTS:g} s to {span:g} s",
                found=f"{every:g} s",
            )
        )
        return None
    return {"start": start, "end": end, "every": every}


def output_times(start: float, end: float, every: float) -> list[float]:
    """Return the times results are written at: the start, every ``every`` and the end."""
    count = math.floor((end - start) / every * (1 + 1e-9))
    times = [start + n * every for n in range(count + 1)]
    if end - times[-1] <= 1e-9 * every:
        times[-1] = end
    else:
        times.append(end)
    return times


def rate_issues(system: Mapping[str, Any], dimensions: Mapping[str, Any]) -> list[Issue]:
    """Check that each rate parses and has the dimension of its state over time."""
    one, time = dimensionality("dimensionless"), dimensionality("time")
    issues: list[Issue] = []
    used: set[str] = set()
    names = [name for name in dimensions if name != TIME]
    for name, state in system["states"].items():
        pointer, text = f"/system/states/{escape(name)}/rate", state["rate"]
        try:
            node = parse_rate(text, names)
            found = meaning(node, dimensions, one, dimensionality("length"), roles=False).dimension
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
            issues.append(
                Issue(
                    "system.wrong_dimension",
                    pointer,
                    f"{err} in {text!r}",
                    expected=err.expected,
                    found=err.found,
                )
            )
            continue
        used |= names_in(node)
        wanted = dimensions[name] / time
        if found != wanted and not (node.op == "number" and node.value == 0):
            issues.append(
                Issue(
                    "system.wrong_dimension",
                    pointer,
                    f"the rate of {name!r} has the dimension {found}, and the state's over time "
                    f"is {wanted}",
                    expected=str(wanted),
                    found=str(found),
                )
            )
    if not issues:
        issues += [
            Issue(
                "model.unused_parameter",
                f"/system/constants/{escape(name)}",
                f"no rate uses the constant {name!r}",
                fix="remove it",
            )
            for name in system.get("constants") or {}
            if name not in used
        ]
    return issues
