"""Whether a run that is stopped and continued gives what one that is not stopped does (ADR 0134).

For benchmarks: the case is run to its end, run again to an earlier time, and continued from
there. The results at the end are then compared at every mesh node.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from omsys.model.case_text import parse_case_text
from omsys.model.errors import Issue
from omsys.pipeline.internal.limits import Limits
from omsys.pipeline.internal.query import QueryError, fields_of, read
from omsys.pipeline.internal.run import Backends, Component, run_case


@dataclass
class StoppedResult:
    """What :func:`compare_stopped` found: its result, or None, and the issues."""

    result: dict[str, Any] | None
    issues: list[Issue] = field(default_factory=list)


def compare_stopped(
    case_file: Path,
    directory: Path,
    *,
    stop: str,
    mesher: Component,
    backend: Backends,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
) -> StoppedResult:
    """Run ``case_file`` whole, and stopped at ``stop`` and continued, into ``directory``.

    ``fields`` of the result has, for each field, the largest ``difference`` of a component at
    the end and the largest ``size`` of one, in SI.
    """
    whole = parse_case_text(case_file.read_text("utf-8"))
    stopped = copy.deepcopy(whole)
    stopped["solver"]["time"] |= {"end": stop, "checkpoints": {"times": [stop]}}
    cases = directory / "cases"
    cases.mkdir(parents=True)
    records = {}
    issues = []
    for name, case, continues in (
        ("whole", whole, None),
        ("stopped", stopped, None),
        ("continued", whole, directory / "stopped"),
    ):
        file = cases / f"{name}.json"
        file.write_text(json.dumps(case, indent=2) + "\n", "utf-8")
        run = run_case(
            file,
            directory / name,
            mesher=mesher,
            backend=backend,
            limits=limits,
            requested_wall_time=requested_wall_time,
            source_directory=case_file.parent,
            continues=continues,
        )
        if not run.ok:
            issues.append(
                Issue(
                    "verify.level_failed",
                    "/case",
                    f"the {name} run did not succeed: the run {run.record['status']}",
                    fix=f"read the issues in level-1/{name}/run.json",
                )
            )
            return StoppedResult({"status": "failed", "fields": {}}, issues)
        records[name] = run.record
    found = {}
    try:
        continued = fields_of(directory / "continued", records["continued"])
        for name, item in fields_of(directory / "whole", records["whole"]).items():
            one, other = read(item, None).values, read(continued[name], None).values
            found[name] = {
                "difference": float(abs(one - other).max()),
                "size": float(abs(one).max()),
            }
    except (QueryError, KeyError, ValueError) as err:
        issues.append(Issue("verify.rule_failed", "/command", f"no comparison: {err}"))
        return StoppedResult({"status": "failed", "fields": found}, issues)
    return StoppedResult({"status": "done", "stop": stop, "fields": found}, issues)
