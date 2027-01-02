"""Tests for the command-line interface and its JSON output (ADR 0044, ADR 0050)."""

import json
from importlib.resources import files
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.cli import main
from omsys.model.errors import registered_codes


def output_schema() -> dict[str, Any]:
    text = files("omsys.cli").joinpath("schemas", "output-v1.schema.json").read_text("utf-8")
    schema: dict[str, Any] = json.loads(text)
    return schema


def test_output_schema_is_valid() -> None:
    Draft202012Validator.check_schema(output_schema())


def test_errors_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["errors", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    assert document["command"] == "errors"
    assert document["ok"] is True
    assert document["issues"] == []
    assert [c["code"] for c in document["result"]["codes"]] == [c.code for c in registered_codes()]


def test_errors_text(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["errors"]) == 0
    out = capsys.readouterr().out
    for code in registered_codes():
        assert code.code in out


def test_output_schema_rejects_a_bad_issue() -> None:
    document = {
        "output": "omsys-output/v1",
        "omsys": "0",
        "command": "check",
        "ok": False,
        "result": None,
        "issues": [{"code": "Not A Code", "severity": "error", "pointer": "", "message": "x"}],
    }
    assert not Draft202012Validator(output_schema()).is_valid(document)


def test_every_issue_fits_the_output_schema() -> None:
    from pathlib import Path

    from omsys.cli import output_document
    from omsys.model.validation import validate_case_text

    validator = Draft202012Validator(output_schema())
    cases = Path(__file__).parent / "model" / "cases"
    paths = sorted((cases / "invalid").iterdir()) + sorted((cases / "rejected").iterdir())
    for path in paths:
        result = validate_case_text(path.read_text("utf-8"), strict=True, directory=path.parent)
        document = output_document("check", None, result.issues)
        validator.validate(document)
        assert document["ok"] is False


def test_errors_lists_the_codes_of_every_layer(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["errors"]) == 0
    out = capsys.readouterr().out
    assert "schema.unknown_key" in out
    assert "backend.unsupported_physics" in out


def test_errors_reference_page_is_up_to_date() -> None:
    from pathlib import Path

    from omsys.model.errors import render_errors_markdown

    page = Path(__file__).resolve().parents[1] / "docs" / "reference" / "errors.md"
    assert page.read_text("utf-8") == render_errors_markdown(), "run `pixi run reference-docs`"


# --- every command, through main(), validated against the output schema ------------------

import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from omsys.cli import commands, components  # noqa: E402
from omsys.pipeline.internal.run import Component  # noqa: E402
from omsys.pipeline.internal.runner import Environment  # noqa: E402

HERE = Path(__file__).parent
FAKES = Environment("test", variables={"PYTHONPATH": str(HERE / "pipeline")})
CASE = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [10 cm, 10 cm]}
mesh: {generator: gmsh, size: 1 cm}
materials: {steel: {conductivity: 45 W/(m*K)}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 20 degC}
"""


BALANCED = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 1}
materials: {steel: {conductivity: 1 W/(m*K)}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 1 K}
      - {boundary: xmax, type: heat_flux, value: 1 W/m^2}
"""
"""The case ReactingBackend's fixture values balance (fake_backend.py)."""


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Use the fake backend and mesher, with default limits, from inside ``tmp_path``."""
    installed = {"fake": Component("fake_backend:FakeBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:FakeMesher", FAKES))
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "case.yaml").write_text(CASE, encoding="utf-8")
    return tmp_path


def call(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    code = main([*argv, "--json"])
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    assert document["ok"] is (code == 0)
    return code, document


def codes(document: dict[str, Any]) -> list[str]:
    return [issue["code"] for issue in document["issues"]]


ELASTIC = [
    ("elastic_without_plane.yaml", [("model.plane_required", "/physics/plate")]),
    (
        "elastic_poisson_ratio_out_of_range.yaml",
        [
            ("material.out_of_range", "/materials/rubber/poisson_ratio"),
            ("material.out_of_range", "/materials/rubber/youngs_modulus"),
        ],
    ),
    (
        "elastic_transient.yaml",
        [
            ("material.missing_property", "/materials/steel"),
            ("model.missing_parameter", "/physics/plate"),
            ("model.missing_parameter", "/physics/plate"),
        ],
    ),
]


@pytest.mark.parametrize(("name", "expected"), ELASTIC)
def test_check_reports_elasticity_codes(
    capsys: pytest.CaptureFixture[str], name: str, expected: list[tuple[str, str]]
) -> None:
    path = Path(__file__).parent / "model" / "cases" / "rejected" / name
    code, document = call(capsys, "check", str(path))
    assert code == 1
    assert [(i["code"], i["pointer"]) for i in document["issues"]] == expected


FLOW = [
    (
        "flow_boundary_without_condition.yaml",
        [("model.boundary_without_condition", "/physics/cavity/boundary_conditions")],
    ),
    (
        "flow_conflicting_velocities.yaml",
        [("model.conflicting_conditions", "/physics/cavity/boundary_conditions/4")],
    ),
    ("flow_without_start.yaml", [("model.missing_parameter", "/physics/cavity")]),
]


@pytest.mark.parametrize(("name", "expected"), FLOW)
def test_check_reports_flow_codes(
    capsys: pytest.CaptureFixture[str], name: str, expected: list[tuple[str, str]]
) -> None:
    path = Path(__file__).parent / "model" / "cases" / "rejected" / name
    code, document = call(capsys, "check", str(path))
    assert code == 1
    assert [(i["code"], i["pointer"]) for i in document["issues"]] == expected


def test_a_backend_without_flow_refuses_it(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = Path(__file__).parent / "model" / "cases" / "valid" / "lid_driven_cavity.yaml"
    assert call(capsys, "check", str(path))[0] == 0
    code, document = call(capsys, "check", str(path), "--backend", "fake")
    assert code == 1
    assert "backend.unsupported_physics" in codes(document)
    (issue,) = [i for i in document["issues"] if i["code"] == "backend.unsupported_physics"]
    assert issue["pointer"] == "/physics/cavity/type"
    code, document = call(capsys, "run", str(path), "--backend", "fake", "--output", "out")
    assert code == 1
    assert document["result"]["status"] == "refused"
    assert "backend.unsupported_physics" in codes(document)
    record = json.loads((fakes / "out" / "run.json").read_text("utf-8"))
    Draft202012Validator(commands.SCHEMAS["run"]()).validate(record)
    assert (fakes / "out" / "report.md").exists()
    code, document = call(capsys, "dry-run", str(path), "--backend", "fake")
    assert code == 1
    assert "backend.unsupported_physics" in codes(document)


def test_schema_command(capsys: pytest.CaptureFixture[str]) -> None:
    for name in ("case", "dynamic_system", "run", "output", "benchmark", "manifest"):
        code, document = call(capsys, "schema", name)
        assert code == 0
        assert document["result"]["schema"] == commands.SCHEMAS[name]()
    code, document = call(capsys, "schema")
    assert document["result"]["name"] == "case"
    code, document = call(capsys, "schema", "mesh")
    assert code == 1
    assert codes(document) == ["cli.unknown_schema"]
    assert document["issues"][0]["alternatives"] == [
        "case",
        "dynamic_system",
        "run",
        "output",
        "benchmark",
        "manifest",
    ]
    assert main(["schema", "output"]) == 0
    assert json.loads(capsys.readouterr().out) == output_schema()


def test_schema_parts(capsys: pytest.CaptureFixture[str]) -> None:
    for name in commands.SCHEMAS:
        code, document = call(capsys, "schema", name, "--at", "")
        assert code == 0
        assert document["result"]["schema"] == commands.SCHEMAS[name]()
    code, document = call(capsys, "schema", "--at", "/physics/any/boundary_conditions/0")
    assert code == 0
    part = document["result"]["schema"]
    Draft202012Validator.check_schema(part)
    whole = commands.SCHEMAS["case"]()
    assert 0 < len(part["$defs"]) < len(whole["$defs"])
    validator = Draft202012Validator(part)
    assert validator.is_valid({"boundary": "xmin", "type": "temperature", "value": "300 K"})
    assert not validator.is_valid({"boundary": "xmin", "type": "frobnicate"})
    code, document = call(capsys, "schema", "--at", "/geometry/diameter")
    assert code == 1
    assert codes(document) == ["cli.unknown_schema_part"]
    assert "/geometry/shape" in document["issues"][0]["alternatives"]


def test_examples_command(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    code, document = call(capsys, "examples")
    assert code == 0
    names = [e["name"] for e in document["result"]["examples"]]
    assert names == ["shape", "parts", "template", "geo_file", "step_file", "oscillator"]
    for name in names:
        code, document = call(capsys, "examples", name)
        assert code == 0
        result = document["result"]
        assert result["directory"] is None
        assert (result["geometry"] is not None) == (name == "geo_file")
        assert main(["examples", name]) == 0
        assert capsys.readouterr().out.startswith(result["case"])

        folder = tmp_path / name
        code, document = call(capsys, "examples", name, "--output", str(folder))
        assert code == 0
        assert (folder / f"{name}.yaml").read_text("utf-8") == result["case"]
        code, document = call(capsys, "check", str(folder / f"{name}.yaml"), "--strict")
        assert code == 0 and document["issues"] == []

        (folder / f"{name}.yaml").write_text("mine", encoding="utf-8")
        code, document = call(capsys, "examples", name, "--output", str(folder))
        assert code == 1
        assert codes(document) == ["cli.file_exists"]
        assert (folder / f"{name}.yaml").read_text("utf-8") == "mine"
    code, document = call(capsys, "examples", "sphere")
    assert code == 1
    assert codes(document) == ["cli.unknown_example"]


def test_catalog_command(capsys: pytest.CaptureFixture[str]) -> None:
    code, document = call(capsys, "catalog")
    assert code == 0
    assert [e["name"] for e in document["result"]["entries"]] == [
        "heat_transfer",
        "hyperelasticity",
        "incompressible_flow",
        "linear_elasticity",
        "plasticity",
        "thermal_flow",
        "weak_form",
    ]
    code, document = call(capsys, "catalog", "heat_transfer")
    assert code == 0
    assert document["result"]["entry"]["name"] == "heat_transfer"
    assert document["result"]["documentation"].startswith("# `heat_transfer`")
    code, document = call(capsys, "catalog", "incompressible_flow")
    assert code == 0  # an entry with no balance follows the schema too
    assert "initial_velocity" in document["result"]["documentation"]
    code, document = call(capsys, "catalog", "heat")
    assert code == 1
    assert codes(document) == ["cli.unknown_physics"]
    assert document["issues"][0]["alternatives"] == [
        "heat_transfer",
        "hyperelasticity",
        "incompressible_flow",
        "linear_elasticity",
        "plasticity",
        "thermal_flow",
        "weak_form",
    ]


def test_backends_command(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, document = call(capsys, "backends")
    assert code == 0
    (backend,) = document["result"]["backends"]
    assert backend["available"] is True
    assert backend["manifest"]["name"] == "fake"
    (mesher,) = document["result"]["meshers"]
    assert mesher["available"] is True
    assert mesher["name"] == mesher["manifest"]["name"] == "fake_mesher"


def test_unavailable_backend_is_a_warning(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = Environment("gone", python=(str(fakes / "no-python"),))
    monkeypatch.setattr(
        components, "backends", lambda: {"gone": Component("fake_backend:FakeBackend", missing)}
    )
    code, document = call(capsys, "backends")
    assert code == 0
    assert document["result"]["backends"][0]["available"] is False
    assert codes(document) == ["cli.backend_unavailable"]
    assert document["issues"][0]["severity"] == "warning"
    code, document = call(capsys, "check", "case.yaml", "--backend", "gone")
    assert code == 1
    assert codes(document) == ["cli.backend_unavailable"]
    assert document["issues"][0]["severity"] == "error"


def test_check_command(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, document = call(capsys, "check", "case.yaml")
    assert code == 0
    result = document["result"]
    assert result["valid"] is True
    assert result["analysis"] == "steady"
    assert result["physics"] == {"body": "heat_transfer"}
    assert result["backend"] is None
    assert {
        "pointer": "/physics/body/boundary_conditions/0/value",
        "dimension": "temperature",
        "as_written": "20 degC",
        "si": 293.15,
        "si_unit": "K",
    } in result["values"]
    code, document = call(capsys, "check", "case.yaml", "--backend", "fake")
    assert code == 0
    assert document["result"]["backend"] == {"name": "fake", "accepted": True}
    assert not (fakes / "runs").exists()  # nothing is meshed or run


def test_check_reports_case_errors(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (fakes / "bad.yaml").write_text(CASE.replace("conductivity", "conductivty"), "utf-8")
    code, document = call(capsys, "check", "bad.yaml")
    assert code == 1
    assert document["result"]["valid"] is False
    assert codes(document) == ["material.missing_property"]
    code, document = call(capsys, "check", "missing.yaml")
    assert code == 1
    assert document["result"] is None
    assert codes(document) == ["cli.file_not_found"]


def test_check_against_a_backend_applies_the_limits(
    fakes: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (fakes / "big.yaml").write_text(CASE + "resources: {ranks: 4}\n", "utf-8")
    (fakes / "no-config.toml").write_text("[limits]\nranks = 2\n", "utf-8")
    code, document = call(capsys, "check", "big.yaml", "--backend", "fake")
    assert code == 1
    assert "limits.ranks_exceeded" in codes(document)
    assert document["result"]["backend"]["accepted"] is False
    (fakes / "no-config.toml").write_text("[limits\n", "utf-8")
    code, document = call(capsys, "check", "case.yaml", "--backend", "fake")
    assert codes(document) == ["config.invalid_toml"]


def test_requested_wall_time_is_checked_against_the_limits(
    fakes: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (fakes / "no-config.toml").write_text('[limits]\nwall_time = "1 h"\n', "utf-8")
    code, document = call(capsys, "check", "case.yaml", "--backend", "fake", "--wall-time", "2 h")
    assert code == 1
    assert codes(document) == ["limits.wall_time_exceeded"]
    code, document = call(capsys, "check", "case.yaml", "--backend", "fake", "--wall-time", "5 min")
    assert code == 0, document
    code, document = call(capsys, "run", "case.yaml", "--wall-time", "2 h")
    assert codes(document) == ["limits.wall_time_exceeded"]
    assert document["result"]["status"] == "refused"
    code, document = call(capsys, "run", "case.yaml", "--wall-time", "-3 s")
    assert codes(document) == ["cli.invalid_wall_time"]
    code, document = call(capsys, "run", "case.yaml", "--wall-time", "3 m")
    assert codes(document) == ["cli.invalid_wall_time"]  # metres are not a time
    code, document = call(capsys, "run", "case.yaml", "--wall-time", "7200")
    assert codes(document) == ["limits.wall_time_exceeded"]  # a plain number is seconds
    code, document = call(capsys, "run", "case.yaml", "--wall-time", "600")
    assert code == 0, document
    code, document = call(capsys, "check", "case.yaml", "--wall-time", "soon")
    assert codes(document) == ["cli.invalid_wall_time"]  # checked without --backend too


def test_failed_verify_leaves_no_default_directory(
    fakes: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (fakes / "bench.yaml").write_text("benchmark: nope\n", "utf-8")
    code, document = call(capsys, "verify", "bench.yaml")
    assert code == 1
    assert set(codes(document)) == {"verify.invalid_benchmark"}
    assert not (fakes / "runs" / "bench-1").exists()


def test_backends_that_do_not_answer_are_timed_out(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    silent = {"silent": Component("fake_backend:SilentBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(silent))
    monkeypatch.setattr(commands, "QUERY_TIMEOUT", 1.0)
    code, document = call(capsys, "check", "case.yaml", "--backend", "silent")
    assert code == 1
    assert codes(document) == ["cli.backend_unavailable"]
    assert "stopped" in document["issues"][0]["message"]


def test_default_run_directories_are_claimed_once(fakes: Path) -> None:
    first = commands.default_run_directory(Path("case.yaml"))
    second = commands.default_run_directory(Path("case.yaml"))
    assert (first.name, second.name) == ("case-1", "case-2")
    assert first.is_dir() and second.is_dir()


def test_unknown_backend(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for command in ("check", "run"):
        code, document = call(capsys, command, "case.yaml", "--backend", "nope")
        assert code == 1
        assert codes(document) == ["cli.unknown_backend"]
        assert document["issues"][0]["alternatives"] == ["fake"]
    assert not (fakes / "runs").exists()


def test_backend_is_required_when_several_are_installed(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    two = {n: Component("fake_backend:FakeBackend", FAKES) for n in ("a", "b")}
    monkeypatch.setattr(components, "backends", lambda: dict(two))
    code, document = call(capsys, "run", "case.yaml")
    assert code == 1
    assert codes(document) == ["cli.backend_required"]
    assert not (fakes / "runs").exists()


def test_run_and_report_commands(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, document = call(capsys, "run", "case.yaml")
    assert code == 0
    result = document["result"]
    assert result == {
        "status": "succeeded",
        "directory": str(fakes / "runs" / "case-1"),
        "record": "run.json",
        "report": {"markdown": "report.md", "html": "report.html"},
        # The fake backend reports no solves and writes no field to check.
        "checks": [
            {"check": "convergence", "physics": None, "status": "not_checked"},
            {"check": "balance", "physics": "body", "status": "not_checked"},
        ],
        # The material says nothing of the temperatures its properties are given for.
        "assumptions": [
            {"assumption": name, "physics": "body", "status": "not_evaluated"}
            for name in ("below_highest_temperature", "above_lowest_temperature")
        ],
        # No benchmark covers a fake, and nothing else was done either.
        "credibility": {
            "failed": [],
            "warning": [],
            "not_evaluated": [
                "convergence",
                "balance of body",
                "below_highest_temperature of body",
                "above_lowest_temperature of body",
                "mesh_quality",
                "mesh_study",
                "other_engine",
                "benchmarks",
                "validation",
            ],
            "passed": [],
        },
        "backend": "fake",
        "selection": None,  # the backend was not chosen by omsys: it is the only one
        "attempts": None,  # no --retry-alternatives
        "checkpoint": None,
        "continued_from": None,  # no --continue
        "blocks": None,  # not a coupled case
    }
    record = json.loads((fakes / "runs" / "case-1" / "run.json").read_text("utf-8"))
    assert record["status"] == result["status"]

    code, document = call(capsys, "run", "case.yaml")  # the next free directory
    assert document["result"]["directory"] == str(fakes / "runs" / "case-2")

    code, document = call(capsys, "run", "case.yaml", "--output", "runs/case-1")
    assert code == 1
    assert codes(document) == ["run.directory_not_empty"]

    (fakes / "runs" / "case-1" / "report.md").unlink()
    code, document = call(capsys, "report", "runs/case-1")
    assert code == 0
    assert (fakes / "runs" / "case-1" / "report.md").is_file()
    code, document = call(capsys, "report", "runs")
    assert code == 1
    assert codes(document) == ["run.record_unreadable"]


BENCHMARK = """\
benchmark: omsys-benchmark/v1
title: fake
problem: a test
source: a test
case: case.yaml
exact: {temperature: "293.15"}
refinement: {pointer: /mesh/size, values: [1 cm, 0.5 cm]}
rules:
  - {rule: convergence_rate, field: temperature, norm: l2, expected: 2, tolerance: 0.1,
     reason: a test}
