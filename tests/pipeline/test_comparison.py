"""Comparing backends on one benchmark: side by side, never judged on the spread (ADR 0073).

The fake backends write fixture values; no engine computes them.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.cli.commands import output_schema
from omsys.pipeline.internal.comparison import compare_benchmark, render_comparison
from omsys.pipeline.internal.run import Component, RunDirectoryNotEmpty
from omsys.pipeline.internal.runner import Environment

FAKES = Environment("test", variables={"PYTHONPATH": str(Path(__file__).parent)})
MESHER = Component("fake_backend:FakeMesher", FAKES)
FIELD = Component("fake_backend:FieldBackend", FAKES)
OFFSET = Component("fake_backend:OffsetFieldBackend", FAKES)
CASE = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 0.5}
materials: {unit: {conductivity: 1}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: unit
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 1 K}
"""


def benchmark(tmp_path: Path, rules: list[dict[str, Any]], **changes: Any) -> Path:
    (tmp_path / "case.yaml").write_text(CASE, encoding="utf-8")
    data = {
        "benchmark": "omsys-benchmark/v1",
        "title": "two backends",
        "problem": "a test",
        "source": "a test",
        "case": "case.yaml",
        "published": {
            "source": {"authors": ["A"], "title": "T", "publication": "P", "year": 2000},
            "values": [
                {
                    "name": "t_at_b",
                    "field": "temperature",
                    "point": [1, 0, 0],
                    "value": 2.0,
                    "location": "1",
                }
            ],
        },
        "rules": rules,
        **changes,
    }
    data = {k: v for k, v in data.items() if v is not None}
    path = tmp_path / "benchmark.json"
    path.write_text(json.dumps(data), "utf-8")
    return path


def point_value(tolerance: float) -> dict[str, Any]:
    return {"rule": "point_value", "value": "t_at_b", "tolerance": tolerance, "reason": "r"}


def conforms(result: dict[str, Any]) -> None:
    document = {"output": "omsys-output/v1", "omsys": "0", "command": "compare", "ok": True}
    Draft202012Validator(output_schema()).validate({**document, "result": result, "issues": []})


def test_backends_that_differ_are_reported_side_by_side(tmp_path: Path) -> None:
    path = benchmark(tmp_path, [point_value(0.2)])
    done = compare_benchmark(
        path, tmp_path / "runs", mesher=MESHER, backends={"a": FIELD, "b": OFFSET}
    )
    assert done.passed, done.issues
    assert done.result is not None
    conforms(done.result)
    assert [(b["name"], b["status"], b["directory"]) for b in done.result["backends"]] == [
        ("a", "passed", "a"),
        ("b", "passed", "b"),
    ]
    (rule,) = done.result["rules"]
    assert rule["by_backend"] == {"a": [2.0], "b": [2.25]}
    assert rule["spread"] == [0.25] and rule["measured"] == "values"
    record = json.loads((tmp_path / "runs" / "comparison.json").read_text("utf-8"))
    assert record == done.result
    assert (tmp_path / "runs" / "a" / "level-1" / "run.json").is_file()
    assert (tmp_path / "runs" / "b" / "level-1" / "run.json").is_file()
    markdown = (tmp_path / "runs" / "comparison.md").read_text("utf-8")
    assert "| Level | a | b | Spread |" in markdown
    assert "| 1 | 2.0 | 2.25 | 0.25 |" in markdown
    assert (tmp_path / "runs" / "comparison.html").read_text("utf-8").startswith("<!DOCTYPE html>")


def test_a_backend_failing_the_rules_fails_the_comparison(tmp_path: Path) -> None:
    path = benchmark(tmp_path, [point_value(0.01)])
    done = compare_benchmark(
        path, tmp_path / "runs", mesher=MESHER, backends={"a": FIELD, "b": OFFSET}
    )
    assert done.result is not None and not done.passed
    conforms(done.result)
    assert [b["status"] for b in done.result["backends"]] == ["passed", "failed"]
    assert [(i.code, i.message.split(":")[0]) for i in done.issues] == [("verify.rule_failed", "b")]


def test_the_largest_differences_from_a_profile_are_compared(tmp_path: Path) -> None:
    along = {"name": "t_along_x", "field": "temperature", "location": "Table 1"}
    source = {"authors": ["A"], "title": "T", "publication": "J", "year": 2000}
    rule = {"rule": "profile", "profile": "t_along_x", "tolerance": 0.3, "reason": "r"}
    path = benchmark(
        tmp_path,
        [rule],
        published={
            "source": source,
            "profiles": [{**along, "points": [[0, 0, 0], [0.5, 0, 0]], "values": [1, 1.5]}],
        },
    )
    done = compare_benchmark(
        path, tmp_path / "runs", mesher=MESHER, backends={"a": FIELD, "b": OFFSET}
    )
    assert done.passed, done.issues
    assert done.result is not None
    conforms(done.result)
    (found,) = done.result["rules"]
    assert (found["subject"], found["measured"], found["expected"]) == ("t_along_x", "errors", None)
    assert found["by_backend"] == {"a": [0.0], "b": [0.25]} and found["spread"] == [0.25]


