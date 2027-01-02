"""Tests for parameter sweeps (ADR 0126), with backends that solve nothing."""

import csv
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
parameters: {size: 50 mm, k: 50 W/(m*K), spare: 1}
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: "${size}"}
materials: {steel: {conductivity: "${k}"}}
physics:
  heat:
    type: heat_transfer
    region: domain
    material: steel
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
"""
SIZES = "size=200 mm, 100 mm"
HIGHEST = ("--quantity", "max temperature")


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    use(monkeypatch, "SizedBackend")
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SizedMesher", FAKES))
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    Path("case.yaml").write_text(CASE, "utf-8")
    return tmp_path


def use(monkeypatch: pytest.MonkeyPatch, backend: str) -> None:
    installed = {"only": Component(f"fake_backend:{backend}", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))


def sweep(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    code = main(["sweep", "case.yaml", *argv, "--json"])
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    return code, document


def test_every_combination_is_solved(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    conductivities = "k=10 W/(m*K), 20 W/(m*K)"
    code, document = sweep(capsys, "--vary", SIZES, "--vary", conductivities, *HIGHEST, "-o", "out")
    result = document["result"]
    assert code == 0 and result["status"] == "done"
    assert [list(p["parameters"].values()) for p in result["points"]] == [
        ["200 mm", "10 W/(m*K)"],
        ["200 mm", "20 W/(m*K)"],
        ["100 mm", "10 W/(m*K)"],
        ["100 mm", "20 W/(m*K)"],
    ]
    first, second, third, _ = (p["values"][0] for p in result["points"])
    assert first == second != third  # the fake's values depend on the mesh alone
    assert result["quantities"] == [{"quantity": "max temperature", "unit": "K"}]
    solved = json.loads(Path("out/point-4/run.json").read_text("utf-8"))
    assert solved["status"] == "succeeded"
    assert Path("case.yaml").read_text("utf-8") == CASE


def test_the_files_hold_the_result(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, document = sweep(capsys, "--vary", SIZES, *HIGHEST, "-o", "out")
    assert json.loads(Path("out/sweep.json").read_text("utf-8")) == document["result"]
    rows = list(csv.DictReader(Path("out/sweep.csv").read_text("utf-8").splitlines()))
    assert [row["size"] for row in rows] == ["200 mm", "100 mm"]
    values = [p["values"][0] for p in document["result"]["points"]]
    assert [float(row["max temperature (K)"]) for row in rows] == values
    assert "max temperature (K)" in Path("out/sweep.md").read_text("utf-8")
    assert Path("out/sweep.html").is_file()


def test_text_output_lists_the_points(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["sweep", "case.yaml", "--vary", SIZES, *HIGHEST, "-o", "out"]) == 0
    out = capsys.readouterr().out
    assert "point-2: succeeded, size = 100 mm" in out and "sweep.csv" in out


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        ([*HIGHEST], "sweep.invalid_request"),
        (["--vary", SIZES], "sweep.invalid_request"),
        (["--vary", "size", *HIGHEST], "sweep.invalid_request"),
        (["--vary", "size=1 mm,", *HIGHEST], "sweep.invalid_request"),
        (["--vary", "size=1 mm, 1 mm", *HIGHEST], "sweep.invalid_request"),
        (["--vary", "size=1 mm", "--vary", "size=2 mm", *HIGHEST], "sweep.invalid_request"),
        (["--vary", f"k={','.join(map(str, range(1, 1002)))}", *HIGHEST], "sweep.invalid_request"),
        (["--vary", "length=1 mm", *HIGHEST], "sweep.unknown_parameter"),
        (["--vary", "spare=2", *HIGHEST], "sweep.unused_parameter"),
        (["--vary", SIZES, "--quantity", "highest temperature"], "study.invalid_quantity"),
        (["--vary", "size=50 mm, 5 s", *HIGHEST], "units.wrong_dimension"),
    ],
)
def test_sweeps_that_cannot_be_made_are_refused_before_solving(
    folder: Path, capsys: pytest.CaptureFixture[str], argv: list[str], code: str
) -> None:
    status, document = sweep(capsys, *argv, "-o", "out")
    assert status == 1 and codes(document) == [code]
    assert document["result"] is None and not Path("out").exists()


def test_a_point_that_fails_does_not_stop_the_others(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, "FailingBackend")
    status, document = sweep(capsys, "--vary", SIZES, *HIGHEST, "-o", "out")
    assert status == 1 and codes(document) == ["sweep.point_failed"] * 2
    assert document["result"]["status"] == "failed"
    assert [p["values"] for p in document["result"]["points"]] == [[None], [None]]


def test_a_quantity_that_is_not_there_is_an_error(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wanted = (*HIGHEST, "--quantity", "max stress")
    status, document = sweep(capsys, "--vary", "size=100 mm", *wanted, "-o", "out")
    assert status == 1 and codes(document) == ["query.unknown_field"]
    assert document["result"]["points"][0]["values"][0] is not None
    assert document["result"]["quantities"][1]["unit"] is None


def test_the_mcp_server_serves_sweeps(folder: Path) -> None:
    wanted = {"case": str(folder / "case.yaml"), "quantities": ["max temperature"]}
    _, documents = session(
        [
            ("sweep", {**wanted, "vary": [SIZES], "output": str(folder / "a")}),
            ("sweep", {**wanted, "vary": ["length=1"]}),
        ]
    )
    for document in documents:
        Draft202012Validator(output_schema()).validate(document)
    assert len(documents[0]["result"]["points"]) == 2
    assert codes(documents[1]) == ["sweep.unknown_parameter"]