"""


# Benchmarks of the other rules, measured on fixture values (fake_backend.FieldBackend).
SINGLE_RUN = """\
benchmark: omsys-benchmark/v1
title: single run
problem: a test
source: a test
case: case.yaml
exact: {temperature: "1 + x"}
rules:
  - {rule: max_error, field: temperature, norm: nodal, tolerance: 1e-12, reason: a test}
  - {rule: max_error, field: temperature, norm: l2, tolerance: 1e-12, time: 5,
     reason: a step the file does not have}
"""
TEMPORAL = """\
benchmark: omsys-benchmark/v1
title: time steps
problem: a test
source: a test
case: transient.yaml
exact: {temperature: "1 + x"}
refinement: {pointer: /solver/time/step, values: [0.2 s, 0.1 s]}
rules:
  - {rule: temporal_rate, field: temperature, norm: l2, expected: 2, tolerance: 1e-9,
     reason: a test}
"""
PUBLISHED = """\
benchmark: omsys-benchmark/v1
title: published value
problem: a test
source: a test
case: case.yaml
published:
  source: {authors: [A. Author], title: Values, publication: J. Tests 1, year: 2000}
  values:
    - {name: t_at_b, field: temperature, point: [1, 0, 0], value: 2.0, location: Table 1}
rules:
  - {rule: point_value, value: t_at_b, tolerance: 1e-12, reason: a test}
