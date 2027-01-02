"""Tests for the checks after the solve: convergence and balance (ADR 0077).

The fake backends write fixture values, not results: these tests check how omsys adds
up and judges what a backend reports, not any engine.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

import omsys.adapters.gmsh  # noqa: F401  (registers the mesh.* codes, as the CLI does)
from omsys.pipeline.interfaces import SICase
from omsys.pipeline.internal.checks import Balance
from omsys.pipeline.internal.query import checks as query_checks
from omsys.pipeline.internal.query import fields_of, read
from omsys.pipeline.internal.report import render_report
from omsys.pipeline.internal.run import Component, RunResult, run_case, run_record_schema
from omsys.pipeline.internal.runner import Environment

pytest.importorskip("h5py")

HERE = Path(__file__).parent
ENVIRONMENT = Environment("test", variables={"PYTHONPATH": str(HERE)})

CASE = """\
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


FLOW = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 1}
materials: {water: {density: 1 kg/m^3, dynamic_viscosity: 1 Pa*s}}
physics:
  stream:
    type: incompressible_flow
    region: domain
    material: water
    boundary_conditions:
      - {boundary: xmin, type: velocity, value: {x: 1 m/s}}
      - {boundary: xmax, type: pressure, value: 0 Pa}
      - {boundary: ymin, type: slip}
      - {boundary: ymax, type: slip}
