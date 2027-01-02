"""What a solver process writes when it ends: ``results.json`` and ``diagnostics.json``.

Run in the backend's environment, by its solver (ADR 0057, ADR 0070).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from omsys.model.errors import Issue
from omsys.pipeline.interfaces import (
    ConvergenceRecord,
    Diagnostics,
    EngineMessage,
    Reaction,
    StepRecord,
)

CASE_ISSUE_EXIT = 3
"""Exit status when the case cannot be solved for a reason reported as a coded issue."""


class CaseIssue(Exception):
    """The case cannot be solved; reported with a registered code."""

    def __init__(self, issue: Issue) -> None:
        """Carry ``issue``."""
        super().__init__(issue.message)
        self.issue = issue


def write_results(directory: Path, fields: Iterable[str]) -> None:
    """List each field's ``<field>.vtkhdf`` in ``results.json``, point data (ADR 0058)."""
    files = [
        {
            "path": f"{field}.vtkhdf",
            "format": "vtkhdf",
            "fields": [{"name": field, "location": "point"}],
        }
        for field in fields
    ]
    (directory / "results.json").write_text(json.dumps({"files": files}, indent=2), "utf-8")


def write_diagnostics(
    directory: Path,
    *,
    issues: list[Issue],
    convergence: list[ConvergenceRecord],
    timings: dict[str, float],
    messages: list[EngineMessage],
    dofs: dict[str, int] | None = None,
    reactions: list[Reaction] | None = None,
    counted: bool = False,
    steps: list[StepRecord] | None = None,
    last_steps: str | None = None,
) -> None:
    """Write ``diagnostics.json``: converged when there is no issue.

    ``counted``: a dry run, which solved nothing, so ``converged`` is null unless an
    issue stopped it (ADR 0078).
    """
    diagnostics = Diagnostics(
        converged=False if issues else (None if counted else True),
        convergence=convergence,
        timings=timings,
        dofs=dofs or {},
        reactions=reactions or [],
        steps=steps or [],
        last_steps=last_steps,
        messages=messages + [EngineMessage(severity="error", text=i.message) for i in issues],
        issues=issues,
    )
    (directory / "diagnostics.json").write_text(diagnostics.to_json(), encoding="utf-8")
