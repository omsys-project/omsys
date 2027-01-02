"""Runs of dynamic systems: what was solved, the check of the result, and reading it (ADR 0130)."""

from __future__ import annotations

import math
from typing import Any

from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.systems import TIME, parse_rate
from omsys.model.weak_forms import names_in

from ..interfaces import SISystem, SystemOutcome
from .checks import Check
from .histories import PHYSICS, History

BLOCK = "system"
CHANGE = 1e-3
"""The largest change of a state between the two runs that passes, relative to its size."""


def formulation(system: SISystem) -> dict[str, Any]:
    """Return what the system states, in the form of a physics block's formulation."""
    return {
        BLOCK: {
            "physics": PHYSICS,
            "summary": "Quantities that change in time, by ordinary differential equations the "
            "case states.",
            "equation": "\n".join(f"d({n})/dt = {s.rate}" for n, s in system.states.items()),
            "assumptions": [
                *_PULSES[: any(_uses_time(system, s.rate) for s in system.states.values())],
                "The states change in time only and not from place to place.",
                "The equations are those of the case; omsys checks their dimensions and not "
                "whether they describe the real object.",
            ],
        }
    }


_PULSES = [
    "Nothing happens in t within less than half of the time between two results: a shorter "
    "pulse in a rate may be stepped over, and no check would show it."
]


def _uses_time(system: SISystem, rate: str) -> bool:
    return TIME in names_in(parse_rate(rate, [*system.states, *system.constants]))


def statement(system: SISystem, values: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the problem in words; ``values`` are the run record's."""
    as_written = {v["pointer"]: v["as_written"] for v in values}

    def value(pointer: str, si: float, unit: str) -> str:
        given = as_written.get(pointer)
        found = f"{si:.6g}" + ("" if unit == "1" else f" {unit}")
        return f"{given} ({found})" if isinstance(given, str) and given != found else found

    sentences = [
        f"The system has {len(system.states)} state{'s' if len(system.states) > 1 else ''} and is "
        f"followed from t = {system.start:.6g} s to t = {system.end:.6g} s."
    ]
    for name, state in system.states.items():
        start = value(f"/system/states/{name}/initial", state.initial, state.unit)
        sentences.append(f"`{name}` starts at {start} and changes at the rate `{state.rate}`.")
    units = {v["pointer"]: v["si_unit"] for v in values}
    constants = [
        f"`{n}` = {value(p, v, units.get(p, '1'))}"
        for n, v in system.constants.items()
        for p in [f"/system/constants/{n}"]
    ]
    if constants:
        sentences.append(f"In the rates, {', '.join(constants)}.")
    return {"statement": sentences, "loads": []}


def fields(system: SISystem) -> list[dict[str, str]]:
    """Return the states as a run record lists the fields of a result file."""
    return [
        {
            "name": name,
            "physics": PHYSICS,
            "location": "time",
            "dimension": "any",
            "unit": state.unit,
        }
        for name, state in system.states.items()
    ]


def checks(
    system: SISystem, outcome: SystemOutcome, history: History
) -> tuple[list[dict[str, Any]], list[Issue]]:
    """Judge how much the result depends on the tolerance it was computed with."""
    worst, where = 0.0, next(iter(system.states))
    for name, state in system.states.items():
        size = max(state.scale, *map(abs, history.values[name]))
        change = outcome.change.get(name, math.nan) / size
        if not change <= worst:  # also when it is not a number
            worst, where = change, name
    solved = Check(
        "convergence", "passed", f"the solver reached the end in {outcome.steps} time steps"
    )
    passed = worst <= CHANGE
    reason = (
        f"solved again with a tolerance ten times looser, `{where}` changes the most, by "
        f"{worst:.2g} of its largest size; at most {CHANGE:g} passes"
    )
    made = Check(
        "tolerance",
        "passed" if passed else "failed",
        reason,
        None,
        {"tolerance": CHANGE} | ({"relative": worst} if math.isfinite(worst) else {}),
    )
    issues = []
    if not passed:
        issues.append(Issue("check.depends_on_tolerance", "/solver/tolerance", reason))
    return [solved.to_dict(), made.to_dict()], issues


register(
    ErrorCode(
        "check.depends_on_tolerance",
        "error",
        "The states of a dynamic system change too much when its tolerance does, so their "
        "values cannot be trusted.",
        "Lower `solver.tolerance` or end the run earlier. In a system where a small change of "
        "the start grows without end, no tolerance gives the states late in the run.",
    ),
)
