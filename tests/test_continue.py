"""Tests for going on from a checkpoint (ADR 0134), with backends that solve nothing.

That a continued run gives the numbers of one that was not stopped is checked by the benchmarks
heat_transfer/continued_run and linear_elasticity/continued_motion.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.cli import components, main
from omsys.pipeline.internal.run import Component
from test_cli import FAKES, codes, output_schema
from test_mcp import session

CASE = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 0.5}
materials:
  steel: {conductivity: 50 W/(m*K), density: 7850 kg/m^3, specific_heat: 460 J/(kg*K)}
physics:
  heat:
    type: heat_transfer
    region: domain
    material: steel
    source: {expression: "x", unit: W/m^3}
    initial_temperature: 300 K
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
solver:
  time: {end: 1 min, step: 10 s, checkpoints: {every: 20 s}}
"""


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    use(monkeypatch, "KeepingBackend")
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:FakeMesher", FAKES))
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    Path("case.yaml").write_text(CASE, "utf-8")
    return tmp_path


def use(monkeypatch: pytest.MonkeyPatch, backend: str) -> None:
    installed = {"only": Component(f"fake_backend:{backend}", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))


def run(
    capsys: pytest.CaptureFixture[str], output: str, *argv: str, case: str = CASE
) -> tuple[int, dict[str, Any]]:
    Path("case.yaml").write_text(case, "utf-8")
    code = main(["run", "case.yaml", "-o", output, *argv, "--json"])
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    return code, document


def until(end: str) -> str:
    return CASE.replace("end: 1 min", f"end: {end}")


def record(directory: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(Path(directory, "run.json").read_text("utf-8"))
    return found


def refusal(document: dict[str, Any]) -> dict[str, Any]:
    (issue,) = (i for i in document["issues"] if i["code"] == "run.cannot_continue")
    assert document["result"]["status"] == "refused"
    found: dict[str, Any] = issue
    return found


def test_a_run_goes_on_from_another(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, first = run(capsys, "one")
    assert code == 0
    assert (first["result"]["checkpoint"], first["result"]["continued_from"]) == (60.0, None)
    code, second = run(capsys, "runs/two", "--continue", "one", case=until("2 min"))
    assert code == 0, second["issues"]
    assert (second["result"]["checkpoint"], second["result"]["continued_from"]) == (120.0, 60.0)
    given = json.loads(Path("runs/two/native/case.json").read_text("utf-8"))["continued"]
    assert given == {"time": 60.0, "file": str(folder / "one/native/state")}
    assert Path("runs/two/mesh").is_dir() and record("runs/two")["mesh"]["file"].startswith("mesh/")
    assert not any("mesher" in step["step"] for step in record("runs/two")["steps"])


def test_the_record_names_every_run_before(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert record_of(capsys, "one")["continues"] is None
    record_of(capsys, "runs/two", "--continue", "one", case=until("2 min"))
    third = record_of(capsys, "three", "--continue", "runs/two", case=until("3 min"))
    assert [(r["directory"], r["until"]) for r in third["continues"]] == [
        ("../one", 60.0),
        ("../runs/two", 120.0),
    ]
    assert "Continued run" in Path("three/report.md").read_text("utf-8")


def record_of(
    capsys: pytest.CaptureFixture[str], output: str, *argv: str, case: str = CASE
) -> dict[str, Any]:
    code, document = run(capsys, output, *argv, case=case)
    assert code == 0, document["issues"]
    return record(output)


def test_a_run_that_failed_can_be_continued(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, "KeepingFailingBackend")
    code, document = run(capsys, "one")
    assert code == 1 and document["result"]["checkpoint"] == 60.0
    use(monkeypatch, "KeepingBackend")
    code, _ = run(capsys, "two", "--continue", "one", case=until("2 min"))
    assert code == 0


@pytest.mark.parametrize(
    ("case", "pointer"),
    [
        (CASE, "/solver/time/end"),
        (until("2 min").replace("50 W/", "51 W/"), "/materials/steel/conductivity"),
        (until("2 min").replace("W/m^3", "kW/m^3"), "/physics/heat/source"),
        (until("2 min").replace("step: 10 s", "step: 5 s"), "/solver/time/step"),
        (until("2 min").replace("size: 0.5", "size: 0.4"), "/mesh/size"),
        (until("2 min").replace('    source: {expression: "x", unit: W/m^3}\n', ""), "/physics"),
        (CASE[: CASE.index("solver:")], ""),
    ],
)
def test_another_problem_is_refused(
    folder: Path, capsys: pytest.CaptureFixture[str], case: str, pointer: str
) -> None:
    run(capsys, "one")
    code, document = run(capsys, "two", "--continue", "one", case=case)
    assert code == 1 and refusal(document)["pointer"].startswith(pointer)


def test_what_is_written_and_how_it_is_solved_may_change(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(capsys, "one")
    case = until("2 min").replace("checkpoints: {every: 20 s}", "output: {every: 30 s}")
    code, document = run(
        capsys, "two", "--continue", "one", case=case + "  linear: {method: direct}\n"
    )
    assert code == 0 and document["result"]["checkpoint"] is None


def test_a_run_without_a_checkpoint_is_refused(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(capsys, "one", case=CASE.replace(", checkpoints: {every: 20 s}", ""))
    _, document = run(capsys, "two", "--continue", "one", case=until("2 min"))
    assert "checkpoint" in refusal(document)["message"]
    _, document = run(capsys, "three", "--continue", "nowhere", case=until("2 min"))
    assert "nowhere" in refusal(document)["message"]


def test_a_changed_checkpoint_is_refused(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(capsys, "one")
    Path("one/native/state").write_bytes(b"other")
    _, document = run(capsys, "two", "--continue", "one", case=until("2 min"))
    assert "changed" in refusal(document)["message"]


def test_another_backend_is_refused(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run(capsys, "one")
    use(monkeypatch, "OtherKeepingBackend")
    _, document = run(capsys, "two", "--continue", "one", case=until("2 min"))
    issue = refusal(document)
    assert (issue["expected"], issue["found"]) == ("keeping", "other")


def test_a_backend_without_checkpoints_refuses_them(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, "CountingBackend")
    _, document = run(capsys, "one")
    assert "backend.unsupported_time_stepping" in codes(document)


def test_as_a_job_only_run_continues(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["start", "study", "case.yaml", "--continue", "one", "--json"])
    document = json.loads(capsys.readouterr().out)
    assert code == 1 and codes(document) == ["job.invalid_request"]


def test_through_the_mcp_server(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(capsys, "one")
    Path("case.yaml").write_text(until("2 min"), "utf-8")
    asked = {
        "case": str(folder / "case.yaml"),
        "output": str(folder / "two"),
        "continues": str(folder / "one"),
    }
    _, (document,) = session([("run", asked)])
    assert document["ok"] and document["result"]["continued_from"] == 60.0
