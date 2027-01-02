"""Going on from a checkpoint of an earlier run (ADR 0134).

The case must be the one that run had, but for when it ends, what it writes and how its
equations are solved: the result is then that of one run that was never stopped. The mesh is
the earlier run's own, and so is the backend, since a checkpoint is in the backend's own form.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.generated import plain
from omsys.model.pointers import join
from omsys.model.validation import ValidationResult, validate_case_text
from omsys.pipeline.interfaces import Checkpoint, Mesh, SICase

MAY_DIFFER = (
    ("name",),
    ("description",),
    ("resources",),
    ("solver", "linear"),
    ("solver", "nonlinear"),
    ("solver", "backend_options"),
    ("solver", "time", "end"),
    ("solver", "time", "output"),
    ("solver", "time", "checkpoints"),
)
"""What the case may say otherwise than that of the run it continues."""


class CannotContinue(Exception):
    """The run cannot go on from the one named; ``issue`` says why."""

    def __init__(self, pointer: str, message: str, fix: str | None = None) -> None:
        """Make the issue."""
        super().__init__(message)
        self.issue = Issue("run.cannot_continue", pointer, message, fix=fix)


@dataclass
class Continuation:
    """An earlier run and the checkpoint to go on from."""

    directory: Path
    record: dict[str, Any]
    record_sha256: str
    checkpoint: Checkpoint

    def runs(self, directory: Path) -> list[dict[str, Any]]:
        """Return what the record of a run in ``directory`` says of this one and those before."""

        def seen(target: Path) -> str | None:
            try:
                return Path(os.path.relpath(target, directory)).as_posix()
            except ValueError:  # on another drive
                return None

        before = [
            {
                **run,
                "directory": None
                if run["directory"] is None
                else seen(self.directory / run["directory"]),
            }
            for run in self.record.get("continues") or []
        ]
        backend = self.record["backend"]
        return [
            *before,
            {
                "directory": seen(self.directory),
                "record_sha256": self.record_sha256,
                "case_sha256": self.record["case"]["sha256"],
                "omsys": self.record["omsys"],
                "backend": backend["name"],
                "engine": backend["engine"],
                "until": self.checkpoint.time,
                "checkpoint_sha256": self.record["checkpoint"]["sha256"],
            },
        ]


def find(
    directory: Path, case: ValidationResult, inputs: list[dict[str, Any]], si: SICase | None
) -> Continuation:
    """Return the checkpoint of the run in ``directory``, or say why ``case`` cannot use it.

    ``inputs`` are the files the case refers to, with their digests.
    """
    if si is None or si.analysis != "transient":
        raise CannotContinue("", "only a field problem in time can go on from another run")
    if (si.case.coupling and not si.monolithic) or (len(si.case.physics) > 1 and not si.monolithic):
        raise CannotContinue("/physics", "a run with several solvers cannot go on from another")
    try:
        content = (directory / "run.json").read_bytes()
        record = json.loads(content)
        kept = record.get("checkpoint")
        old_file, old_inputs = directory / record["case"]["file"], record["case"]["inputs"]
        old_text = old_file.read_text("utf-8")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        raise CannotContinue(
            "",
            f"no run can be read in {directory}: {type(err).__name__}",
            fix="name the run directory, with its run.json, of the run to continue",
        ) from None
    if kept is None:
        raise CannotContinue(
            "",
            "the run to continue kept no checkpoint",
            fix="run it again with `checkpoints` under `solver.time`",
        )
    _same_case(case, old_text, si, inputs, old_inputs)
    file = directory / kept["file"]
    if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != kept["sha256"]:
        raise CannotContinue("", f"the checkpoint {file} is missing or was changed")
    assert si.case.solver is not None and si.case.solver.time is not None
    end = float(plain(si.case.solver.time.end))
    step = float(plain(si.case.solver.time.step))
    if kept["time"] > end - 0.5 * step:
        raise CannotContinue(
            "/solver/time/end",
            f"the run to continue already reached {kept['time']:g} s, and this one ends at "
            f"{end:g} s",
            fix="give a later end",
        )
    return Continuation(
        directory,
        record,
        hashlib.sha256(content).hexdigest(),
        Checkpoint(time=kept["time"], file=file),
    )


def _same_case(
    case: ValidationResult,
    old_text: str,
    si: SICase,
    inputs: list[dict[str, Any]],
    old_inputs: list[dict[str, Any]],
) -> None:
    """Refuse a case that states another problem than the run to continue solved."""
    for now, then in ((inputs, old_inputs), (old_inputs, inputs)):
        digests = {(f["pointer"], f["sha256"]) for f in then}
        for f in now:
            if (f["pointer"], f["sha256"]) not in digests:
                raise CannotContinue(
                    f["pointer"], f"{f['file']} is not the file the run to continue had"
                )
    old = validate_case_text(old_text, directory=si.source_directory)
    if not old.ok or old.si is None:
        raise CannotContinue("", "the case of the run to continue is not valid any more")
    changed = _difference(_problem(old), _problem(case))
    where = None if changed is None else join("", changed)
    if where is None:  # the same formulas, but perhaps in other units
        formulas = SICase.from_validation(old).expressions
        where = next((p for p, e in si.expressions.items() if formulas[p] != e), None)
    if where is not None:
        raise CannotContinue(
            where,
            "the case is not the one the run to continue had",
            fix="change only the end, the output and the checkpoints under `solver.time`, and how "
            "the equations are solved; or run the case from its start",
        )


def _problem(case: ValidationResult) -> dict[str, Any]:
    """Return what the case states, in SI, without what may differ."""
    assert case.si is not None
    found: dict[str, Any] = deepcopy(case.si)
    for *path, last in MAY_DIFFER:
        part: Any = found
        for key in path:
            part = part.get(key, {})
        part.pop(last, None)
    return found


def _difference(old: Any, new: Any) -> list[str | int] | None:
    """Return where two values first differ, as the steps to it; None when they do not."""
    if isinstance(old, dict) and isinstance(new, dict):
        for key in [*new, *(k for k in old if k not in new)]:
            if key not in old or key not in new:
                return [key]
            below = _difference(old[key], new[key])
            if below is not None:
                return [key, *below]
        return None
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, (a, b) in enumerate(zip(old, new, strict=True)):
            below = _difference(a, b)
            if below is not None:
                return [i, *below]
        return None
    return None if old == new else []


def copy_mesh(earlier: Path, directory: Path) -> tuple[dict[str, Any], Mesh]:
    """Copy the mesh of an earlier run; return its place in the record, and the mesh."""
    found = json.loads((earlier / "run.json").read_text("utf-8"))["mesh"]
    source = earlier / found["file"]
    target = directory / "mesh" / source.name
    target.parent.mkdir(exist_ok=True)
    shutil.copyfile(source, target)
    entry = {**found, "file": target.relative_to(directory).as_posix()}
    kept = {k: entry[k] for k in ("format", "dimension", "nodes", "cells", "regions")}
    return entry, Mesh(path=target, refinements=entry.get("refinements", []), **kept)


def other_backend(before: str, now: str) -> Issue:
    """Return the issue of a run to be continued with another backend than its own."""
    return Issue(
        "run.cannot_continue",
        "",
        f"{before!r} kept the checkpoint, and {now!r} cannot read it",
        expected=before,
        found=now,
        fix=f"use the backend `{before}`",
    )


register(
    ErrorCode(
        "run.cannot_continue",
        "error",
        "A run cannot go on from the one named: that run kept no checkpoint, or the case, its "
        "files, its end or the backend do not allow it.",
        "Do what the issue says, or run the case from its start.",
    ),
)
