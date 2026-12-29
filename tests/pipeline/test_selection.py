"""Tests for choosing a backend: ``--backend auto`` (ADR 0079).

The rules are checked on answers made up here, then through whole runs of fake
backends, which accept or refuse as their names say.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

import omsys.adapters.gmsh  # noqa: F401  (registers the mesh.* codes, as the CLI does)
from omsys.model.errors import Issue
from omsys.model.validation import validate_case_text
from omsys.pipeline.interfaces import Resources, SICase
from omsys.pipeline.internal.limits import Limits
from omsys.pipeline.internal.run import Component, dry_run_case, run_case, run_record_schema
from omsys.pipeline.internal.runner import Environment
from omsys.pipeline.internal.selection import RULES, Answer, choose
from omsys.pipeline.internal.steps import Preflight, check_capabilities

HERE = Path(__file__).parent
ENVIRONMENT = Environment("test", variables={"PYTHONPATH": str(HERE)})
BROKEN = Environment("missing", python=("/nonexistent/python",))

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
"""


def si_case(text: str = CASE) -> SICase:
    validation = validate_case_text(text, directory=HERE)
    assert validation.ok, validation.issues
    return SICase.from_validation(validation, source_directory=HERE)


def manifest(**update: Any) -> Any:
    import fake_backend

    return fake_backend.FakeBackend().manifest.model_copy(update=update)


def answer(name: str, *issues: Issue, **update: Any) -> Answer:
    return Answer(name, preflight=Preflight(manifest(**update), Resources(), list(issues)))


