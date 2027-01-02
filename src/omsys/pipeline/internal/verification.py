"""The verification harness: run a benchmark and judge it by its rules (ADR 0062).

A benchmark (``omsys-benchmark/v1``) names a case file, the problem it poses, its
reference, the values that vary it and its pass/fail rules (ADR 0032, ADR 0071). The
harness runs the case once per value with :func:`run_case`, or once when nothing
varies, measures each result against the exact solution and reports every rule as
passed or failed. A rule it cannot evaluate, because a run failed or a result cannot
be measured, fails.
"""

from __future__ import annotations

import copy
import itertools
import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, TypeVar

import yaml
from jsonschema import Draft202012Validator

from omsys.model.case_text import parse_case_text
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.expressions import ExpressionError, ExpressionNode, evaluate, parse_expression
from omsys.model.pointers import join, tokens
from omsys.model.units import UnitError, any_to_si
from omsys.model.validation import is_monolithic
from omsys.pipeline.internal.fields import (
    Measurement,
    ReaderUnavailable,
    UnsupportedResult,
    l2_error,
    modules,
    nodal_error,
    value_at,
)
from omsys.pipeline.internal.histories import FORMAT as SYSTEM_FORMAT
from omsys.pipeline.internal.histories import read_history
from omsys.pipeline.internal.limits import Limits
from omsys.pipeline.internal.optimisation import OptimisationResult, optimise_case
from omsys.pipeline.internal.query import QueryError, interpolate, read_file
from omsys.pipeline.internal.run import Backends, Component, RunResult, claim, run_case
from omsys.pipeline.internal.stopped import StoppedResult, compare_stopped
from omsys.pipeline.internal.study import InvalidQuantity, estimate, measure, parse_quantity
from omsys.pipeline.internal.uncertainty import UncertaintyResult, uncertainty_of

T = TypeVar("T")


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
    exact: dict[str, list[ExpressionNode]]
    """One expression per component of each field."""
    published: dict[str, dict[str, Any]]
    """Each published value, by name."""
    profiles: dict[str, dict[str, Any]]
    """Each published profile, by name."""


