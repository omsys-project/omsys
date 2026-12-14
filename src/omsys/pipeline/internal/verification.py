"""The verification harness: run a benchmark and judge it by its rules (ADR 0062).

A benchmark (``omsys-benchmark/v1``) names a case file, the exact solution of its
result fields, the values that refine it and its pass/fail rules (ADR 0032). The
harness runs the case once per value with :func:`run_case`, measures each result
against the exact solution and reports every rule as passed or failed. A rule it
cannot evaluate, because a run failed or a result cannot be measured, fails.
"""

from __future__ import annotations

import copy
import itertools
import json
import math
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from omsys.model.case_text import parse_case_text
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.expressions import ExpressionError, ExpressionNode, parse_expression
from omsys.pipeline.internal.fields import (
    Measurement,
    ReaderUnavailable,
    UnsupportedResult,
    l2_error,
    modules,
)
from omsys.pipeline.internal.limits import Limits
from omsys.pipeline.internal.run import Component, RunDirectoryNotEmpty, RunResult, run_case

BENCHMARK_FORMAT = "omsys-benchmark/v1"


@cache
def benchmark_schema() -> dict[str, Any]:
    """Return the JSON Schema of benchmark files, ``omsys-benchmark/v1``."""
    text = (
        files("omsys.pipeline").joinpath("schemas", "benchmark-v1.schema.json").read_text("utf-8")
    )
    schema: dict[str, Any] = json.loads(text)
    return schema


@dataclass
class VerificationResult:
    """What :func:`verify_benchmark` found: its result, or None, and the issues."""

    result: dict[str, Any] | None
    issues: list[Issue] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        """True when every rule passed."""
        return self.result is not None and self.result["status"] == "passed"


@dataclass
class _Benchmark:
    path: Path
    data: dict[str, Any]
    case_file: Path
    case: Any
    exact: dict[str, ExpressionNode]


def _invalid(pointer: str, message: str, fix: str | None = None) -> Issue:
    return Issue("verify.invalid_benchmark", pointer, message, fix=fix)


def _pointer_tokens(pointer: str) -> list[str]:
    return [t.replace("~1", "/").replace("~0", "~") for t in pointer.split("/")[1:]]


def _set(data: Any, tokens: list[str], value: Any) -> bool:
    """Replace the value at ``tokens`` in ``data``; False when there is none to replace."""
    for i, token in enumerate(tokens):
        last = i == len(tokens) - 1
        if isinstance(data, dict):
            if token not in data:
                return False
            if last:
                data[token] = value
                return True
            data = data[token]
        elif isinstance(data, list):
            if not token.isdigit() or int(token) >= len(data):
                return False
            if last:
                data[int(token)] = value
                return True
            data = data[int(token)]
        else:
            return False
    return False