def statuses(record: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    return [(c["name"], c["status"], c["rule"]) for c in record["candidates"]]


WARNING = Issue("backend.setting_not_used", "/solver", "not used", severity="warning")
REFUSAL = Issue("backend.not_well_posed", "/materials/steel", "no")


def test_each_rule_rules_out_a_candidate_in_its_order() -> None:
    case = si_case()
    elsewhere = manifest(
        platforms=["win-64" if __import__("sys").platform != "win32" else "linux-64"]
    )
    answers = [
        Answer("a_missing", unavailable="its environment did not start"),
        Answer(
            "c_elsewhere",
            preflight=Preflight(elsewhere, Resources(), check_capabilities(elsewhere, si_case())),
        ),
        answer("d_picky", REFUSAL),
        answer("e_warns", WARNING),
        answer("f_clean"),
        answer("g_clean"),
    ]
    selection = choose(answers, case)
    assert selection.chosen == "f_clean"
    assert statuses(selection.record) == [
        ("a_missing", "unavailable", "starts"),
        ("c_elsewhere", "refused", "manifest"),
        ("d_picky", "refused", "validate"),
        ("e_warns", "accepted", "fewest_warnings"),
        ("f_clean", "chosen", None),
        ("g_clean", "accepted", "name"),
    ]
    assert selection.record["decided_by"] == "name"
    assert [r["rule"] for r in selection.record["rules"]] == [rule for rule, _ in RULES]
    assert selection.issue is None
    assert selection.record["reason"] == (
        "f_clean: the backends that accept the case, e_warns, f_clean, g_clean, have as few "
        "warnings, and its name comes first, an order that only makes the choice stable; "
        "a_missing fails the rule starts, c_elsewhere fails the rule manifest, d_picky fails "
        "the rule validate"
    )


def test_fewer_warnings_decide_over_the_name() -> None:
    selection = choose([answer("a", WARNING), answer("b")], si_case())
    assert (selection.chosen, selection.record["decided_by"]) == ("b", "fewest_warnings")


def test_the_only_one_accepting_is_decided_by_the_last_rule_that_ruled_out_another() -> None:
    selection = choose(
        [Answer("a", unavailable="no"), answer("b", REFUSAL), answer("c")], si_case()
    )
    assert (selection.chosen, selection.record["decided_by"]) == ("c", "validate")


def test_the_only_backend_installed_needs_no_rule() -> None:
    selection = choose([answer("only")], si_case())
    assert (selection.chosen, selection.record["decided_by"]) == ("only", None)
    assert "the only backend installed" in selection.record["reason"]


def test_when_none_accepts_there_is_one_coded_issue() -> None:
    selection = choose([answer("a", REFUSAL), Answer("b", unavailable="no")], si_case())
    assert selection.chosen is None and selection.record["decided_by"] is None
    issue = selection.issue
    assert issue is not None and issue.code == "run.no_backend_accepts"
    assert "a (validate)" in issue.message and "b (starts)" in issue.message


# --- through runs --------------------------------------------------------------------


def candidates(**names: str) -> dict[str, Component]:
    return {
        name: Component(f"fake_backend:{factory}", BROKEN if factory == "-" else ENVIRONMENT)
        for name, factory in names.items()
    }


def run(tmp_path: Path, backends: dict[str, Component], text: str = CASE) -> dict[str, Any]:
    case = tmp_path / "case.yaml"
    case.write_text(text, encoding="utf-8")
    result = run_case(
        case,
        tmp_path / "run",
        mesher=Component("fake_backend:FakeMesher", ENVIRONMENT),
        backend=backends,
    )
    record: dict[str, Any] = json.loads((result.directory / "run.json").read_text("utf-8"))
    Draft202012Validator(run_record_schema()).validate(record)
    return record


def test_a_run_records_the_choice_and_runs_the_chosen_backend(tmp_path: Path) -> None:
    record = run(
        tmp_path,
        candidates(
            picky="MaterialRefusingBackend", warns="WarningBackend", plain="FakeBackend", gone="-"
        ),
    )
    assert record["status"] == "succeeded", record["issues"]
    selection = record["selection"]
    assert statuses(selection) == [
        ("gone", "unavailable", "starts"),
        ("picky", "refused", "validate"),
        ("plain", "chosen", None),
        ("warns", "accepted", "fewest_warnings"),
    ]
    assert selection["decided_by"] == "fewest_warnings"
    picky = next(c for c in selection["candidates"] if c["name"] == "picky")
    assert [i["code"] for i in picky["issues"]] == ["backend.not_well_posed"]
    gone = next(c for c in selection["candidates"] if c["name"] == "gone")
    assert gone["reason"].startswith("its environment did not start")
    # Only the chosen backend's answer is the run's: the others' issues stay in `selection`.
    assert not [i for i in record["issues"] if i["code"].startswith("backend.")]
    steps = [s["step"] for s in record["steps"]]
    assert "choose-plain.capabilities" in steps and "backend.run" in steps


def test_a_backend_whose_manifest_is_invalid_does_not_stop_the_choice(tmp_path: Path) -> None:
    record = run(
        tmp_path,
        {
            "a_broken": Component("fake_backend:BrokenManifestBackend", ENVIRONMENT),
            "b_plain": Component("fake_backend:FakeBackend", ENVIRONMENT),
        },
    )
    assert record["status"] == "succeeded", record["issues"]
    assert [(c["name"], c["status"]) for c in record["selection"]["candidates"]] == [
        ("a_broken", "unavailable"),
        ("b_plain", "chosen"),
    ]


def test_a_case_on_two_ranks_chooses_the_parallel_backend(tmp_path: Path) -> None:
    record = run(
        tmp_path,
        candidates(serial="FakeBackend", parallel="ParallelBackend"),
        CASE + "resources: {ranks: 2}\n",
    )
    assert record["status"] == "succeeded", record["issues"]
    assert statuses(record["selection"]) == [
        ("parallel", "chosen", None),
        ("serial", "refused", "manifest"),
    ]
    assert record["selection"]["decided_by"] == "manifest"


def test_a_run_none_accepts_is_refused_before_meshing(tmp_path: Path) -> None:
    record = run(tmp_path, candidates(picky="MaterialRefusingBackend", gone="-"))
    assert record["status"] == "refused"
    assert [i["code"] for i in record["issues"]] == ["run.no_backend_accepts"]
    assert record["mesh"] is None and record["backend"] is None
    assert record["selection"]["chosen"] is None


def test_a_case_over_the_limits_is_refused_with_their_code_before_any_choice(
    tmp_path: Path,
) -> None:
    case = tmp_path / "case.yaml"
    case.write_text(CASE + "resources: {ranks: 2}\n", encoding="utf-8")
    result = run_case(
        case,
        tmp_path / "run",
        mesher=Component("fake_backend:FakeMesher", ENVIRONMENT),
        backend=candidates(serial="FakeBackend", parallel="ParallelBackend"),
        limits=Limits(ranks=1, wall_time=60, disk=None, jobs=1),
    )
    assert result.record["status"] == "refused"
    assert [i.code for i in result.issues] == ["limits.ranks_exceeded"]
    assert result.record["selection"] is None
    assert not [s for s in result.record["steps"] if s["step"].startswith("choose-")]


def test_a_named_backend_records_no_selection(tmp_path: Path) -> None:
    record = run(tmp_path, candidates(plain="FakeBackend")["plain"])  # type: ignore[arg-type]
    assert record["selection"] is None


def test_a_dry_run_chooses_as_the_run_does(tmp_path: Path) -> None:
    case = tmp_path / "case.yaml"
    case.write_text(CASE, encoding="utf-8")
    counted = dry_run_case(
        case,
        mesher=Component("fake_backend:SquareMesher", ENVIRONMENT),
        backend=candidates(counter="CountingBackend", warns="WarningBackend"),
    )
    assert counted.status == "counted", counted.issues
    assert counted.selection is not None and counted.selection["chosen"] == "counter"
    # A chosen backend without dry runs is refused, not passed over for another.
    refused = dry_run_case(
        case,
        mesher=Component("fake_backend:SquareMesher", ENVIRONMENT),
        backend=candidates(plain="FakeBackend", warns="CountingBackend"),
    )
    assert refused.status == "refused"
    assert [i.code for i in refused.issues] == ["run.dry_run_unsupported"]
    assert refused.selection is not None and refused.selection["chosen"] == "plain"


@pytest.mark.parametrize("rule", [rule for rule, _ in RULES])
def test_every_rule_is_in_the_record_schema(rule: str) -> None:
    assert rule in run_record_schema()["$defs"]["selection_rule"]["enum"]