"""


def run(tmp_path: Path, backend: str, text: str = CASE) -> tuple[RunResult, dict[str, Any]]:
    case = tmp_path / "case.yaml"
    case.write_text(text, encoding="utf-8")
    result = run_case(
        case,
        tmp_path / "run",
        mesher=Component("fake_backend:SquareMesher", ENVIRONMENT),
        backend=Component(f"fake_backend:{backend}", ENVIRONMENT),
    )
    record: dict[str, Any] = json.loads((result.directory / "run.json").read_text("utf-8"))
    Draft202012Validator(run_record_schema()).validate(record)
    return result, record


def verdicts(record: dict[str, Any]) -> list[tuple[str, str | None, str]]:
    return [(c["check"], c["physics"], c["status"]) for c in record["post_solve"]]


def test_a_balanced_result_passes_both_checks(tmp_path: Path) -> None:
    result, record = run(tmp_path, "ReactingBackend")
    assert record["status"] == "succeeded", result.issues
    assert "post_solve" in record["checks"]
    assert verdicts(record) == [("convergence", None, "passed"), ("balance", "body", "passed")]
    balance = record["post_solve"][1]
    assert (balance["quantity"], balance["unit"], balance["time"]) == ("energy", "W/m", None)
    terms = [(t["term"], t["condition"], t["values"]) for t in balance["terms"]]
    assert terms == [
        ("heat_flux", "/physics/body/boundary_conditions/1", [pytest.approx(1.0)]),
        ("fixed", "/physics/body/boundary_conditions/0", [-1.0]),
    ]
    assert balance["relative"] < 1e-12
    assert record["diagnostics"]["reactions"][0]["values"] == [-1.0]
    report = render_report(record).markdown
    assert "### After the solve" in report and "The energy balance of" in report


def test_an_unbalanced_result_fails_the_run_and_keeps_its_results(tmp_path: Path) -> None:
    result, record = run(tmp_path, "UnbalancedBackend")
    assert record["status"] == "failed"
    assert verdicts(record)[1] == ("balance", "body", "failed")
    assert record["post_solve"][1]["relative"] == pytest.approx(0.5 / 1.5)
    assert [(i.code, i.pointer) for i in result.issues] == [
        ("check.balance_failed", "/physics/body")
    ]
    assert (result.directory / "results" / "results.vtkhdf").is_file()


def test_where_nothing_flows_round_off_passes_and_more_does_not(tmp_path: Path) -> None:
    fixed = CASE.replace("      - {boundary: xmax, type: heat_flux, value: 1 W/m^2}\n", "")
    (tmp_path / "small").mkdir()
    (tmp_path / "large").mkdir()
    _, small = run(tmp_path / "small", "RoundOffBackend", fixed)
    _, large = run(tmp_path / "large", "UnbalancedBackend", fixed)
    assert small["status"] == "succeeded"
    balance = small["post_solve"][1]
    # 1e-13 W/m against 1e-13 N k max|T|, with N = 4 unknowns, k = 1 and max|T| = 2.
    assert balance["roundoff"] == pytest.approx(8e-13)
    assert balance["status"] == "passed"
    assert large["status"] == "failed" and large["post_solve"][1]["status"] == "failed"


def test_where_nothing_flows_the_residual_of_an_iterative_solve_is_not_judged(
    tmp_path: Path,
) -> None:
    """A balance that closes as a direct solve's would passes; one the residual may explain
    is not checked, since the check cannot tell it from a wrong result (ADR 0080)."""
    fixed = CASE.replace("      - {boundary: xmax, type: heat_flux, value: 1 W/m^2}\n", "")
    (tmp_path / "closes").mkdir()
    (tmp_path / "drifts").mkdir()
    _, closes = run(tmp_path / "closes", "IterativeRoundOffBackend", fixed)
    result, drifts = run(tmp_path / "drifts", "IterativeDriftBackend", fixed)
    balance = closes["post_solve"][1]
    # 1e-10 N k max|T|, with N = 4, k = 1 and max|T| = 2, far above 1e-4 of the terms.
    assert balance["residual"] == pytest.approx(8e-10)
    assert balance["status"] == "passed"
    assert balance["allowed"] == pytest.approx(8e-13 + 1e-4 * 1e-13)  # the residual is not in it
    assert drifts["status"] == "succeeded"
    assert drifts["post_solve"][1]["status"] == "not_checked"
    assert "cannot tell a wrong result from the residual" in drifts["post_solve"][1]["reason"]
    assert [i.code for i in result.issues] == ["check.not_checked"]


def test_a_balance_off_by_more_than_the_residual_explains_fails(tmp_path: Path) -> None:
    """A loose iterative tolerance never turns a wrong result into one not checked."""
    text = CASE + "solver: {linear: {method: iterative, relative_tolerance: 1e-5}}\n"
    result, record = run(tmp_path, "IterativeUnbalancedBackend", text)
    balance = record["post_solve"][1]
    assert record["post_solve"][0]["status"] == "passed"  # 1e-4, within 100 x 1e-5
    assert balance["residual"] > 1e-4 * balance["scale"]  # too large to be judged by
    assert balance["status"] == "failed"  # yet off by far more than it explains
    assert record["status"] == "failed"
    assert "check.balance_failed" in [i.code for i in result.issues]


def test_where_heat_flows_the_residual_is_allowed_while_it_is_small(tmp_path: Path) -> None:
    _, record = run(tmp_path, "IterativeBalancedBackend")
    balance = record["post_solve"][1]
    assert balance["status"] == "passed"
    assert balance["residual"] == pytest.approx(8e-10)
    assert balance["allowed"] == pytest.approx(1e-4 * balance["scale"] + 8e-13 + 8e-10)


def test_a_large_true_residual_fails_the_convergence_check(tmp_path: Path) -> None:
    result, record = run(tmp_path, "UnconvergedBackend")
    assert record["status"] == "failed"
    assert verdicts(record)[0] == ("convergence", None, "failed")
    assert record["post_solve"][0]["bound"] == 1e-6
    assert [i.code for i in result.issues] == ["check.not_converged"]


def test_an_iterative_solve_is_held_to_its_own_tolerance(tmp_path: Path) -> None:
    text = CASE + "solver: {linear: {method: iterative, relative_tolerance: 1e-5}}\n"
    result, record = run(tmp_path, "UnconvergedBackend", text)
    assert record["status"] == "succeeded", result.issues
    assert record["post_solve"][0]["bound"] == pytest.approx(1e-3)
    assert verdicts(record)[0] == ("convergence", None, "passed")


def test_a_nonlinear_residual_is_held_to_the_tolerance_of_its_iteration(tmp_path: Path) -> None:
    """ADR 0084: 1e-6, or what the run's own tolerance allows; never the linear bound."""
    for name, status, bound in (
        ("SegregatedBackend", "passed", 1e-5),
        ("StricterSegregatedBackend", "failed", 1e-6),
    ):
        (tmp_path / name).mkdir()
        result, record = run(tmp_path / name, name)
        check = record["post_solve"][0]
        assert (check["status"], check["bound"]) == (status, bound)
        assert "nonlinear residual of temperature" in check["reason"] or status == "passed"
        assert record["diagnostics"]["convergence"][0]["measure"] == "nonlinear"
        report = (result.directory / "report.md").read_text("utf-8")
        assert "one equation of a segregated solver" in report
        assert "one linear solve" not in report