def load_benchmark(path: Path) -> tuple[_Benchmark | None, list[Issue]]:
    """Read and check a benchmark file and the case it names."""
    try:
        data = parse_case_text(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as err:
        return None, [_invalid("", f"the benchmark file {path} cannot be read: {err}")]
    issues = [
        _invalid("/" + "/".join(str(p) for p in error.absolute_path), error.message)
        for error in sorted(
            Draft202012Validator(benchmark_schema()).iter_errors(data),
            key=lambda e: list(map(str, e.absolute_path)),
        )
    ]
    if issues:
        return None, issues
    exact: dict[str, ExpressionNode] = {}
    for name, text in data["exact"].items():
        try:
            exact[name] = parse_expression(text)
        except ExpressionError as err:
            issues.append(_invalid(f"/exact/{name}", f"the exact solution does not parse: {err}"))
    for i, rule in enumerate(data["rules"]):
        if rule["field"] not in data["exact"]:
            issues.append(
                _invalid(
                    f"/rules/{i}/field",
                    f"the rule's field {rule['field']!r} has no exact solution",
                    fix=f"add it under `exact` or use one of: {', '.join(data['exact'])}",
                )
            )
    case_file = (path.parent / data["case"]).absolute()
    case: Any = None
    try:
        case = parse_case_text(case_file.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as err:
        issues.append(_invalid("/case", f"the case file {case_file} cannot be read: {err}"))
    else:
        pointer = data["refinement"]["pointer"]
        if not _set(copy.deepcopy(case), _pointer_tokens(pointer), None):
            issues.append(
                _invalid(
                    "/refinement/pointer",
                    f"the case has no value at {pointer} to refine",
                    fix="point at a value the case sets, such as /mesh/size",
                )
            )
    if issues:
        return None, issues
    return _Benchmark(path.absolute(), data, case_file, case, exact), []


def convergence_rates(errors: list[float], cells: list[int], dimension: int) -> list[float]:
    """Return the rate between each two consecutive levels, with h = cells^(-1/dimension)."""
    return [
        math.log(errors[i] / errors[i + 1]) / (math.log(cells[i + 1] / cells[i]) / dimension)
        for i in range(len(errors) - 1)
    ]


def verify_benchmark(
    benchmark_file: Path,
    directory: Path,
    *,
    mesher: Component,
    backend: Component,
    limits: Limits | None = None,
) -> VerificationResult:
    """Run the benchmark in ``benchmark_file`` into the new or empty ``directory``."""
    benchmark, issues = load_benchmark(benchmark_file)
    if benchmark is None:
        return VerificationResult(None, issues)
    try:
        modules()  # before the runs: they are of no use if nothing can measure them
    except ReaderUnavailable as err:
        return VerificationResult(None, [err.issue])
    directory = directory.absolute()
    if directory.exists() and any(directory.iterdir()):
        raise RunDirectoryNotEmpty(
            Issue(
                "run.directory_not_empty",
                "",
                f"the verification directory {directory} is not empty",
                fix="choose a new directory; a run never overwrites another",
            )
        )
    (directory / "cases").mkdir(parents=True, exist_ok=True)
    refinement = benchmark.data["refinement"]
    tokens = _pointer_tokens(refinement["pointer"])
    runs: list[RunResult] = []
    levels: list[dict[str, Any]] = []
    for n, value in enumerate(refinement["values"], start=1):
        case = copy.deepcopy(benchmark.case)
        _set(case, tokens, value)
        case_file = directory / "cases" / f"level-{n}.json"
        case_file.write_text(json.dumps(case, indent=2) + "\n", "utf-8")
        run = run_case(
            case_file,
            directory / f"level-{n}",
            mesher=mesher,
            backend=backend,
            limits=limits,
            source_directory=benchmark.case_file.parent,
        )
        runs.append(run)
        mesh = run.record.get("mesh") or {}
        levels.append(
            {
                "value": value,
                "directory": f"level-{n}",
                "status": run.record["status"],
                "dimension": mesh.get("dimension"),
                "cells": mesh.get("cells"),
                "nodes": mesh.get("nodes"),
            }
        )
        if not run.ok:
            issues.append(
                Issue(
                    "verify.level_failed",
                    "/refinement/values/" + str(n - 1),
                    f"level {n} ({refinement['pointer']} = {value}) did not succeed: "
                    f"the run {run.record['status']}",
                    fix=f"read the issues in level-{n}/run.json",
                )
            )
    refined = _refines(levels)
    if refined is not None:
        issues.append(refined)
    rules = [
        _convergence_rate(i, rule, benchmark, runs, refined is None, issues)
        for i, rule in enumerate(benchmark.data["rules"])
    ]
    passed = all(rule["status"] == "passed" for rule in rules)
    passed = passed and not any(issue.severity == "error" for issue in issues)
    return VerificationResult(
        {
            "status": "passed" if passed else "failed",
            "benchmark": str(benchmark.path),
            "title": benchmark.data["title"],
            "source": benchmark.data["source"],
            "directory": str(directory),
            "levels": levels,
            "rules": rules,
        },
        issues,
    )


def _refines(levels: list[dict[str, Any]]) -> Issue | None:
    cells = [level["cells"] for level in levels]
    if any(c is None for c in cells):
        return None  # a level failed, already reported
    if all(a < b for a, b in itertools.pairwise(cells)):
        return None
    return Issue(
        "verify.not_refined",
        "/refinement/values",
        "each level must have more cells than the one before; the meshes had "
        + ", ".join(str(c) for c in cells)
        + " cells",
        fix="choose values that refine the mesh at every step",
    )


def _convergence_rate(
    index: int,
    rule: dict[str, Any],
    benchmark: _Benchmark,
    runs: list[RunResult],
    refined: bool,
    issues: list[Issue],
) -> dict[str, Any]:
    measured: list[Measurement | None] = []
    for n, run in enumerate(runs, start=1):
        if not run.ok:
            measured.append(None)
            continue
        file = _result_file(run, rule["field"])
        if file is None:
            issues.append(
                Issue(
                    "verify.unsupported_result",
                    f"/rules/{index}/field",
                    f"level {n} wrote no result with a field named {rule['field']!r}",
                )
            )
            measured.append(None)
            continue
        try:
            measured.append(l2_error(file, rule["field"], benchmark.exact[rule["field"]]))
        except UnsupportedResult as err:
            issues.append(err.issue)
            measured.append(None)
    errors = [m.error if m else None for m in measured]
    rates: list[float] = []
    done = [m for m in measured if m is not None]
    if not refined:
        why = "the levels do not refine the mesh"
    elif len(done) < len(measured):
        why = "the error could not be measured at every level"
    elif any(m.error == 0 for m in done):
        why = "an error of zero leaves the rate undefined"
    else:
        rates = convergence_rates(
            [m.error for m in done], [m.cells for m in done], done[0].dimension
        )
        low, high = rule["expected"] - rule["tolerance"], rule["expected"] + rule["tolerance"]
        outside = [r for r in rates if not low <= r <= high]
        why = "measured " + ", ".join(f"{r:.3f}" for r in rates) if outside else ""
    status = "failed" if why else "passed"
    if why:
        issues.append(
            Issue(
                "verify.rule_failed",
                f"/rules/{index}",
                f"the {rule['norm']} error of {rule['field']} must converge at rate "
                f"{rule['expected']} ± {rule['tolerance']}; {why}",
            )
        )
    return {
        "rule": rule["rule"],
        "field": rule["field"],
        "norm": rule["norm"],
        "expected": rule["expected"],
        "tolerance": rule["tolerance"],
        "status": status,
        "errors": errors,
        "rates": rates,
    }


def _result_file(run: RunResult, field_name: str) -> Path | None:
    for result in run.record["results"]:
        if any(f["name"] == field_name for f in result["fields"]):
            return run.directory / str(result["file"])
    return None


register(
    ErrorCode(
        "verify.invalid_benchmark",
        "error",
        "The benchmark file is not a valid omsys-benchmark/v1 file, or the case it names "
        "cannot be read or refined.",
        "Correct the benchmark at the pointer given; `omsys schema benchmark` prints its schema.",
    ),
    ErrorCode(
        "verify.reader_unavailable",
        "error",
        "Measuring results needs numpy and h5py, which are not installed.",
        "Install omsys with its verify extra: pip install 'omsys[verify]'.",
    ),
    ErrorCode(
        "verify.level_failed",
        "error",
        "The run of one refinement level did not succeed, so the rules cannot be judged.",
        "Read the issues in that level's run.json.",
    ),
    ErrorCode(
        "verify.not_refined",
        "error",
        "A refinement level did not give a finer mesh than the one before.",
        "Choose values that refine the mesh at every step.",
    ),
    ErrorCode(
        "verify.unsupported_result",
        "error",
        "A result cannot be measured: it is not linear triangles or tetrahedra in one piece, "
        "or it lacks the field.",
        "Measure a result the error measure reads (ADR 0062).",
    ),
    ErrorCode(
        "verify.rule_failed",
        "error",
        "A benchmark rule was not met, or could not be evaluated.",
        "Investigate the backend or the benchmark; changing a tolerance needs review (ADR 0032).",
    ),
)
