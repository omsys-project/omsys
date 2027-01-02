"""Choosing a backend for a case: ``--backend auto`` (ADR 0079).

Every installed backend is a candidate. Each is asked what it would answer to a run of
the case, and the answers are ranked by explicit rules, in order. The ranking reads
only those answers: never an engine's name, and never a guess about which engine is
better. The rules, every candidate's answer and the rule that decided are recorded.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from omsys.model.errors import ErrorCode, Issue, register
from omsys.pipeline.interfaces import SICase, SISystem
from omsys.pipeline.internal.limits import Limits, check_resources
from omsys.pipeline.internal.steps import Preflight, check_capabilities, resources_of

AUTO = "auto"
"""The backend name that asks omsys to choose; no backend may be called this."""

RULES: tuple[tuple[str, str], ...] = (
    ("starts", "its environment starts and it describes itself"),
    ("manifest", "its capability manifest accepts the case"),
    ("validate", "it accepts the case when asked"),
    ("fewest_warnings", "it has the fewest warnings about the case"),
    ("name", "its name comes first, an arbitrary order that only makes the choice stable"),
)
"""The rules, in the order they rank the candidates: a candidate failing one is out.

The limits are not among them: they do not depend on the backend, so they are checked
once, before any candidate is asked, and refuse the run with their own codes."""

_ORDER = {rule: index for index, (rule, _) in enumerate(RULES)}


@dataclass
class Answer:
    """What one candidate answered before a run: its checks, or why it could not be asked."""

    name: str
    preflight: Preflight | None = None
    unavailable: str | None = None
    """Why the backend could not be asked, when it could not."""


@dataclass
class Selection:
    """The choice: the record for ``run.json`` and the chosen backend's name, if any."""

    record: dict[str, Any]
    chosen: str | None

    @property
    def issue(self) -> Issue | None:
        """The error when no backend accepts the case."""
        if self.chosen is not None:
            return None
        reasons = ", ".join(f"{c['name']} ({c['rule']})" for c in self.record["candidates"])
        return Issue(
            "run.no_backend_accepts",
            "",
            "no installed backend accepts this case"
            + (f"; each was ruled out by a rule: {reasons}" if reasons else ""),
            fix="read `selection` in run.json, or `omsys check CASE --backend NAME`, "
            "for each backend's reasons; change the case or install a backend that supports it",
        )


def _excluded_by(answer: Answer, case: SICase | SISystem) -> str | None:
    """Return the rule that rules ``answer`` out, or None when it accepts the case."""
    if answer.preflight is None:
        return "starts"
    errors = [i for i in answer.preflight.issues if i.severity == "error"]
    if not errors:
        return None
    refused = {i.code for i in check_capabilities(answer.preflight.manifest, case)}
    if any(i.code in refused for i in errors):
        return "manifest"
    return "validate"


def _warnings(answer: Answer) -> int:
    assert answer.preflight is not None
    return sum(1 for i in answer.preflight.issues if i.severity == "warning")


def choose(answers: Sequence[Answer], case: SICase | SISystem) -> Selection:
    """Rank the candidates' answers by ``RULES`` and return the choice with its record."""
    out = {a.name: _excluded_by(a, case) for a in answers}
    accepted = sorted(
        (a for a in answers if out[a.name] is None), key=lambda a: (_warnings(a), a.name)
    )
    chosen = accepted[0] if accepted else None
    decided: str | None = None
    if chosen is not None and len(accepted) > 1:
        runner_up = accepted[1]
        decided = "fewest_warnings" if _warnings(chosen) < _warnings(runner_up) else "name"
        for other in accepted[1:]:
            out[other.name] = "fewest_warnings" if _warnings(chosen) < _warnings(other) else "name"
    elif chosen is not None and len(answers) > 1:
        decided = max((r for r in out.values() if r is not None), key=_ORDER.__getitem__)
    candidates = []
    for answer in sorted(answers, key=lambda a: a.name):
        rule = out[answer.name]
        if answer is chosen:
            status = "chosen"
        elif answer.preflight is None:
            status = "unavailable"
        elif rule in ("fewest_warnings", "name"):
            status = "accepted"
        else:
            status = "refused"
        issues = [] if answer.preflight is None else answer.preflight.issues
        candidates.append(
            {
                "name": answer.name,
                "status": status,
                "rule": None if answer is chosen else rule,
                "reason": answer.unavailable,
                "warnings": None if answer.preflight is None else _warnings(answer),
                "issues": [
                    {
                        "code": i.code,
                        "severity": i.severity,
                        "pointer": i.pointer,
                        "message": i.message,
                    }
                    for i in issues
                ],
            }
        )
    record = {
        "requested": AUTO,
        "rules": [{"rule": rule, "statement": statement} for rule, statement in RULES],
        "chosen": None if chosen is None else chosen.name,
        "decided_by": decided,
        "reason": _reason(chosen, decided, candidates),
        "candidates": candidates,
    }
    return Selection(record, None if chosen is None else chosen.name)


def _reason(chosen: Answer | None, decided: str | None, candidates: list[dict[str, Any]]) -> str:
    """Return the choice in a sentence, for the record, the report and the log."""
    if chosen is None:
        return "no installed backend accepts the case"
    others = [c for c in candidates if c["name"] != chosen.name]
    if not others:
        return f"{chosen.name}: the only backend installed, and it accepts the case"
    accepting = [c["name"] for c in candidates if c["status"] in ("chosen", "accepted")]
    if decided == "fewest_warnings":
        listed = ", ".join(accepting)
        head = f"of the backends that accept the case, {listed}, it has the fewest warnings"
    elif decided == "name":
        head = (
            f"the backends that accept the case, {', '.join(accepting)}, have as few warnings, "
            "and its name comes first, an order that only makes the choice stable"
        )
    else:
        head = "the only backend that accepts the case"
    ruled = [
        f"{c['name']} fails the rule {c['rule']}"
        for c in others
        if c["status"] in ("refused", "unavailable")
    ]
    return f"{chosen.name}: {head}" + (f"; {', '.join(ruled)}" if ruled else "")


register(
    ErrorCode(
        "run.no_backend_accepts",
        "error",
        "`--backend auto` found no installed backend that accepts the case.",
        "Read each backend's reasons in `selection` in run.json; change the case or install "
        "a backend that supports it.",
    ),
)


def over_limits(
    case: SICase | SISystem, limits: Limits | None, requested_wall_time: float | None
) -> list[Issue]:
    """Return the limits' refusals of the case, which no backend can change."""
    if limits is None:
        return []
    _, issues = check_resources(
        resources_of(case),
        limits,
        requested_wall_time=requested_wall_time,
        solvers=1 if isinstance(case, SISystem) or case.coupling is None else 2,
    )
    return [i for i in issues if i.severity == "error"]


__all__ = ["AUTO", "RULES", "Answer", "Selection", "choose", "over_limits"]