"""
TRANSIENT = (
    CASE.replace(
        "{conductivity: 45 W/(m*K)}", "{conductivity: 45, density: 1, specific_heat: 1}"
    ).replace("material: steel\n", "material: steel\n    initial_temperature: 1 K\n")
    + "solver: {time: {end: 1 s, step: 0.1 s, scheme: bdf2}}\n"
)


PROFILE = """\
benchmark: omsys-benchmark/v1
title: published profile
problem: a test
source: a test
case: case.yaml
published:
  source: {authors: [A. Author], title: Values, publication: J. Tests 1, year: 2000}
  profiles:
    - {name: t_along_x, field: temperature, points: [[0.5, 0, 0], [1, 0, 0]],
       values: [1.5, 2.25], location: Table 1}
rules:
  - {rule: profile, profile: t_along_x, tolerance: 0.5, reason: a test}
"""


def write_rule_benchmarks(directory: Path) -> None:
    """Write SINGLE_RUN, TEMPORAL, PUBLISHED and PROFILE, with their cases, into ``directory``."""
    (directory / "single.yaml").write_text(SINGLE_RUN, encoding="utf-8")
    (directory / "temporal.yaml").write_text(TEMPORAL, encoding="utf-8")
    (directory / "transient.yaml").write_text(TRANSIENT, encoding="utf-8")
    (directory / "published.yaml").write_text(PUBLISHED, encoding="utf-8")
    (directory / "profile.yaml").write_text(PROFILE, encoding="utf-8")


def test_verify_reports_every_kind_of_rule(
    fakes: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = {"field": Component("fake_backend:FieldBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    write_rule_benchmarks(fakes)
    code, document = call(capsys, "verify", "single.yaml")
    assert code == 1
    rules = document["result"]["rules"]
    assert [(r["rule"], r["norm"], r["status"], r["time"]) for r in rules] == [
        ("max_error", "nodal", "passed", None),
        ("max_error", "l2", "failed", 5),
    ]
    assert rules[0]["errors"] == [0.0] and rules[1]["errors"] == [None]
    assert codes(document) == ["verify.unsupported_result", "verify.rule_failed"]
    assert [level["value"] for level in document["result"]["levels"]] == [None]

    code, document = call(capsys, "verify", "temporal.yaml")
    assert code == 0, document["issues"]
    (rule,) = document["result"]["rules"]
    assert rule["rule"] == "temporal_rate" and rule["rates"] == pytest.approx([2])

    assert main(["verify", "single.yaml", "-o", "runs/text"]) == 1
    out = capsys.readouterr().out
    assert "level-1: succeeded, 2 cells\n" in out
    assert "passed: temperature nodal error ≤ 1e-12: 0" in out
    assert "failed: temperature l2 error at t = 5 s ≤ 1e-12: -" in out
    assert main(["verify", "temporal.yaml", "-o", "runs/text-2"]) == 0
    assert "passed: temperature l2 rate in time 2 ± 1e-09: 2.000" in capsys.readouterr().out

    code, document = call(capsys, "verify", "published.yaml")
    assert code == 0, document["issues"]
    (rule,) = document["result"]["rules"]
    assert (rule["rule"], rule["values"], rule["errors"]) == ("point_value", [2.0], [0.0])
    assert main(["verify", "published.yaml", "-o", "runs/text-3"]) == 0
    assert "passed: temperature at t_at_b, 2 within 1e-12 relative: 2" in capsys.readouterr().out

    code, document = call(capsys, "verify", "profile.yaml")
    assert code == 0, document["issues"]
    (rule,) = document["result"]["rules"]
    assert (rule["rule"], rule["values"], rule["errors"]) == ("profile", [[1.5, 2.0]], [0.25])
    assert main(["verify", "profile.yaml", "-o", "runs/text-4"]) == 0
    assert "passed: temperature along t_along_x ≤ 0.5: 0.25" in capsys.readouterr().out


def test_check_resolves_parameters(capsys: pytest.CaptureFixture[str]) -> None:
    cases = Path(__file__).parent / "model" / "cases"
    code, document = call(capsys, "check", str(cases / "valid" / "parameters.yaml"))
    assert code == 0 and document["issues"] == []
    assert document["result"]["valid"] is True
    sizes = [v for v in document["result"]["values"] if v["pointer"] == "/mesh/size"]
    assert sizes[0]["as_written"] == "5 mm" and sizes[0]["si"] == 0.005
    code, document = call(capsys, "check", str(cases / "rejected" / "parameter_undefined.yaml"))
    assert code == 1
    assert codes(document) == ["parameter.undefined", "parameter.unused"]


def test_check_reads_material_files(capsys: pytest.CaptureFixture[str]) -> None:
    cases = Path(__file__).parent / "model" / "cases"
    code, document = call(capsys, "check", str(cases / "valid" / "material_file.yaml"))
    assert code == 0 and document["issues"] == []
    values = [v for v in document["result"]["values"] if v["pointer"].startswith("/materials")]
    assert [(v["pointer"], v["si"]) for v in values] == [("/materials/steel/conductivity", 45)]
    code, document = call(capsys, "check", str(cases / "rejected" / "material_file_missing.yaml"))
    assert code == 1
    assert [(i["code"], i["pointer"]) for i in document["issues"]] == [
        ("material.file_not_found", "/materials/steel/$ref")
    ]


def test_verify_command(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (fakes / "bench.yaml").write_text(BENCHMARK, encoding="utf-8")
    # The fake mesher does not refine and the fake backend writes no real result: the
    # rule fails, and the document says why.
    code, document = call(capsys, "verify", "bench.yaml")
    assert code == 1
    result = document["result"]
    assert result["status"] == "failed"
    assert result["directory"] == str(fakes / "runs" / "bench-1")
    assert [level["directory"] for level in result["levels"]] == ["level-1", "level-2"]
    assert [level["value"] for level in result["levels"]] == ["1 cm", "0.5 cm"]
    assert result["rules"][0]["status"] == "failed"
    assert "verify.not_refined" in codes(document)
    assert codes(document)[-1] == "verify.rule_failed"
    assert (fakes / "runs" / "bench-1" / "level-2" / "run.json").is_file()

    code, document = call(capsys, "verify", "bench.yaml", "-o", "runs/bench-1")
    assert code == 1 and codes(document) == ["run.directory_not_empty"]
    code, document = call(capsys, "verify", "missing.yaml")
    assert code == 1 and codes(document) == ["cli.file_not_found"]
    assert "benchmark file" in document["issues"][0]["message"]
    (fakes / "bad.yaml").write_text("benchmark: omsys-benchmark/v1\n", "utf-8")
    code, document = call(capsys, "verify", "bad.yaml")
    assert code == 1 and set(codes(document)) == {"verify.invalid_benchmark"}
    assert document["result"] is None
    code, document = call(capsys, "verify", "bench.yaml", "--backend", "nope")
    assert codes(document) == ["cli.unknown_backend"]

    assert main(["verify", "bench.yaml", "-o", "text"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("failed: fake\n")
    assert "level-1: succeeded, 2 cells (1 cm)" in out
    assert "failed: temperature l2 rate 2 ± 0.1: not measured" in out


def test_failed_run_exits_with_issues(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (fakes / "bad.yaml").write_text("schema: omsys/v0.1\n", "utf-8")
    code, document = call(capsys, "run", "bad.yaml", "-o", "out")
    assert code == 1
    assert document["result"]["status"] == "invalid"
    assert (fakes / "out" / "run.json").is_file()


def test_usage_errors(capsys: pytest.CaptureFixture[str]) -> None:
    for argv in (("run",), ("nope",), ("check", "a.yaml", "--bogus")):
        code, document = call(capsys, *argv)
        assert code == 2
        assert document["command"] == "omsys"
        assert document["result"] is None
        assert codes(document) == ["cli.usage"]
    assert main(["run"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "required" in captured.err


def test_text_output(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", "case.yaml"]) == 0
    assert "valid, steady body (heat_transfer)" in capsys.readouterr().out
    assert main(["run", "case.yaml"]) == 0
    assert f"succeeded: {fakes / 'runs' / 'case-1'}" in capsys.readouterr().out
    assert main(["catalog", "nope"]) == 1
    assert "error: cli.unknown_physics" in capsys.readouterr().err


def test_output_schema_is_closed_for_every_command() -> None:
    validator = Draft202012Validator(output_schema())
    base = {"output": "omsys-output/v1", "omsys": "0", "ok": True, "issues": []}
    assert not validator.is_valid({**base, "command": "frobnicate", "result": None})
    assert not validator.is_valid({**base, "command": "run", "result": {"status": "done"}})
    assert not validator.is_valid({**base, "command": "omsys", "result": {}})
    # Every command's result is null when it stopped on an unexpected error.
    for command in ("errors", "schema", "catalog", "backends", "check", "run", "report"):
        assert validator.is_valid({**base, "command": command, "result": None})
        assert not validator.is_valid({**base, "command": command, "result": {"x": 1}})


def test_module_entry_point_runs(tmp_path: Path) -> None:
    import subprocess

    done = subprocess.run(
        [sys.executable, "-m", "omsys.cli", "catalog", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    Draft202012Validator(output_schema()).validate(json.loads(done.stdout))


def test_unexpected_error_is_a_coded_document(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert call(capsys, "run", "case.yaml")[0] == 0
    import omsys.pipeline.internal.report as report

    def full(*args: Any, **kwargs: Any) -> Any:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(report, "write_report", full)
    monkeypatch.setattr("omsys.pipeline.internal.run.write_report", full)
    code, document = call(capsys, "report", "runs/case-1")
    assert code == 1
    assert document["command"] == "report"
    assert document["result"] is None
    assert codes(document) == ["cli.unexpected_error"]
    assert "No space left on device" in document["issues"][0]["message"]


def test_interrupt_exits_130(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def interrupted(*args: Any) -> Any:
        raise KeyboardInterrupt

    monkeypatch.setattr(commands, "catalog", interrupted)
    assert main(["catalog", "--json"]) == 130
    document = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    assert codes(document) == ["run.interrupted"]


def test_every_cli_code_is_produced_by_a_test() -> None:
    tested = {
        "cli.file_not_found",
        "cli.unknown_backend",
        "cli.invalid_backend",
        "cli.backend_required",
        "cli.backend_unavailable",
        "cli.unknown_physics",
        "cli.unknown_schema",
        "cli.unknown_schema_part",
        "cli.unknown_example",
        "cli.file_exists",
        "cli.unexpected_error",
        "cli.mcp_unavailable",
        "cli.usage",
        "cli.invalid_wall_time",
    }
    assert {c.code for c in registered_codes() if c.code.startswith("cli.")} == tested


def test_mcp_without_the_mcp_package(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "omsys.cli.mcp", None)  # import fails
    assert main(["mcp"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""  # stdout belongs to the MCP client
    assert "error: cli.mcp_unavailable" in captured.err


def test_fenicsx_environment_gets_its_mpi_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MPIR_CVAR_CH4_NETMOD", raising=False)
    fenicsx = components.backends()["fenicsx"]
    assert fenicsx.environment.variables == {"MPIR_CVAR_CH4_NETMOD": "ofi"}


def test_check_refuses_another_platform_or_character(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = {
        "elsewhere": Component("fake_backend:ElsewhereBackend", FAKES),
        "hyperbolic": Component("fake_backend:HyperbolicBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    case = str(fakes / "case.yaml")
    code, document = call(capsys, "check", case, "--backend", "elsewhere")
    assert code == 1
    issue, summary = document["issues"]
    assert (issue["code"], issue["pointer"]) == ("backend.unsupported_platform", "")
    assert issue["alternatives"] in (["win-64"], ["linux-64"])
    # Neither installed backend can run the case, so the summary names none.
    assert (summary["code"], summary.get("alternatives")) == ("backend.cannot_run", None)
    code, document = call(capsys, "check", case, "--backend", "hyperbolic")
    assert code == 1
    assert [(i["code"], i["pointer"], i.get("alternatives", [])) for i in document["issues"]] == [
        ("backend.unsupported_character", "/physics/body", ["nonlinear"]),
        ("backend.unsupported_character", "/physics/body", ["hyperbolic"]),
        ("backend.cannot_run", "", []),
    ]
    assert main(["backends"]) == 0
    out = capsys.readouterr().out
    assert "platforms: win-64" in out or "platforms: linux-64" in out
    assert "characters: nonlinear; hyperbolic" in out


def test_a_refusal_names_the_backends_that_can_run_the_case(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = {
        "serial": Component("fake_backend:FakeBackend", FAKES),
        "parallel": Component("fake_backend:ParallelBackend", FAKES),
        "elsewhere": Component("fake_backend:ElsewhereBackend", FAKES),
        "gone": Component("fake_backend:FakeBackend", Environment("gone", python=("/nowhere",))),
        "exiting": Component("fake_backend:ExitingBackend", FAKES),
        "broken": Component("fake_backend:BrokenManifestBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    config = fakes / "config.toml"
    config.write_text("[limits]\nranks = 8\n", encoding="utf-8")
    monkeypatch.setenv("OMSYS_CONFIG", str(config))
    case = fakes / "two_ranks.yaml"
    case.write_text(CASE + "resources: { ranks: 2 }\n", encoding="utf-8")
    expected = [
        ("backend.unsupported_resources", "/resources/ranks", []),
        ("backend.cannot_run", "", ["parallel"]),
    ]

    code, document = call(capsys, "check", str(case), "--backend", "serial")
    assert code == 1
    assert [
        (i["code"], i["pointer"], i.get("alternatives", [])) for i in document["issues"]
    ] == expected
    assert document["issues"][1]["fix"] == "choose the backend `parallel`"
    assert document["issues"][1]["found"] == "serial"

    code, document = call(capsys, "run", str(case), "--backend", "serial", "--output", "out")
    assert code == 1
    assert document["result"]["status"] == "refused"
    assert [
        (i["code"], i["pointer"], i.get("alternatives", [])) for i in document["issues"]
    ] == expected
    record = json.loads((Path(document["result"]["directory"]) / "run.json").read_text("utf-8"))
    assert [(i["code"], i.get("alternatives", [])) for i in record["issues"]] == [
        (code, alternatives) for code, _, alternatives in expected
    ]

    code, document = call(capsys, "check", str(case), "--backend", "parallel")
    assert code == 0, document["issues"]


def test_compare_runs_a_benchmark_on_each_backend(
    fakes: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = {
        "a": Component("fake_backend:FieldBackend", FAKES),
        "b": Component("fake_backend:OffsetFieldBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    write_rule_benchmarks(fakes)
    code, document = call(capsys, "compare", "published.yaml", "-o", "runs/both")
    assert code == 1  # b is 0.25 off the published value, beyond the rule's tolerance
    result = document["result"]
    assert [(b["name"], b["status"]) for b in result["backends"]] == [
        ("a", "passed"),
        ("b", "failed"),
    ]
    assert result["rules"][0]["spread"] == [0.25]
    assert codes(document) == ["verify.rule_failed"]
    assert (fakes / "runs" / "both" / "comparison.md").is_file()

    code, document = call(capsys, "compare", "published.yaml", "--backend", "a")
    assert code == 1 and codes(document) == ["compare.backends_required"]
    code, document = call(capsys, "compare", "published.yaml", "--backend", "a", "--backend", "a")
    assert codes(document) == ["compare.backends_required"]
    code, document = call(capsys, "compare", "published.yaml", "--backend", "c", "--backend", "a")
    assert codes(document) == ["cli.unknown_backend"]
    assert not (fakes / "runs" / "published-1").exists()

    assert main(["compare", "published.yaml", "-o", "runs/text"]) == 1
    out = capsys.readouterr().out
    assert "  a (none): passed\n  b (none): failed\n" in out
    assert "point_value t_at_b: spread of the values 0.25" in out


@pytest.fixture
def field_run(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Path:
    """A run of FieldBackend on SquareMesher: T = 1 + x, written by the fixture."""
    installed = {"field": Component("fake_backend:FieldBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SquareMesher", FAKES))
    code, document = call(capsys, "run", "case.yaml", "-o", "runs/field")
    assert code == 0, document["issues"]
    return fakes / "runs" / "field"


def test_query_answers_each_kind(field_run: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run = str(field_run)
    code, document = call(capsys, "query", run, "contents")
    assert code == 0
    result = document["result"]
    assert result["status"] == "succeeded"
    assert [(f["field"], f["rank"], f["unit"], f["times"]) for f in result["fields"]] == [
        ("temperature", "scalar", "K", [0.0])
    ]
    assert [r["name"] for r in result["regions"]] == ["domain", "xmax", "xmin", "ymax", "ymin"]

    code, document = call(capsys, "query", run, "stats", "temperature")
    assert code == 0
    result = document["result"]
    assert (result["region"], result["nodes"], result["measure"]) == (None, 4, pytest.approx(1))
    (row,) = result["statistics"]
    assert (row["min"], row["max"], row["mean"]) == (1, 2, pytest.approx(1.5))
    assert row["min_at"][0] == 0 and row["max_at"][0] == 1

    for region, measure, value in [("xmax", 1, 2), ("xmin", 1, 1), ("ymin", 1, 1.5)]:
        code, document = call(capsys, "query", run, "integral", "temperature", "--region", region)
        assert code == 0
        result = document["result"]
        assert (result["region_kind"], result["measure_unit"], result["integral_unit"]) == (
            "boundary",
            "m",
            "K*m",
        )
        assert result["measure"] == pytest.approx(measure)
        assert result["integrals"] == [{"component": "value", "value": pytest.approx(value)}]

    code, document = call(
        capsys, "query", run, "stats", "temperature", "--region", "domain", "--time", "0"
    )
    assert code == 0 and document["result"]["statistics"][0]["mean"] == pytest.approx(1.5)

    code, document = call(capsys, "query", run, "probe", "temperature", "--point", "0.25", "0.5")
    assert code == 0
    assert document["result"]["point"] == [0.25, 0.5, 0]
    assert document["result"]["values"] == [{"component": "value", "value": pytest.approx(1.25)}]

    code, document = call(
        capsys,
        *("query", run, "probe", "temperature"),
        *("--point", "250 mm", "0.5", "--point", "0.5", "50 cm"),
    )
    assert code == 0
    assert document["result"]["points"] == [
        {"point": [x, 0.5, 0], "values": [{"component": "value", "value": pytest.approx(1 + x)}]}
        for x in (0.25, 0.5)
    ]

    code, document = call(
        capsys,
        *("query", run, "line", "temperature", "--samples", "4"),
        *("--start", "0", "0.5", "--end", "1500 mm", "0.5"),
    )
    assert code == 0
    result = document["result"]
    assert (result["samples"], result["outside"]) == (4, 1)  # the square ends at x = 1
    assert result["distances"] == pytest.approx([0, 0.5, 1, 1.5])
    (profile,) = result["profiles"]
    assert profile["values"] == [pytest.approx(1), pytest.approx(1.5), pytest.approx(2), None]
    assert profile["max"] == pytest.approx(2)
    assert profile["max_at"] == pytest.approx([1, 0.5, 0])
    assert main(["query", run, "line", "temperature", "--start", "0", "0", "--end", "2", "0"]) == 0
    assert "outside" in capsys.readouterr().out

    code, document = call(capsys, "query", run, "convergence")
    assert code == 0
    assert (document["result"]["converged"], document["result"]["status"]) == (True, "succeeded")

    # The fixture reports no solves and no reactions, so neither check can be made.
    code, document = call(capsys, "query", run, "checks")
    assert code == 0
    result = document["result"]
    assert result["passed"] is False
    assert [(c["check"], c["physics"], c["status"]) for c in result["checks"]] == [
        ("convergence", None, "not_checked"),
        ("balance", "body", "not_checked"),
    ]


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (["nope"], "query.invalid_request"),
        (["stats", "pressure"], "query.unknown_field"),
        (["stats"], "query.unknown_field"),
        (["stats", "temperature", "--region", "nowhere"], "query.unknown_region"),
        (["stats", "temperature", "--time", "3"], "query.no_step_at_time"),
        (["probe", "temperature", "--point", "2", "0"], "query.point_outside_mesh"),
        (["probe", "temperature"], "query.invalid_request"),
        (["probe", "temperature", "--point", "1"], "query.invalid_request"),
        (["probe", "temperature", "--point", "1 K", "0"], "query.invalid_request"),
        (["probe", "temperature", "--point", "0", "0", "--samples", "3"], "query.invalid_request"),
        (["line", "temperature", "--start", "0", "0"], "query.invalid_request"),
        (["line", "temperature", "--start", "0", "0", "--end", "0", "0"], "query.invalid_request"),
        (
            ["line", "temperature", "--start", "0", "0", "--end", "1", "0", "--samples", "1"],
            "query.invalid_request",
        ),
        (
            ["line", "temperature", "--start", "2", "0", "--end", "3", "0"],
            "query.line_outside_mesh",
        ),
        (["convergence", "temperature"], "query.invalid_request"),
        (["checks", "--region", "xmin"], "query.invalid_request"),
    ],
)
def test_query_refusals_are_coded(
    field_run: Path, capsys: pytest.CaptureFixture[str], argv: list[str], code: str
) -> None:
    status, document = call(capsys, "query", str(field_run), *argv)
    assert status == 1 and codes(document) == [code]
    assert document["result"] is None


def test_query_needs_a_run_directory_and_results(
    fakes: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, document = call(capsys, "query", str(fakes), "contents")
    assert status == 1 and codes(document) == ["run.record_unreadable"]
    status, document = call(capsys, "run", "case.yaml", "-o", "runs/placeholder")
    assert status == 0
    run = str(fakes / "runs" / "placeholder")
    status, document = call(capsys, "query", run, "stats", "temperature")
    assert status == 1 and codes(document) == ["query.unsupported_result"]  # not HDF5


def test_query_reads_a_failed_runs_convergence(
    fakes: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = {"fake": Component("fake_backend:FailingBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    status, _ = call(capsys, "run", "case.yaml", "-o", "runs/failed")
    assert status == 1
    run = str(fakes / "runs" / "failed")
    status, document = call(capsys, "query", run, "convergence")
    assert status == 0 and document["result"]["status"] == "failed"
    status, document = call(capsys, "query", run, "checks")
    assert status == 1 and codes(document) == ["query.no_results"]
    status, document = call(capsys, "query", run, "stats", "temperature")
    assert status == 1 and codes(document) == ["query.no_results"]


def test_a_failed_check_fails_the_run_and_keeps_its_results(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = {"fake": Component("fake_backend:UnbalancedBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SquareMesher", FAKES))
    (fakes / "case.yaml").write_text(BALANCED, encoding="utf-8")
    code, document = call(capsys, "run", "case.yaml", "-o", "runs/unbalanced")
    assert code == 1
    assert [(i["code"], i["pointer"]) for i in document["issues"]] == [
        ("check.balance_failed", "/physics/body")
    ]
    assert document["result"]["status"] == "failed"
    assert document["result"]["checks"] == [
        {"check": "convergence", "physics": None, "status": "passed"},
        {"check": "balance", "physics": "body", "status": "failed"},
    ]
    run = fakes / "runs" / "unbalanced"
    assert (run / "results" / "results.vtkhdf").is_file()
    code, document = call(capsys, "query", str(run), "checks")
    assert code == 0 and document["result"]["passed"] is False
    balance = document["result"]["checks"][1]
    assert [t["term"] for t in balance["terms"]] == ["heat_flux", "fixed"]


def test_query_text_output(field_run: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["query", str(field_run), "integral", "temperature", "--region", "xmax"]) == 0
    out = capsys.readouterr().out
    assert "temperature on xmax at t = 0 s (K)" in out
    assert "integral of value: 2 K*m" in out
    assert main(["query", str(field_run), "contents"]) == 0
    assert "region xmax (boundary)" in capsys.readouterr().out
    assert main(["query", str(field_run), "checks"]) == 0
    assert "balance of body: not checked: " in capsys.readouterr().out


def test_dry_run_counts_the_unknowns_and_leaves_no_run(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = {"fake": Component("fake_backend:CountingBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SquareMesher", FAKES))
    code, document = call(capsys, "dry-run", "case.yaml")
    assert code == 0, document["issues"]
    regions = document["result"]["mesh"].pop("regions")
    assert {r["name"] for r in regions} == {"domain", "xmin", "xmax", "ymin", "ymax"}
    problem = document["result"].pop("problem")
    assert any("`xmin`" in line for line in problem["statement"])
    assert document["result"] == {
        "status": "counted",
        "backend": "fake",
        "mesh": {"dimension": 2, "nodes": 4, "cells": 2},
        "dofs": {"temperature": 4},
        "blocks": None,
        "selection": None,
    }
    assert not (fakes / "runs").exists()
    assert main(["dry-run", "case.yaml"]) == 0
    assert "temperature: 4 unknowns" in capsys.readouterr().out


def test_dry_run_on_a_backend_without_it_is_refused_with_its_code(
    fakes: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = call(capsys, "dry-run", "case.yaml")
    assert code == 1
    assert document["result"]["status"] == "refused"
    assert [i["code"] for i in document["issues"]] == ["run.dry_run_unsupported"]


def test_backend_auto_chooses_by_its_rules_and_records_why(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = {
        "picky": Component("fake_backend:MaterialRefusingBackend", FAKES),
        "plain": Component("fake_backend:FakeBackend", FAKES),
        "warns": Component("fake_backend:WarningBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    expected = [
        {"name": "picky", "status": "refused", "rule": "validate", "warnings": 0},
        {"name": "plain", "status": "chosen", "rule": None, "warnings": 0},
        {"name": "warns", "status": "accepted", "rule": "fewest_warnings", "warnings": 1},
    ]
    code, document = call(capsys, "check", "case.yaml", "--backend", "auto")
    assert code == 0, document["issues"]
    assert document["result"]["backend"] == {"name": "plain", "accepted": True}
    assert document["result"]["selection"]["candidates"] == expected
    code, document = call(capsys, "run", "case.yaml", "--backend", "auto", "-o", "runs/auto")
    assert code == 0, document["issues"]
    result = document["result"]
    assert result["backend"] == "plain"
    assert result["selection"]["candidates"] == expected
    assert result["selection"]["decided_by"] == "fewest_warnings"
    record = json.loads((fakes / "runs" / "auto" / "run.json").read_text("utf-8"))
    assert record["selection"]["chosen"] == "plain"
    assert record["backend"]["environment"] == FAKES.name
    assert main(["run", "case.yaml", "--backend", "auto", "-o", "runs/text"]) == 0
    assert (
        "chosen by --backend auto: plain: of the backends that accept the case, plain, warns, "
        "it has the fewest warnings; picky fails the rule validate"
    ) in capsys.readouterr().out


def test_backend_auto_with_no_backend_accepting_is_refused_with_one_code(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = {"picky": Component("fake_backend:MaterialRefusingBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    code, document = call(capsys, "check", "case.yaml", "--backend", "auto")
    assert code == 1
    assert codes(document) == ["run.no_backend_accepts"]
    assert document["result"]["backend"] is None
    code, document = call(capsys, "run", "case.yaml", "--backend", "auto", "-o", "runs/none")
    assert code == 1 and document["result"]["status"] == "refused"
    assert codes(document) == ["run.no_backend_accepts"]
    assert document["result"]["backend"] is None


def test_backend_auto_over_the_limits_gives_the_limits_code(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = {"plain": Component("fake_backend:FakeBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    config = fakes / "config.toml"
    config.write_text("[limits]\nranks = 1\n", encoding="utf-8")
    monkeypatch.setenv("OMSYS_CONFIG", str(config))
    (fakes / "case.yaml").write_text(CASE + "resources: {ranks: 2}\n", encoding="utf-8")
    for command in ("check", "run"):
        code, document = call(capsys, command, "case.yaml", "--backend", "auto")
        assert code == 1
        assert codes(document) == ["limits.ranks_exceeded"], command
        assert document["result"]["selection"] is None


def test_without_a_backend_named_the_fix_offers_auto(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    two = {n: Component("fake_backend:FakeBackend", FAKES) for n in ("one", "two")}
    monkeypatch.setattr(components, "backends", lambda: dict(two))
    code, document = call(capsys, "run", "case.yaml")
    assert code == 1
    assert codes(document) == ["cli.backend_required"]
    assert "--backend auto" in document["issues"][0]["fix"]


def test_verify_with_backend_auto_records_each_levels_choice(
    fakes: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = {
        "field": Component("fake_backend:FieldBackend", FAKES),
        "picky": Component("fake_backend:MaterialRefusingBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    write_rule_benchmarks(fakes)
    code, document = call(capsys, "verify", "single.yaml", "--backend", "auto", "-o", "auto")
    assert code == 1  # the second rule fails on the fixture, as when the backend is named
    assert [r["status"] for r in document["result"]["rules"]] == ["passed", "failed"]
    record = json.loads((fakes / "auto" / "level-1" / "run.json").read_text("utf-8"))
    assert record["selection"]["chosen"] == "field"
    assert record["selection"]["decided_by"] == "validate"


def test_compare_does_not_take_auto(fakes: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_rule_benchmarks(fakes)
    code, document = call(capsys, "compare", "single.yaml", "--backend", "auto")
    assert code == 1
    assert codes(document) == ["cli.unknown_backend"]


def test_retry_alternatives_records_every_attempt(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = {"flaky": Component("fake_backend:FlakyBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    code, document = call(capsys, "run", "case.yaml", "-o", "runs/once")
    assert code == 1 and codes(document) == ["backend.solver_failed"]
    assert document["result"]["attempts"] is None
    code, document = call(capsys, "run", "case.yaml", "--retry-alternatives", "-o", "runs/twice")
    assert code == 0, document["issues"]
    assert document["result"]["attempts"] == [
        {"attempt": 1, "backend": "fake", "linear_method": "direct", "status": "failed"},
        {"attempt": 2, "backend": "fake", "linear_method": "iterative", "status": "solved"},
    ]
    assert "run.retried" in [i["code"] for i in document["issues"]]
    report = (fakes / "runs" / "twice" / "report.md").read_text("utf-8")
    assert "### Attempts" in report and "### Solver choices" in report
    assert main(["run", "case.yaml", "--retry-alternatives", "-o", "runs/text"]) == 0
    assert "attempt 2: fake, iterative: solved" in capsys.readouterr().out


def test_after_a_retry_moves_on_the_result_names_the_backend_that_ran(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = {
        "a_broken": Component("fake_backend:BrokenSolverBackend", FAKES),
        "b_plain": Component("fake_backend:FakeBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    code, document = call(
        capsys, "run", "case.yaml", "--backend", "auto", "--retry-alternatives", "-o", "runs/on"
    )
    assert code == 0, document["issues"]
    result = document["result"]
    assert result["selection"]["chosen"] == "a_broken"  # what auto chose
    assert result["backend"] == "b_plain"  # what ran
    assert [(a["backend"], a["status"]) for a in result["attempts"]] == [
        ("a_broken", "failed"),
        ("a_broken", "failed"),
        ("b_plain", "solved"),
    ]


def test_a_coupled_case_is_valid_and_refused_before_meshing(
    fakes: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case = HERE / "model" / "cases" / "valid" / "coupled_plates.yaml"  # its geometry does not exist
    code, document = call(capsys, "check", str(case))
    assert code == 0 and document["result"]["physics"] == {
        "plate": "heat_transfer",
        "block": "heat_transfer",
    }
    for command in ("run", "dry-run"):
        code, document = call(capsys, command, str(case))
        assert code == 1 and "backend.unsupported_coupling" in codes(document)


def test_a_coupled_case_through_every_command(
    fakes: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    case = str(HERE / "model" / "cases" / "valid" / "coupled_plates.yaml")
    installed = {
        "able": Component("fake_backend:CoupledBackend", FAKES),
        "plain": Component("fake_backend:FakeBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    mesher = Component("fake_backend:PlatesMesher", FAKES)
    monkeypatch.setattr(components, "mesher", lambda: mesher)
    each = "plate=able,block=auto"

    code, document = call(capsys, "check", case, "--backend", each)
    assert code == 0, document["issues"]
    blocks = document["result"]["blocks"]
    assert blocks["plate"] == {"backend": {"name": "able", "accepted": True}, "selection": None}
    assert blocks["block"]["selection"]["chosen"] == "able"
    assert document["result"]["backend"] is None

    code, document = call(capsys, "dry-run", case, "--backend", each)
    assert code == 0, document["issues"]
    assert document["result"]["blocks"]["block"]["dofs"] == {"temperature": 4}

    code, document = call(capsys, "run", case, "--backend", each, "--output", "out")
    assert code == 0, document["issues"]
    result = document["result"]
    assert result["backend"] is result["checks"] is result["selection"] is None
    assert result["blocks"]["plate"]["backend"] == "fake"  # its manifest's name
    assert [c["check"] for c in result["blocks"]["plate"]["checks"]] == ["convergence", "balance"]

    code, document = call(capsys, "query", "out", "contents")
    assert code == 0
    assert [(b["block"], b["fields"]) for b in document["result"]["blocks"]] == [
        ("plate", ["temperature"]),
        ("block", ["temperature"]),
    ]
    code, document = call(capsys, "query", "out", "checks", "--block", "plate")
    assert code == 0 and document["result"]["directory"].endswith("out/blocks/plate")
    code, document = call(capsys, "query", "out", "checks")
    assert codes(document) == ["query.block_required"]
    code, document = call(capsys, "query", "out", "checks", "--block", "lid")
    assert codes(document) == ["query.unknown_block"]
    for command in ("check", "run", "dry-run", "query"):  # the text for people
        argv = ["out", "contents"] if command == "query" else [case, "--backend", each]
        assert main([command, *argv]) == 0
    assert "plate on fake" in capsys.readouterr().out


def test_backends_named_for_blocks_that_do_not_fit_are_refused(
    fakes: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    coupled = str(HERE / "model" / "cases" / "valid" / "coupled_plates.yaml")
    for file, text, expected in (
        (coupled, "plate=fake", "run.backend_for_each_block"),
        ("case.yaml", "body=fake,lid=fake", "run.backend_for_each_block"),
        (coupled, "plate=fake,plate=fake", "cli.invalid_backend"),
        (coupled, "plate=fake,fake", "cli.invalid_backend"),
        (coupled, "plate=fake,block=nope", "cli.unknown_backend"),
    ):
        for command in ("check", "run", "dry-run"):
            code, document = call(capsys, command, file, "--backend", text)
            assert (code, codes(document)) == (1, [expected])
