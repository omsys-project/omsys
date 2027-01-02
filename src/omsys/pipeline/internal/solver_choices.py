"""Solver settings from the mathematical character, and their alternatives (ADR 0080).

omsys chooses the settings a case leaves out from the character of its physics (ADR
0036), never from the engine. A setting the case gives is never changed: not by these
choices, and not by a retry.
"""

from __future__ import annotations

from typing import Any, Literal

from omsys.model.catalog import character_of
from omsys.model.errors import ErrorCode, register
from omsys.model.generated import plain
from omsys.pipeline.interfaces import SICase, SolverChoices

RETRY_ON = frozenset({"backend.solver_failed"})
"""The codes after which ``--retry-alternatives`` tries another setting or backend: a
solve that failed, which another method may not. A case error, a refusal, a limit or a
time-out is not retried, and neither is a failed check after the solve."""


def characters(si: SICase) -> list[dict[str, Any]]:
    """Return the character of each physics block, for the case's analysis."""
    found = []
    for name, block in (si.case.physics or {}).items():
        changing = si.changing_properties(plain(name))
        character = character_of(plain(block.root.type), si.analysis, changing)
        if character is not None:
            found.append(character)
    return found


def _spd(found: list[dict[str, Any]]) -> bool:
    """Whether every block is linear, symmetric and positive-definite."""
    return bool(found) and all(
        c.get("linearity") == "linear"
        and c.get("symmetric") is True
        and c.get("definiteness") == "positive_definite"
        for c in found
    )


def choose(si: SICase) -> SolverChoices:
    """Return the settings omsys chooses for what the case leaves out.

    - Linear solver: a direct factorisation. For a symmetric positive-definite system it
      is exact to round-off, which the shipped benchmarks need: with conjugate gradients
      at their default tolerance, eight of them miss tolerances near round-off. For any
      other system, conjugate gradients do not apply.
    - Time scheme, for a parabolic (stiff) problem: implicit Euler, the first-order
      backward differentiation formula, which damps every stiff mode (L-stable).
    - Time scheme, for an elliptic problem with a history of loads (plasticity): implicit
      Euler, the only one it has (ADR 0122).
    - Time scheme, for a hyperbolic problem (waves): Crank-Nicolson, which damps none (ADR
      0119).
    """
    found = characters(si)
    reasons = []
    if not found:
        reasons.append(
            "linear solver: direct, since the physics catalog states no character for this analysis"
        )
    elif _spd(found):
        reasons.append(
            "linear solver: direct, exact to round-off for a symmetric positive-definite system"
        )
    else:
        reasons.append(
            "linear solver: direct, since conjugate gradients need a symmetric "
            "positive-definite system"
        )
    scheme: Literal["implicit_euler", "bdf2", "crank_nicolson"] | None = None
    if si.analysis == "transient" and found and all(c.get("type") == "parabolic" for c in found):
        scheme = "implicit_euler"
        reasons.append("time scheme: implicit Euler, L-stable for a parabolic, stiff problem")
    elif si.analysis == "transient" and found and all(c.get("type") == "hyperbolic" for c in found):
        scheme = "crank_nicolson"
        reasons.append("time scheme: Crank-Nicolson, which keeps the energy of a wave")
    elif si.analysis == "transient" and found and all(c.get("type") == "elliptic" for c in found):
        scheme = "implicit_euler"
        reasons.append("time scheme: implicit Euler, which ends each step on the yield surface")
    return SolverChoices(
        linear_method="direct", time_scheme=scheme, chosen_by="character", reason="; ".join(reasons)
    )


def alternatives(si: SICase, current: SolverChoices) -> list[SolverChoices]:
    """Return the other settings a retry may try after ``current`` failed, in order.

    Only a setting the case leaves out is varied. A symmetric positive-definite system
    may be solved directly or by conjugate gradients; any other only directly.
    """
    linear = si.case.solver.linear if si.case.solver else None
    if linear is not None and linear.method is not None:
        return []  # the case chose the method
    method = current.linear_method or "direct"
    other = "iterative" if method == "direct" else "direct"
    if other == "iterative" and not _spd(characters(si)):
        return []
    reason = (
        "linear solver: conjugate gradients with the backend's preconditioner, after the "
        "direct factorisation failed"
        if other == "iterative"
        else "linear solver: direct, after the iterative solve failed"
    )
    return [
        current.model_copy(update={"linear_method": other, "chosen_by": "retry", "reason": reason})
    ]


register(
    ErrorCode(
        "run.retried",
        "warning",
        "With `--retry-alternatives`, an attempt failed and another was made; every attempt "
        "is in run.json's `attempts`.",
        "Read the failed attempts in `attempts`; name the setting or backend that worked to "
        "make it the case's own.",
    ),
)

__all__ = ["RETRY_ON", "alternatives", "characters", "choose"]
