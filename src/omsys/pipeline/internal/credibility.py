"""The credibility summary of a run: which checks passed, failed or were not done (ADR 0107).

Each entry is one piece of evidence, taken from the rest of the run record, from a mesh
study or a comparison made of the run later, or from the benchmarks omsys ships. There is no
score, and no entry says that the result is right: the last one, ``validation``, says that
nobody compared it with measured data.
"""

from __future__ import annotations

import json
import os
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from .histories import PHYSICS as DYNAMIC_SYSTEM
from .report import read_record, write_report

Entry = dict[str, Any]
STATUSES = ("failed", "warning", "not_evaluated", "passed")
"""In the order a reader should look at them."""
VERDICTS = {
    "holds": "passed",
    "may_not_hold": "warning",
    "not_checked": "not_evaluated",
}
"""The words of the checks an entry sums up that are not its own."""
OF_THE_CASE = ("mesh_study", "other_engine", "benchmarks", "validation")
"""What is said of a coupled case as a whole, and not again for each block."""
SHOWN = 3
"""How many benchmarks the reason names."""


def entry(
    check: str, status: str, reason: str, subject: str | None = None, source: str | None = None
) -> Entry:
    """Return one line of the summary; ``source`` is the file that holds the figures."""
    return {
        "check": check,
        "subject": subject,
        "status": VERDICTS.get(status, status),
        "reason": reason,
        "source": source,
    }


@cache
def coverage() -> dict[str, dict[str, dict[str, list[str]]]]:
    """Return the benchmarks that must pass: by physics, analysis and backend."""
    text = files("omsys.pipeline.internal").joinpath("coverage.json").read_text("utf-8")
    made: dict[str, dict[str, dict[str, list[str]]]] = json.loads(text)
    return made


def coupled_key(physics: list[tuple[str, str]], monolithic: bool = False) -> str:
    """Return the key of two physics solved together, each with its backend."""
    both = " with ".join(sorted(f"{name} on {backend}" for name, backend in physics))
    return both + (", as one system" if monolithic else "")


def summary(
    record: dict[str, Any], blocks: dict[str, dict[str, Any]] | None = None
) -> list[Entry] | None:
    """Return what is known of a run from its record; None when it did not solve anything.

    ``blocks`` has, for a coupled case, the record of each physics block's own run.
    """
    if blocks:
        made = [
            line | {"subject": line["subject"] or name}
            for name, block in blocks.items()
            for line in block.get("credibility") or []
            if line["check"] not in OF_THE_CASE
        ]
        if not made:
            return None
        pairs = [(n, (b.get("backend") or {}).get("name")) for n, b in blocks.items()]
    else:
        if record.get("post_solve") is None:
            return None
        made = _of_the_solve(record)
        pairs = [(n, (record.get("backend") or {}).get("name")) for n in record["formulation"]]
    of_system = [f["physics"] for f in record["formulation"].values()] == [DYNAMIC_SYSTEM]
    return [
        *made,
        *([] if of_system else [_no_study()]),
        _no_engine(),
        _benchmarks(record, pairs),
        entry(
            "validation",
            "not_evaluated",
            "nothing here compares the result with measured data: whether the model and its "
            "data fit the real object is for the user to judge",
        ),
    ]


def _of_the_solve(record: dict[str, Any]) -> list[Entry]:
    made = [entry(c["check"], c["status"], c["reason"], c["physics"]) for c in record["post_solve"]]
    if not made:
        made = [entry("solve", "not_evaluated", "the checks after the solve stopped")]
    made += [
        entry(a["assumption"], a["status"], a["reason"], a["physics"])
        for a in record.get("assumptions") or []
    ]
    if record.get("mesh") is None:  # a dynamic system (ADR 0130)
        return made
    return [*made, *_mesh_quality(record["mesh"])]


def _mesh_quality(mesh: dict[str, Any]) -> list[Entry]:
    regions = mesh.get("regions") or {}
    shapes = {name: r["quality"] for name, r in regions.items() if r.get("quality")}
    if not shapes:
        return [entry("mesh_quality", "not_evaluated", "the shape of the elements is not known")]
    made = []
    for name, quality in shapes.items():
        poor, limit = quality["poor"], quality["threshold"]
        worst = f"the worst element has a quality of {quality['minimum']:.3g}"
        status = "warning" if poor else "passed"
        reason = f"{worst}; {poor} are below {limit:g}"
        made.append(entry("mesh_quality", status, reason, name))
    return made


def _no_study() -> Entry:
    return entry(
        "mesh_study",
        "not_evaluated",
        "the error of this mesh was not estimated: `omsys study` does it",
    )


def _no_engine() -> Entry:
    return entry(
        "other_engine",
        "not_evaluated",
        "the case was not compared with another engine's solution",
    )


def _benchmarks(record: dict[str, Any], pairs: list[tuple[str, str | None]]) -> Entry:
    """Say which shipped benchmarks cover the physics on the backend that ran it."""
    kinds = [(record["formulation"][name]["physics"], backend or "") for name, backend in pairs]
    analysis = record["analysis"]
    if len(kinds) > 1:
        coupling = record.get("coupling") or {}
        of = coupled_key(kinds, coupling.get("strategy") == "monolithic")
        names = coverage().get("coupled", {}).get(analysis, {}).get(of, [])
    else:
        physics, backend = kinds[0]
        of = f"{physics} on {backend}"
        names = coverage().get(physics, {}).get(analysis, {}).get(backend, [])
    of = f"{analysis} {of}"
    if not names:
        return entry("benchmarks", "not_evaluated", f"omsys ships no benchmark of {of}")
    shown = ", ".join(names[:SHOWN]) + (" and others" if len(names) > SHOWN else "")
    return entry(
        "benchmarks",
        "passed",
        f"omsys's own tests require {len(names)} of {of} to pass: {shown}; they are other "
        "problems than this one",
    )


def brief(made: list[Entry] | None) -> dict[str, list[str]] | None:
    """Return the checks by status, each as its name and subject, without the reasons."""
    if made is None:
        return None
    return {
        status: [
            line["check"] + (f" of {line['subject']}" if line["subject"] else "")
            for line in made
            if line["status"] == status
        ]
        for status in STATUSES
    }


def add_evidence(
    directory: Path, check: str, found: list[Entry], schema: dict[str, Any]
) -> dict[str, Any] | None:
    """Put what was found later in place of the run's entries for ``check``.

    Writes ``run.json`` and the report again. A run without a summary is left as it is.
    """
    record = read_record(directory, schema)
    made = record.get("credibility")
    if made is None or not found:
        return None
    at = next((i for i, line in enumerate(made) if line["check"] == check), len(made))
    others = [line for line in made if line["check"] != check]
    record["credibility"] = [*others[:at], *found, *others[at:]]
    path = directory / "run.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(record, indent=2, allow_nan=False) + "\n", "utf-8")
    os.replace(temporary, path)
    write_report(directory, record)
    return record
