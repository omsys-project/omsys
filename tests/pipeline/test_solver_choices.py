"""Tests for solver settings from the mathematical character, and retries (ADR 0080).

The fake backends fail or solve as their fixtures say: these tests check what omsys
chooses, passes on and records, not any engine.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

import omsys.adapters.gmsh  # noqa: F401  (registers the mesh.* codes, as the CLI does)
from omsys.model.validation import validate_case_text
from omsys.pipeline.interfaces import SICase
from omsys.pipeline.internal import solver_choices
from omsys.pipeline.internal.run import Component, run_case, run_record_schema
from omsys.pipeline.internal.runner import Environment
from omsys.pipeline.internal.solver_choices import alternatives, choose

HERE = Path(__file__).parent
ENVIRONMENT = Environment("test", variables={"PYTHONPATH": str(HERE)})

STEADY = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 1}
materials: {steel: {conductivity: 1 W/(m*K), density: 1 kg/m^3, specific_heat: 1 J/(kg*K)}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 1 K}
"""
TRANSIENT = STEADY.replace(
    "    region: domain\n", "    region: domain\n    initial_temperature: 1 K\n"
) + ("solver: {time: {end: 1 s, step: 0.5 s}}\n")
DIRECT = STEADY + "solver: {linear: {method: direct}}\n"


def si_case(text: str) -> SICase:
    validation = validate_case_text(text, directory=HERE)
    assert validation.ok, validation.issues
    return SICase.from_validation(validation, source_directory=HERE)


def test_a_symmetric_positive_definite_system_is_solved_directly() -> None:
    chosen = choose(si_case(STEADY))
    assert (chosen.linear_method, chosen.time_scheme, chosen.chosen_by) == (
        "direct",
        None,
        "character",
    )
    assert "symmetric positive-definite" in chosen.reason


def test_a_stiff_transient_problem_gets_an_l_stable_scheme() -> None:
    chosen = choose(si_case(TRANSIENT))
    assert chosen.time_scheme == "implicit_euler"
    assert "L-stable" in chosen.reason and "parabolic" in chosen.reason