def _invalid(pointer: str, message: str, fix: str | None = None) -> Issue:
    return Issue("verify.invalid_benchmark", pointer, message, fix=fix)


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
        _invalid(join("", error.absolute_path), error.message)
        if error.absolute_path or error.validator != "oneOf"
        else _invalid(
            "",
            "a benchmark has exactly one reference, `exact`, `published` or `experimental`",
            fix="give an exact solution, published values or measured data: one of them",
        )
        for error in sorted(
            Draft202012Validator(benchmark_schema()).iter_errors(data),
            key=lambda e: list(map(str, e.absolute_path)),
        )
    ]
    if issues:
        return None, issues
    exact: dict[str, list[ExpressionNode]] = {}
    for name, texts in data.get("exact", {}).items():
        components = [texts] if isinstance(texts, str) else texts
        pointers = (
            [f"/exact/{name}"]
            if isinstance(texts, str)
            else [f"/exact/{name}/{k}" for k in range(len(texts))]
        )
        exact[name] = []
        for text, pointer in zip(components, pointers, strict=True):
            try:
                exact[name].append(parse_expression(text))
            except ExpressionError as err:
                issues.append(_invalid(pointer, f"the exact solution does not parse: {err}"))
    if "experimental" in data:
        experimental = (path.parent / data["experimental"]["data"]).absolute()
        if not experimental.is_file():
            issues.append(
                _invalid("/experimental/data", f"the data file {experimental} cannot be read")
            )
    issues += [
        _invalid(pointer, "must be a finite number")
        for pointer, number in _numbers(data)
        if not math.isfinite(number)
    ]
    if issues:
        return None, issues
    published: dict[str, dict[str, Any]] = {}
    for i, value in enumerate(data.get("published", {}).get("values", [])):
        if value["name"] in published:
            issues.append(
                _invalid(
                    f"/published/values/{i}/name",
                    f"two published values are named {value['name']!r}",
                )
            )
        published[value["name"]] = value
    profiles: dict[str, dict[str, Any]] = {}
    for i, profile in enumerate(data.get("published", {}).get("profiles", [])):
        at = f"/published/profiles/{i}"
        if profile["name"] in profiles:
            issues.append(
                _invalid(f"{at}/name", f"two published profiles are named {profile['name']!r}")
            )
        if len(profile["points"]) != len(profile["values"]):
            issues.append(
                _invalid(
                    f"{at}/values",
                    f"the profile has {len(profile['points'])} points and "
                    f"{len(profile['values'])} values",
                    fix="give one value per point, in the same order",
                )
            )
        profiles[profile["name"]] = profile
    if "refinement" in data and "command" in data:
        issues.append(
            _invalid("/command", "a benchmark has a `refinement` or a `command`, not both")
        )
    for i, rule in enumerate(data["rules"]):
        issues.extend(_rule_issues(i, rule, data, published, profiles))
    case_file = (path.parent / data["case"]).absolute()
    case: Any = None
    try:
        case = parse_case_text(case_file.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as err:
        issues.append(_invalid("/case", f"the case file {case_file} cannot be read: {err}"))
    else:
        pointer = data.get("refinement", {}).get("pointer")
        if pointer is not None and not _set(copy.deepcopy(case), tokens(pointer), None):
            issues.append(
                _invalid(
                    "/refinement/pointer",
                    f"the case has no value at {pointer} to refine",
                    fix="point at a value the case sets, such as /mesh/size",
                )
            )
        issues += _block_issues(data["rules"], case)
    if issues:
        return None, issues
    return _Benchmark(path.absolute(), data, case_file, case, exact, published, profiles), []


def _numbers(data: dict[str, Any]) -> list[tuple[str, float]]:
    """Return every number of the published values and of the rules, with its pointer."""
    found: list[tuple[str, float]] = []
    for i, value in enumerate(data.get("published", {}).get("values", [])):
        found.append((f"/published/values/{i}/value", value["value"]))
        found += [(f"/published/values/{i}/point/{k}", c) for k, c in enumerate(value["point"])]
    for i, profile in enumerate(data.get("published", {}).get("profiles", [])):
        at = f"/published/profiles/{i}"
        found += [(f"{at}/values/{k}", v) for k, v in enumerate(profile["values"])]
        found += [
            (f"{at}/points/{k}/{m}", c)
            for k, point in enumerate(profile["points"])
            for m, c in enumerate(point)
        ]
    for i, rule in enumerate(data["rules"]):
        found += [
            (f"/rules/{i}/{k}", rule[k]) for k in ("tolerance", "expected", "time") if k in rule
        ]
    return found


def _rule_issues(
    index: int,
    rule: dict[str, Any],
    data: dict[str, Any],
    published: dict[str, Any],
    profiles: dict[str, Any],
) -> list[Issue]:
    exact = data.get("exact", {})
    if (rule["rule"] in PUBLISHED_RULES) != ("published" in data):
        return [
            _invalid(
                f"/rules/{index}/rule",
                f"a {rule['rule']} rule compares with a published value or profile, and a "
                "published reference is checked by point_value and profile rules"
                if rule["rule"] in PUBLISHED_RULES
                else "a published reference is checked by point_value and profile rules",
                fix="use point_value and profile rules with `published`, and the others with "
                "`exact`",
            )
        ]
    if rule["rule"] in PUBLISHED_RULES:
        key = PUBLISHED_RULES[rule["rule"]]
        names = published if key == "value" else profiles
        if rule[key] in names:
            return []
        return [
            _invalid(
                f"/rules/{index}/{key}",
                f"no published {key} is named {rule[key]!r}",
                fix=f"use one of: {', '.join(names)}"
                if names
                else f"add it under `published/{key}s`",
            )
        ]
    if "experimental" in data:
        return [
            _invalid(
                f"/rules/{index}",
                "no rule compares results with experimental data yet (ADR 0071): "
                "this benchmark is valid against the schema but cannot be verified",
            )
        ]
    if (rule["rule"] == "result") != ("command" in data):
        return [
            _invalid(
                f"/rules/{index}/rule",
                "a result rule judges what a `command` found, and no other rule does",
                fix="use result rules with a `command`, and the others without one",
            )
        ]
    if rule["rule"] == "result":
        return []
    if rule["rule"] == "mesh_study":
        return _study_issues(index, rule, data)
    if rule["field"] not in exact:
        return [
            _invalid(
                f"/rules/{index}/field",
                f"the rule's field {rule['field']!r} has no exact solution",
                fix=f"add it under `exact` or use one of: {', '.join(exact)}",
            )
        ]
    if rule["rule"] in RATES and "refinement" not in data:
        return [
            _invalid(
                f"/rules/{index}",
                f"a {rule['rule']} rule needs levels to compare",
                fix="add a `refinement`",
            )
        ]
    return []


def _study_issues(index: int, rule: dict[str, Any], data: dict[str, Any]) -> list[Issue]:
    """Check a mesh_study rule: a quantity that can be read, over three levels or more."""
    try:
        parse_quantity(rule["quantity"])
    except InvalidQuantity as err:
        return [_invalid(f"/rules/{index}/quantity", err.issue.message)]
    refinement = data.get("refinement") or {"values": []}
    if len(refinement["values"]) >= 3:
        return []
    return [
        _invalid(
            f"/rules/{index}",
            "a mesh_study rule needs three levels or more",
            fix="add a `refinement` of `/mesh/size` with three values, largest first",
        )
    ]


def _block_issues(rules: list[dict[str, Any]], case: Any) -> list[Issue]:
    """Check that the rules name a physics block of a coupled case, and of no other."""
    physics = case.get("physics") if isinstance(case, dict) else None
    blocks = list(physics) if isinstance(physics, dict) else []
    coupled = len(blocks) > 1 and not is_monolithic(case)
    issues = []
    for i, rule in enumerate(rules):
        if "block" in rule and not coupled:
            issues.append(
                _invalid(
                    f"/rules/{i}/block",
                    "the case has one set of results, so they are not listed by block",
                    fix="leave `block` out",
                )
            )
        elif coupled and rule.get("block") not in blocks:
            issues.append(
                _invalid(
                    f"/rules/{i}/block",
                    "a rule on a case of several physics blocks must name the one it measures",
                    fix=f"use one of: {', '.join(blocks)}",
                )
            )
    return issues


def rates(sizes: list[float], errors: list[float]) -> list[float]:
    """Return the rate between each two consecutive levels of size ``h`` and error ``e``."""
    return [
        math.log(errors[i] / errors[i + 1]) / math.log(sizes[i] / sizes[i + 1])
        for i in range(len(errors) - 1)
    ]


def verify_benchmark(
    benchmark_file: Path,
    directory: Path,
    *,
    mesher: Component,
    backend: Backends,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
) -> VerificationResult:
    """Run the benchmark in ``benchmark_file`` into the new or empty ``directory``.

    ``requested_wall_time`` bounds each level's run, as in ``run_case``. Candidates by
    name, for ``--backend auto``, are chosen among by each level's run (ADR 0079).
    """
    benchmark, issues = load_benchmark(benchmark_file)
    if benchmark is None:
        return VerificationResult(None, issues)
    try:
        modules()  # before the runs: they are of no use if nothing can measure them
    except ReaderUnavailable as err:
        return VerificationResult(None, [err.issue])
    directory = directory.absolute()
    claim(directory, "verification", "cases")
    if "command" in benchmark.data:
        return _verify_command(
            benchmark,
            directory,
            mesher=mesher,
            backend=backend,
            limits=limits,
            requested_wall_time=requested_wall_time,
        )
    refinement = benchmark.data.get("refinement")
    runs: list[RunResult] = []
    levels: list[dict[str, Any]] = []
    for n, value in enumerate(refinement["values"] if refinement else [None], start=1):
        case = copy.deepcopy(benchmark.case)
        if refinement:
            _set(case, tokens(refinement["pointer"]), value)
        case_file = directory / "cases" / f"level-{n}.json"
        case_file.write_text(json.dumps(case, indent=2) + "\n", "utf-8")
        run = run_case(
            case_file,
            directory / f"level-{n}",
            mesher=mesher,
            backend=backend,
            limits=limits,
            requested_wall_time=requested_wall_time,
            source_directory=benchmark.case_file.parent,
        )
        runs.append(run)
        mesh = _mesh_size(run)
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
            what = f" ({refinement['pointer']} = {value})" if refinement else ""
            issues.append(
                Issue(
                    "verify.level_failed",
                    f"/refinement/values/{n - 1}" if refinement else "/case",
                    f"level {n}{what} did not succeed: the run {run.record['status']}",
                    fix=f"read the issues in level-{n}/run.json",
                )
            )
    kinds = {rule["rule"] for rule in benchmark.data["rules"]}
    not_refined = {kind: _refines(kind, runs) for kind in kinds & set(RATES)}
    issues.extend(issue for issue in not_refined.values() if issue is not None)
    rules = []
    for i, rule in enumerate(benchmark.data["rules"]):
        if rule["rule"] == "max_error":
            rules.append(_max_error(i, rule, benchmark, runs, issues))
        elif rule["rule"] == "point_value":
            rules.append(_point_value(i, rule, benchmark, runs, issues))
        elif rule["rule"] == "profile":
            rules.append(_profile(i, rule, benchmark, runs, issues))
        elif rule["rule"] == "mesh_study":
            ok = not_refined[rule["rule"]] is None
            rules.append(_mesh_study(i, rule, runs, ok, issues))
        else:
            ok = not_refined[rule["rule"]] is None
            rules.append(_rate(i, rule, benchmark, runs, ok, issues))
    return _verdict(benchmark, directory, levels, rules, issues)


def _verdict(
    benchmark: _Benchmark,
    directory: Path,
    levels: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    issues: list[Issue],
) -> VerificationResult:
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


def _verify_command(benchmark: _Benchmark, directory: Path, **settings: Any) -> VerificationResult:
    """Run the benchmark's ``command`` once and judge its result (ADR 0132)."""
    asked = dict(benchmark.data["command"])
    call = COMMANDS[asked.pop("name")]
    done = call(benchmark.case_file, directory / "level-1", **asked, **settings)
    result = done.result
    found = result is not None and result["status"] == "done"
    level = {
        "value": None,
        "directory": "level-1",
        "status": "succeeded" if found else "invalid" if result is None else "failed",
        "dimension": None,
        "cells": None,
        "nodes": None,
    }
    issues = list(done.issues)
    rules = [_result(i, rule, result, issues) for i, rule in enumerate(benchmark.data["rules"])]
    return _verdict(benchmark, directory, [level], rules, issues)


COMMANDS: dict[str, Callable[..., UncertaintyResult | OptimisationResult | StoppedResult]] = {
    "uncertainty": uncertainty_of,
    "optimise": optimise_case,
    "continue": compare_stopped,
}
"""What a benchmark's ``command`` can name: the commands that make a result from many runs."""


def _result(
    index: int, rule: dict[str, Any], result: dict[str, Any] | None, issues: list[Issue]
) -> dict[str, Any]:
    """Judge a number of a command's result against its exact value."""
    value: Any = result
    for token in tokens(rule["pointer"]):
        if isinstance(value, dict):
            value = value.get(token)
        elif isinstance(value, list) and token.isdigit() and int(token) < len(value):
            value = value[int(token)]
        else:
            value = None
    if isinstance(value, str):  # a parameter as the case takes it, such as "5 mm"
        try:
            value = any_to_si(value)[0]
        except UnitError:
            value = None
    if isinstance(value, bool) or not isinstance(value, int | float):
        value = None
    passed = value is not None and abs(value - rule["expected"]) <= rule["tolerance"]
    if not passed:
        what = "there is no number there" if value is None else f"it is {value:.6g}"
        issues.append(
            Issue(
                "verify.rule_failed",
                f"/rules/{index}",
                f"{rule['pointer']} of the result must be {rule['expected']:.6g} ± "
                f"{rule['tolerance']:g}; {what}",
            )
        )
    return {
        "rule": "result",
        "block": None,
        "pointer": rule["pointer"],
        "expected": rule["expected"],
        "tolerance": rule["tolerance"],
        "status": "passed" if passed else "failed",
        "values": [value],
    }


RATES = {
    # rule: what must refine from one level to the next
    "convergence_rate": "each level must have more cells than the one before",
    "temporal_rate": "each level must have a shorter time step than the one before",
    "mesh_study": "each level must have more cells than the one before",
}


PUBLISHED_RULES = {"point_value": "value", "profile": "profile"}
"""The rules on a published reference, with the key that names what each compares with."""


def _mesh_size(run: RunResult) -> dict[str, Any]:
    """Return the mesh's dimension, nodes and cells: for a coupled case, of both meshes."""
    blocks = run.record.get("blocks")
    if not blocks:
        return run.record.get("mesh") or {}
    meshes = [block["mesh"] for block in blocks.values()]
    if None in meshes:
        return {}
    return {
        "dimension": meshes[0]["dimension"],
        "nodes": sum(m["nodes"] for m in meshes),
        "cells": sum(m["cells"] for m in meshes),
    }


def _sizes(kind: str, runs: list[RunResult]) -> list[float | None]:
    """Each level's h: cells^(-1/dimension) in space, the time step in time."""
    sizes: list[float | None] = []
    for run in runs:
        if kind != "temporal_rate":
            mesh = _mesh_size(run)
            cells, dimension = mesh.get("cells"), mesh.get("dimension")
            sizes.append(None if not cells or not dimension else float(cells) ** (-1 / dimension))
        else:
            values = (run.record.get("case") or {}).get("values") or []
            step = [v["si"] for v in values if v["pointer"] == "/solver/time/step"]
            sizes.append(float(step[0]) if step else None)
    return sizes


def _refines(kind: str, runs: list[RunResult]) -> Issue | None:
    sizes = _sizes(kind, runs)
    if any(h is None for h in sizes) or len(sizes) < 2:
        return None  # a failed level or a missing step: the rule says why
    if all(a > b for a, b in itertools.pairwise(sizes)):  # type: ignore[operator]
        return None
    if kind == "convergence_rate":
        found = ", ".join(str(_mesh_size(run).get("cells")) for run in runs)
        found += " cells"
    else:
        found = "steps of " + ", ".join(f"{h:g}" for h in sizes) + " s"
    return Issue(
        "verify.not_refined",
        "/refinement/values",
        f"{RATES[kind]}; the levels had {found}",
        fix="choose values that refine at every step",
    )


def _per_level(
    index: int,
    field_name: str,
    key: str,
    block: str | None,
    runs: list[RunResult],
    issues: list[Issue],
    measure: Callable[[Path], T],
) -> list[T | None]:
    """Apply ``measure`` to the field's result at every level; None where it cannot be.

    ``key`` is the rule's key that names the field, for the pointer of a missing one,
    and ``block`` the physics block of a coupled case whose result is measured.
    """
    measured: list[T | None] = []
    for n, run in enumerate(runs, start=1):
        if not run.ok:
            measured.append(None)
            continue
        file = _result_file(run, field_name, block)
        if file is None:
            issues.append(
                Issue(
                    "verify.unsupported_result",
                    f"/rules/{index}/{key}",
                    f"level {n} wrote no result with a field named {field_name!r}",
                )
            )
            measured.append(None)
            continue
        try:
            measured.append(measure(file))
        except UnsupportedResult as err:
            issues.append(
                replace(
                    err.issue, pointer=f"/rules/{index}", message=f"level {n}: {err.issue.message}"
                )
            )
            measured.append(None)
    return measured


def _measure(
    index: int,
    rule: dict[str, Any],
    benchmark: _Benchmark,
    runs: list[RunResult],
    issues: list[Issue],
) -> list[Measurement | None]:
    """Measure the rule's field at every level; None where it cannot be measured."""
    field_name, time = rule["field"], rule.get("time")
    exact = benchmark.exact[field_name]

    def measure(file: Path) -> Measurement:
        if (file.suffix == f".{SYSTEM_FORMAT}") != (rule["norm"] == "in_time"):
            raise UnsupportedResult(
                Issue(
                    "verify.unsupported_result",
                    "",
                    "the norm `in_time` is for the states of a dynamic system, and the others "
                    "for fields",
                )
            )
        if rule["norm"] == "in_time":
            return _error_in_time(file, field_name, exact[0], time)
        if rule["norm"] == "nodal":
            return nodal_error(file, field_name, exact, time)
        return l2_error(file, field_name, exact, time)

    return _per_level(index, field_name, "field", rule.get("block"), runs, issues, measure)


def _error_in_time(
    file: Path, state: str, exact: ExpressionNode, time: float | None
) -> Measurement:
    """Return the largest error of a state over the written times, or the one at ``time``."""
    why = ""
    try:
        history = read_history(file)
        pairs = list(zip(history.times, history.values[state], strict=True))
        if time is not None:
            found = history.at(state, time)
            why = f"nothing was written at t = {time:g} s"
            pairs = [] if found is None else [(time, found)]
        error = max(abs(v - evaluate(exact, t=t)) for t, v in pairs)
    except (OSError, ValueError, ArithmeticError) as err:
        message = f"{file.name} cannot be compared: {why or err}"
        raise UnsupportedResult(Issue("verify.unsupported_result", "", message)) from err
    return Measurement(error=error, dimension=0, cells=0, nodes=0, time=pairs[-1][0])


def _rate(
    index: int,
    rule: dict[str, Any],
    benchmark: _Benchmark,
    runs: list[RunResult],
    refined: bool,
    issues: list[Issue],
) -> dict[str, Any]:
    measured = _measure(index, rule, benchmark, runs, issues)
    sizes = _sizes(rule["rule"], runs)
    found: list[float] = []
    done = [m for m in measured if m is not None]
    if not refined:
        why = "the levels do not refine"
    elif len(done) < len(measured):
        why = "the error could not be measured at every level"
    elif any(h is None for h in sizes):
        why = "a level has no " + ("mesh" if rule["rule"] == "convergence_rate" else "time step")
    elif any(m.error == 0 for m in done):
        why = "an error of zero leaves the rate undefined"
    else:
        found = rates([float(h) for h in sizes if h is not None], [m.error for m in done])
        low, high = rule["expected"] - rule["tolerance"], rule["expected"] + rule["tolerance"]
        outside = [r for r in found if not low <= r <= high]
        why = "measured " + ", ".join(f"{r:.3f}" for r in found) if outside else ""
    if why:
        against = "mesh size" if rule["rule"] == "convergence_rate" else "time step"
        issues.append(
            Issue(
                "verify.rule_failed",
                f"/rules/{index}",
                f"the {rule['norm']} error of {rule['field']} must converge at rate "
                f"{rule['expected']} ± {rule['tolerance']} with the {against}; {why}",
            )
        )
    return {
        "rule": rule["rule"],
        "block": rule.get("block"),
        "field": rule["field"],
        "norm": rule["norm"],
        "expected": rule["expected"],
        "tolerance": rule["tolerance"],
        "status": "failed" if why else "passed",
        "errors": [m.error if m else None for m in measured],
        "rates": found,
    }


def _mesh_study(
    index: int, rule: dict[str, Any], runs: list[RunResult], refined: bool, issues: list[Issue]
) -> dict[str, Any]:
    """Judge what a mesh study says of a quantity whose exact value is known (ADR 0106)."""
    quantity = replace(parse_quantity(rule["quantity"]), block=rule.get("block"))
    values: list[float | None] = []
    why = "" if refined else "the levels do not refine"
    for n, run in enumerate(runs, start=1):
        try:
            values.append(measure(run, quantity)[0] if run.ok else None)
        except (QueryError, InvalidQuantity) as err:
            values.append(None)
            why = why or f"level {n}: {err.issue.message}"
    sizes = [h for h in _sizes(rule["rule"], runs) if h is not None]
    found = [v for v in values if v is not None]
    order = gci = None
    if len(found) < len(runs) or len(sizes) < len(runs):
        why = why or "the quantity could not be measured at every level"
    elif refined:
        made = estimate(sizes, found, rule["expected"])
        order, gci = made.order, made.index
        if gci is None:
            why = f"there is no estimate: {made.reason}"
        elif order is None or abs(order - rule["expected"]) > rule["tolerance"]:
            why = f"the observed order is {order}"
        elif abs(found[-1] - rule["value"]) > gci:
            why = f"the finest level gives {found[-1]:.6g}, and its GCI is {gci:.3g}"
    if why:
        issues.append(
            Issue(
                "verify.rule_failed",
                f"/rules/{index}",
                f"a mesh study of {rule['quantity']} must show the order {rule['expected']} ± "
                f"{rule['tolerance']} and hold the exact value {rule['value']:.6g} within its "
                f"GCI; {why}",
            )
        )
    return {
        "rule": "mesh_study",
        "block": rule.get("block"),
        "quantity": rule["quantity"],
        "expected_value": rule["value"],
        "expected": rule["expected"],
        "tolerance": rule["tolerance"],
        "status": "failed" if why else "passed",
        "values": values,
        "order": order,
        "gci": gci,
    }


def _max_error(
    index: int,
    rule: dict[str, Any],
    benchmark: _Benchmark,
    runs: list[RunResult],
    issues: list[Issue],
) -> dict[str, Any]:
    measured = _measure(index, rule, benchmark, runs, issues)
    errors = [m.error if m else None for m in measured]
    if None in errors:
        why = "the error could not be measured at every level"
    elif not all(e is not None and e <= rule["tolerance"] for e in errors):  # NaN fails
        why = "measured " + ", ".join(f"{e:.3g}" for e in errors if e is not None)
    else:
        why = ""
    if why:
        at = f" at t = {rule['time']:g} s" if "time" in rule else ""
        issues.append(
            Issue(
                "verify.rule_failed",
                f"/rules/{index}",
                f"the {rule['norm']} error of {rule['field']}{at} must be at most "
                f"{rule['tolerance']:g}; {why}",
            )
        )
    return {
        "rule": "max_error",
        "block": rule.get("block"),
        "field": rule["field"],
        "norm": rule["norm"],
        "tolerance": rule["tolerance"],
        "time": rule.get("time"),
        "status": "failed" if why else "passed",
        "errors": errors,
    }


def _point_value(
    index: int,
    rule: dict[str, Any],
    benchmark: _Benchmark,
    runs: list[RunResult],
    issues: list[Issue],
) -> dict[str, Any]:
    reference = benchmark.published[rule["value"]]
    field_name, component = reference["field"], reference.get("component")
    point, time = reference["point"], rule.get("time")
    found = _per_level(
        index,
        field_name,
        "value",
        rule.get("block"),
        runs,
        issues,
        lambda file: value_at(file, field_name, component, point, time),
    )
    values = [None if f is None else f.value for f in found]
    expected = reference["value"]
    errors = [None if v is None else abs(v - expected) / abs(expected) for v in values]
    if None in errors:
        why = "the value could not be measured at every level"
    elif not all(e is not None and e <= rule["tolerance"] for e in errors):
        why = "measured " + ", ".join(f"{v:.6g}" for v in values if v is not None)
    else:
        why = ""
    if why:
        what = field_name if component is None else f"component {component} of {field_name}"
        at = "" if time is None else f" at t = {time:g} s"
        issues.append(
            Issue(
                "verify.rule_failed",
                f"/rules/{index}",
                f"{what} at the point of {rule['value']}{at} must be within "
                f"{rule['tolerance']:.3g} of {expected:.6g}, relative; {why}",
            )
        )
    return {
        "rule": "point_value",
        "block": rule.get("block"),
        "value": rule["value"],
        "field": field_name,
        "component": component,
        "point": point,
        "expected": expected,
        "tolerance": rule["tolerance"],
        "time": time,
        "status": "failed" if why else "passed",
        "values": values,
        "errors": errors,
    }


def _profile(
    index: int,
    rule: dict[str, Any],
    benchmark: _Benchmark,
    runs: list[RunResult],
    issues: list[Issue],
) -> dict[str, Any]:
    reference = benchmark.profiles[rule["profile"]]
    field_name, component = reference["field"], reference.get("component")
    points, expected, time = reference["points"], reference["values"], rule.get("time")
    values = _per_level(
        index,
        field_name,
        "profile",
        rule.get("block"),
        runs,
        issues,
        lambda file: _along(file, field_name, component, points, time),
    )
    errors: list[float | None] = []
    worst: list[list[float] | None] = []
    for found in values:
        if found is None:
            errors.append(None)
            worst.append(None)
            continue
        differences = [abs(v - e) for v, e in zip(found, expected, strict=True)]
        errors.append(max(differences))
        worst.append(points[differences.index(max(differences))])
    if None in errors:
        why = "the profile could not be measured at every level"
    elif not all(e is not None and e <= rule["tolerance"] for e in errors):
        why = "the largest differences are " + ", ".join(
            f"{e:.3g} at ({', '.join(f'{c:g}' for c in p)})"
            for e, p in zip(errors, worst, strict=True)
            if e is not None and p is not None
        )
    else:
        why = ""
    if why:
        what = field_name if component is None else f"component {component} of {field_name}"
        at = "" if time is None else f" at t = {time:g} s"
        issues.append(
            Issue(
                "verify.rule_failed",
                f"/rules/{index}",
                f"{what} at every point of {rule['profile']}{at} must be within "
                f"{rule['tolerance']:.3g} of the published value; {why}",
            )
        )
    return {
        "rule": "profile",
        "block": rule.get("block"),
        "profile": rule["profile"],
        "field": field_name,
        "component": component,
        "points": points,
        "expected": expected,
        "tolerance": rule["tolerance"],
        "time": time,
        "status": "failed" if why else "passed",
        "values": values,
        "errors": errors,
        "worst": worst,
    }


def _along(
    file: Path,
    field_name: str,
    component: int | None,
    points: list[list[float]],
    time: float | None,
) -> list[float]:
    """Return one component of the field at each point, interpolated as ``omsys query`` does."""
    np, _ = modules()

    def refused(why: str, fix: str | None = None) -> UnsupportedResult:
        return UnsupportedResult(
            Issue(
                "verify.unsupported_result", "", f"{file.name} cannot be measured: {why}", fix=fix
            )
        )

    try:
        data = read_file(file, field_name, time)
    except QueryError as err:
        raise refused(err.issue.message, err.issue.fix) from err
    count = data.values.shape[1]
    if component is None and count != 1:
        raise refused(f"{field_name!r} has {count} components, and none is named")
    if component is not None and component >= count:
        raise refused(f"{field_name!r} has {count} components, so no component {component}")
    found = []
    for point in points:
        at = interpolate(data, np.asarray(point, dtype=float))
        if at is None:
            where = ", ".join(f"{c:.10g}" for c in point)
            raise refused(f"the point ({where}) is not in the mesh")
        found.append(float(at[component or 0]))
    return found


def _result_file(run: RunResult, field_name: str, block: str | None) -> Path | None:
    for result in run.record["results"]:
        if result.get("block") == block and any(f["name"] == field_name for f in result["fields"]):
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
        "The run of one level, or of the case run once, did not succeed, so the rules "
        "cannot be judged.",
        "Read the issues in that level's run.json.",
    ),
    ErrorCode(
        "verify.not_refined",
        "error",
        "The levels of a rate rule do not refine: a level did not have more cells, or a "
        "shorter time step, than the one before.",
        "Choose values that refine at every step.",
    ),
    ErrorCode(
        "verify.unsupported_result",
        "error",
        "A result cannot be measured: it lacks the field or the step asked for, is not in one "
        "piece, holds non-finite values, has no node at a published value's point, does not "
        "hold a published profile's points or component, or, for the L2 norm, is not on linear "
        "triangles or tetrahedra.",
        "Measure a result the error measure reads (ADR 0062).",
    ),
    ErrorCode(
        "verify.rule_failed",
        "error",
        "A benchmark rule was not met, or could not be evaluated.",
        "Investigate the backend or the benchmark; changing a tolerance needs review (ADR 0032).",
    ),
)