def test_rates_are_compared_between_levels(tmp_path: Path) -> None:
    rule = {"rule": "max_error", "field": "temperature", "norm": "nodal", "tolerance": 1}
    path = benchmark(
        tmp_path,
        [{**rule, "reason": "r"}],
        published=None,
        exact={"temperature": "1 + x"},
        refinement={"pointer": "/mesh/size", "values": [0.5, 0.25]},
    )
    done = compare_benchmark(
        path, tmp_path / "runs", mesher=MESHER, backends={"a": FIELD, "b": OFFSET}
    )
    assert done.passed, done.issues
    assert done.result is not None
    (rule,) = done.result["rules"]
    assert rule["by_backend"] == {"a": [0.0, 0.0], "b": [0.25, 0.25]}
    assert rule["spread"] == [0.25, 0.25]


def test_an_invalid_benchmark_runs_nowhere(tmp_path: Path) -> None:
    path = benchmark(tmp_path, [point_value(0.01)], case="missing.yaml")
    done = compare_benchmark(
        path, tmp_path / "runs", mesher=MESHER, backends={"a": FIELD, "b": OFFSET}
    )
    assert done.result is None
    assert {i.code for i in done.issues} == {"verify.invalid_benchmark"}
    assert not (tmp_path / "runs").exists()


def test_two_backends_are_needed(tmp_path: Path) -> None:
    path = benchmark(tmp_path, [point_value(0.01)])
    done = compare_benchmark(path, tmp_path / "runs", mesher=MESHER, backends={"a": FIELD})
    assert done.result is None
    assert [i.code for i in done.issues] == ["compare.backends_required"]
    assert not (tmp_path / "runs").exists()


def test_the_directory_must_be_new(tmp_path: Path) -> None:
    path = benchmark(tmp_path, [point_value(0.2)])
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "other").write_text("", "utf-8")
    with pytest.raises(RunDirectoryNotEmpty):
        compare_benchmark(
            path, tmp_path / "runs", mesher=MESHER, backends={"a": FIELD, "b": OFFSET}
        )


def test_the_report_is_a_function_of_the_record(tmp_path: Path) -> None:
    path = benchmark(tmp_path, [point_value(0.2)])
    done = compare_benchmark(
        path, tmp_path / "runs", mesher=MESHER, backends={"a": FIELD, "b": OFFSET}
    )
    assert done.result is not None
    markdown, html = render_comparison(done.result)
    assert markdown == (tmp_path / "runs" / "comparison.md").read_text("utf-8")
    assert html == (tmp_path / "runs" / "comparison.html").read_text("utf-8")


def test_a_backend_name_must_be_a_plain_folder(tmp_path: Path) -> None:
    path = benchmark(tmp_path, [point_value(0.2)])
    for name in ("comparison.json", "a/b"):
        done = compare_benchmark(
            path, tmp_path / "runs", mesher=MESHER, backends={name: FIELD, "b": OFFSET}
        )
        assert [i.code for i in done.issues] == ["compare.backends_required"]
    assert not (tmp_path / "runs").exists()


def test_rules_of_one_field_are_told_apart(tmp_path: Path) -> None:
    rule = {"rule": "max_error", "field": "temperature", "tolerance": 1, "reason": "r"}
    path = benchmark(
        tmp_path,
        [{**rule, "norm": "nodal"}, {**rule, "norm": "l2", "time": 0}],
        published=None,
        exact={"temperature": "1 + x"},
    )
    done = compare_benchmark(
        path, tmp_path / "runs", mesher=MESHER, backends={"a": FIELD, "b": OFFSET}
    )
    assert done.result is not None
    assert [(r["norm"], r["time"]) for r in done.result["rules"]] == [("nodal", None), ("l2", 0)]
    markdown = (tmp_path / "runs" / "comparison.md").read_text("utf-8")
    assert "### max\\_error: temperature (nodal norm)" in markdown
    assert "### max\\_error: temperature (l2 norm, at t = 0 s)" in markdown


def test_a_rate_no_backend_measured_says_so() -> None:
    from omsys.pipeline.internal.comparison import render_comparison

    verification = {
        "levels": [{"value": 0.5, "status": "refused", "cells": None}],
        "rules": [{"status": "failed"}],
    }
    backends = [
        {
            "name": n,
            "engine": None,
            "status": "failed",
            "directory": n,
            "verification": verification,
        }
        for n in ("a", "b")
    ]
    rule: dict[str, Any] = {
        "rule": "temporal_rate",
        "block": "plate",
        "subject": "temperature",
        "norm": "l2",
        "component": None,
        "time": None,
        "measured": "rates",
        "expected": 2,
        "by_backend": {"a": [], "b": []},
        "spread": [],
    }
    record = {"title": "t", "benchmark": "b.yaml", "backends": backends, "rules": [rule]}
    markdown, _ = render_comparison(record)
    assert "Each backend's rates. a failed, b failed. Expected rate: 2." in markdown
    assert "temperature (on plate, l2 norm)" in markdown
    assert "No backend measured it." in markdown
    assert "| `a` | - | failed | `a` | refused |" in markdown