def test_a_system_that_is_not_spd_is_solved_directly_and_has_no_iterative_alternative(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unsymmetric = [{"linearity": "linear", "symmetric": False, "type": "elliptic"}]
    monkeypatch.setattr(solver_choices, "characters", lambda si: unsymmetric)
    case = si_case(STEADY)
    chosen = choose(case)
    assert chosen.linear_method == "direct" and "need a symmetric" in chosen.reason
    assert alternatives(case, chosen) == []
    # An iterative solve that failed can still fall back to a direct one.
    iterative = chosen.model_copy(update={"linear_method": "iterative"})
    assert [a.linear_method for a in alternatives(case, iterative)] == ["direct"]


def test_without_a_character_the_reason_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(solver_choices, "characters", lambda si: [])
    chosen = choose(si_case(STEADY))
    assert chosen.linear_method == "direct" and "states no character" in chosen.reason


def test_the_alternative_varies_only_what_the_case_leaves_out() -> None:
    case = si_case(STEADY)
    (alternative,) = alternatives(case, choose(case))
    assert (alternative.linear_method, alternative.chosen_by) == ("iterative", "retry")
    assert alternatives(si_case(DIRECT), choose(si_case(DIRECT))) == []


# --- through runs --------------------------------------------------------------------


def run(tmp_path: Path, backend: Any, text: str = STEADY, *, retry: bool = False) -> dict[str, Any]:
    case = tmp_path / "case.yaml"
    case.write_text(text, encoding="utf-8")
    result = run_case(
        case,
        tmp_path / "run",
        mesher=Component("fake_backend:FakeMesher", ENVIRONMENT),
        backend=backend,
        retry_alternatives=retry,
    )
    record: dict[str, Any] = json.loads((result.directory / "run.json").read_text("utf-8"))
    Draft202012Validator(run_record_schema()).validate(record)
    return record


def fake(name: str) -> Component:
    return Component(f"fake_backend:{name}", ENVIRONMENT)


def codes(record: dict[str, Any], severity: str = "error") -> list[str]:
    return [i["code"] for i in record["issues"] if i["severity"] == severity]


def attempts(record: dict[str, Any]) -> list[tuple[int, str, str | None, str]]:
    return [
        (a["attempt"], a["backend"], (a["choices"] or {}).get("linear_method"), a["status"])
        for a in record["attempts"]
    ]


def test_the_choices_are_given_to_a_backend_that_takes_them_and_recorded(
    tmp_path: Path,
) -> None:
    record = run(tmp_path, fake("FlakyBackend"))
    assert record["choices"]["chosen_by"] == "character"
    assert record["choices"]["linear_method"] == "direct"
    native = json.loads((tmp_path / "run" / "native" / "case.json").read_text("utf-8"))
    assert native["choices"]["linear_method"] == "direct"
    # A backend that does not take them gets none.
    (tmp_path / "plain").mkdir()
    assert run(tmp_path / "plain", fake("FakeBackend"))["choices"] is None


def test_without_the_flag_a_failed_solve_is_not_retried(tmp_path: Path) -> None:
    record = run(tmp_path, fake("FlakyBackend"))
    assert record["status"] == "failed"
    assert codes(record) == ["backend.solver_failed"]
    assert record["attempts"] is None
    assert not (tmp_path / "run" / "native-2").exists()


def test_a_retry_tries_the_alternative_and_records_every_attempt(tmp_path: Path) -> None:
    record = run(tmp_path, fake("FlakyBackend"), retry=True)
    assert record["status"] == "succeeded", record["issues"]
    assert attempts(record) == [(1, "fake", "direct", "failed"), (2, "fake", "iterative", "solved")]
    assert record["attempts"][0]["issues"][0]["code"] == "backend.solver_failed"
    assert [a["native"] for a in record["attempts"]] == ["native", "native-2"]
    # The failed attempt is in `attempts`; the run's issues say only that it retried.
    assert codes(record) == [] and "run.retried" in codes(record, "warning")
    assert record["choices"]["chosen_by"] == "retry"
    assert record["backend"]["native"][0].startswith("native-2/")


def test_a_retry_never_overrides_the_case(tmp_path: Path) -> None:
    record = run(tmp_path, fake("FlakyBackend"), DIRECT, retry=True)
    assert record["status"] == "failed"
    assert attempts(record) == [(1, "fake", "direct", "failed")]
    assert codes(record) == ["backend.solver_failed"]


def test_when_every_attempt_fails_the_last_ones_issues_are_the_runs(tmp_path: Path) -> None:
    record = run(tmp_path, fake("BrokenSolverBackend"), retry=True)
    assert record["status"] == "failed"
    assert attempts(record) == [(1, "fake", "direct", "failed"), (2, "fake", "iterative", "failed")]
    assert codes(record) == ["backend.solver_failed"]
    assert "run.retried" in codes(record, "warning")


def test_under_auto_a_retry_moves_on_to_the_next_backend(tmp_path: Path) -> None:
    record = run(
        tmp_path,
        {"a_broken": fake("BrokenSolverBackend"), "b_plain": fake("FakeBackend")},
        retry=True,
    )
    assert record["status"] == "succeeded", record["issues"]
    assert attempts(record) == [
        (1, "a_broken", "direct", "failed"),
        (2, "a_broken", "iterative", "failed"),
        (3, "b_plain", None, "solved"),
    ]
    assert record["backend"]["environment"] == "test"
    assert record["choices"] is None  # the backend that ran takes none


def test_when_the_backends_after_the_last_failure_refuse_its_errors_are_the_runs(
    tmp_path: Path,
) -> None:
    record = run(
        tmp_path,
        {"a_broken": fake("BrokenSolverBackend"), "b_unreadable": fake("UnreadableMeshBackend")},
        retry=True,
    )
    assert record["status"] == "failed"
    assert attempts(record) == [
        (1, "a_broken", "direct", "failed"),
        (2, "a_broken", "iterative", "failed"),
        (3, "b_unreadable", None, "failed"),
    ]
    assert record["attempts"][2]["native"] is None  # refused before translating
    assert codes(record) == ["backend.solver_failed"]  # attempt 2's, the last that ran
    (retried,) = [i for i in record["issues"] if i["code"] == "run.retried"]
    assert "attempt 2's, on a_broken" in retried["message"]
    assert record["backend"]["native"][0].startswith("native-2/")
