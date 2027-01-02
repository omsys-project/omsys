"""Tests for dynamic systems (ADR 0130), with backends that solve nothing."""

import json
from pathlib import Path
from typing import Any

import pytest

from omsys.cli import components
from omsys.model.schema import load_schema
from omsys.pipeline.internal.run import Component
from test_cli import FAKES, call, codes
from test_mcp import session

CASE = """\
schema: omsys/v0.1
problem: {kind: dynamic_system}
parameters: {start: 10 mm}
system:
  constants: {w: 20 1/s}
  states:
    position: {initial: "${start}", rate: velocity}
    velocity: {initial: 0 m/s, scale: 1 m/s, rate: -w^2*position}
solver:
  time: {end: 2 s}
"""


def use(monkeypatch: pytest.MonkeyPatch, **backends: str) -> None:
    installed = {n: Component(f"fake_backend:{b}", FAKES) for n, b in backends.items()}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    use(monkeypatch, system="SystemBackend", field="FakeBackend")
    monkeypatch.setattr(components, "mesher", lambda: Component("no_such_mesher:Mesher", FAKES))
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    Path("case.yaml").write_text(CASE, "utf-8")
    return tmp_path


def test_a_system_runs_without_a_mesher(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, document = call(capsys, "run", "case.yaml", "--backend", "auto", "--output", "run")
    assert (code, codes(document)) == (0, [])
    result = document["result"]
    assert [(c["check"], c["status"]) for c in result["checks"]] == [
        ("convergence", "passed"),
        ("tolerance", "passed"),
    ]
    record = json.loads((folder / "run" / "run.json").read_text("utf-8"))
    assert (record["analysis"], record["mesh"], record["pictures"]) == ("transient", None, None)
    assert record["backend"]["name"] == "fake"
    (file,) = record["results"]
    assert (file["file"], file["format"]) == ("results/states.csv", "csv")
    assert [(f["name"], f["unit"], f["location"]) for f in file["fields"]] == [
        ("position", "m", "time"),
        ("velocity", "m/s", "time"),
    ]
    assert "`position` starts at 10 mm (0.01 m)" in " ".join(record["problem"]["statement"])
    report = (folder / "run" / "report.md").read_text("utf-8")
    assert "d(position)/dt = velocity" in report
    assert "## Mesh" not in report


def test_a_rate_that_uses_the_time_is_named_among_the_assumptions(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = CASE.replace("-w^2*position", "-w^2*position*cos(w*t)")
    for name, case in (("without", CASE), ("with", text)):
        Path("case.yaml").write_text(case, "utf-8")
        call(capsys, "run", "case.yaml", "--backend", "system", "--output", name)
        record = json.loads(Path(name, "run.json").read_text("utf-8"))
        (made,) = record["formulation"].values()
        assert any("stepped over" in a for a in made["assumptions"]) is (name == "with")


def test_queries(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    call(capsys, "run", "case.yaml", "--backend", "system", "--output", "run")
    code, document = call(capsys, "query", "run", "history", "position", "--samples", "3")
    assert code == 0
    found = document["result"]
    assert (found["written"], found["times"]) == (5, [0, 1, 2])
    assert found["values"] == pytest.approx([0.01, 1.01, 2.01])
    assert (found["min_at"], found["max_at"]) == (0, 2)
    assert found["mean"] == pytest.approx(1.01)
    _, document = call(capsys, "query", "run", "history", "position", "--time", "1.5")
    assert document["result"]["values"] == pytest.approx([1.51])
    _, document = call(capsys, "query", "run", "contents")
    assert [f["field"] for f in document["result"]["fields"]] == ["position", "velocity"]
    for argv, expected in (
        (["history", "position", "--time", "1.2"], "query.no_step_at_time"),
        (["history", "position", "--samples", "1"], "query.invalid_request"),
        (["history", "speed"], "query.unknown_field"),
        (["stats", "position"], "query.unsupported_result"),
        (["probe", "position", "--point", "0", "0"], "query.unsupported_result"),
    ):
        code, document = call(capsys, "query", "run", *argv)
        assert (code, codes(document)) == (1, [expected]), argv
    code, document = call(capsys, "picture", "run", "position")
    assert (code, codes(document)) == (1, ["query.unsupported_result"])


def test_a_backend_for_fields_refuses_it(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    refused = ["backend.unsupported_kind", "backend.cannot_run"]
    code, document = call(capsys, "check", "case.yaml", "--backend", "field")
    assert (code, codes(document)) == (1, refused)
    assert document["issues"][1]["alternatives"] == ["system"]
    code, document = call(capsys, "run", "case.yaml", "--backend", "field", "--output", "run")
    assert (code, codes(document)) == (1, refused)
    assert call(capsys, "check", "case.yaml", "--backend", "system")[0] == 0


def test_dry_run_counts_the_states(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, document = call(capsys, "dry-run", "case.yaml", "--backend", "system")
    assert codes(document) == []
    assert code == 0
    assert document["result"]["mesh"] is None
    assert document["result"]["dofs"] == {"states": 2}


@pytest.mark.parametrize(
    ("backend", "expected"),
    [
        ("LooseSystemBackend", "check.depends_on_tolerance"),
        ("WrongSystemBackend", "run.missing_result"),
    ],
)
def test_a_result_that_cannot_be_trusted_fails(
    backend: str,
    expected: str,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    use(monkeypatch, system=backend)
    code, document = call(capsys, "run", "case.yaml", "--backend", "system", "--output", "run")
    assert (code, codes(document)) == (1, [expected])
    assert document["result"]["status"] == "failed"


def test_sweep_and_study(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    vary = ("--vary", "start=10 mm, 20 mm", "--quantity", "final position")
    sweep = ("sweep", "case.yaml", *vary, "--backend", "system")
    code, document = call(capsys, *sweep, "--output", "sweep")
    assert (code, codes(document)) == (0, [])
    study = ("study", "case.yaml", "--quantity", "final position", "--backend", "system")
    code, document = call(capsys, *study, "--output", "study")
    assert (code, codes(document)) == (1, ["study.no_mesh"])


def test_over_mcp(folder: Path) -> None:
    run = str(folder / "run")
    calls: list[tuple[str, dict[str, Any]]] = [
        ("schema", {"name": "dynamic_system"}),
        ("check", {"case": str(folder / "case.yaml"), "backend": "system"}),
        ("run", {"case": str(folder / "case.yaml"), "backend": "system", "output": run}),
        ("query", {"run": run, "kind": "history", "field": "velocity", "time": 2.0}),
    ]
    _, documents = session(calls)
    assert [d["ok"] for d in documents] == [True] * 4, documents
    assert documents[3]["result"]["values"] == pytest.approx([2.0])


def test_the_two_case_schemas_share_their_parts() -> None:
    field, system = load_schema(), load_schema(kind="dynamic_system")
    shared = {k for k in system["$defs"] if k in field["$defs"]} - {"problem", "solver"}
    assert {"name", "placeholder", "quantity"} <= shared
    for name in shared:
        assert system["$defs"][name] == field["$defs"][name], name
    assert system["properties"]["parameters"] == field["properties"]["parameters"]