def test_a_backend_that_does_not_say_is_judged_by_its_residuals(tmp_path: Path) -> None:
    result, record = run(tmp_path, "UnsureBackend")
    assert record["status"] == "succeeded", result.issues
    convergence = record["post_solve"][0]
    assert convergence["status"] == "passed"
    assert convergence["reason"].startswith("the backend does not say whether")


def test_checks_that_stop_leave_the_run_and_pass_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import omsys.pipeline.internal.run as module

    def broken(*args: Any) -> Any:
        raise ValueError("no such term")

    monkeypatch.setattr(module, "post_solve", broken)
    result, record = run(tmp_path, "ReactingBackend")
    assert record["status"] == "succeeded"
    assert record["post_solve"] == []
    assert [(i.code, i.severity) for i in result.issues] == [("check.not_checked", "warning")]
    assert "ValueError: no such term" in result.issues[0].message
    assert query_checks(record)["passed"] is False
    assert "The checks after the solve stopped" in render_report(record).markdown


def test_checks_that_cannot_be_made_are_warnings(tmp_path: Path) -> None:
    # FieldBackend reports no solves and no reactions.
    result, record = run(tmp_path, "FieldBackend")
    assert record["status"] == "succeeded"
    assert verdicts(record) == [
        ("convergence", None, "not_checked"),
        ("balance", "body", "not_checked"),
    ]
    assert [(i.code, i.severity) for i in result.issues] == [
        ("check.not_checked", "warning"),
        ("check.not_checked", "warning"),
    ]
    assert "no reaction" in record["post_solve"][1]["reason"]


def test_a_flow_whose_balance_cannot_be_made_says_why(tmp_path: Path) -> None:
    """The weights of the momentum need a node inside the domain (ADR 0114)."""
    for backend, why in (
        ("FlowingBackend", "the mesh has no node inside the domain"),
        ("PressurelessBackend", "the run has no pressure result"),
    ):
        folder = tmp_path / backend
        folder.mkdir()
        result, record = run(folder, backend, FLOW)
        assert record["post_solve"] is not None, result.issues
        assert verdicts(record)[1:] == [("balance", "stream", "not_checked")]
        assert record["post_solve"][1]["reason"].startswith(why)
        assert [i.code for i in result.issues].count("check.not_checked") == 2  # the solve too


def test_a_run_that_stops_before_its_results_has_no_checks(tmp_path: Path) -> None:
    _, record = run(tmp_path, "FailingBackend")
    assert record["post_solve"] is None
    assert "post_solve" not in record["checks"]
    assert "the run did not get that far" in render_report(record).markdown


def test_normals_point_out_of_the_body(tmp_path: Path) -> None:
    result, record = run(tmp_path, "ReactingBackend")
    field = fields_of(result.directory, record)["temperature"]
    si = SICase.from_json((result.directory / "native" / "case.json").read_text("utf-8"))
    case = si.model_dump(mode="json")["case"]
    balance = Balance(result.directory, si, case, record, {}, read(field, None))
    for name, outward in [("xmin", [-1, 0]), ("xmax", [1, 0]), ("ymin", [0, -1]), ("ymax", [0, 1])]:
        normals = balance.points(name, normals=True).normals
        assert normals is not None
        assert normals[..., :2].reshape(-1, 2).tolist() == [pytest.approx(outward)] * len(
            normals.reshape(-1, 3)
        )
