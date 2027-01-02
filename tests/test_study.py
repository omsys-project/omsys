"""Tests for mesh studies (ADR 0106): the method on made-up values, and the command."""

import json
import math
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.cli import components, main
from omsys.pipeline.internal.run import Component
from omsys.pipeline.internal.study import (
    InvalidQuantity,
    estimate,
    observed_order,
    parse_quantity,
)
from test_cli import FAKES, codes, output_schema
from test_mcp import session

SIZES = (0.1, 0.05, 0.025)
CASE = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 50 mm}
materials: {steel: {conductivity: 50 W/(m*K)}}
physics:
  heat:
    type: heat_transfer
    region: domain
    material: steel
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
"""


def values(order: float, sizes: tuple[float, ...] = SIZES, sign: int = 1) -> list[float]:
    return [7 + sign * 3 * h**order for h in sizes]


# --- the method ----------------------------------------------------------------------------


@pytest.mark.parametrize("order", [0.5, 1, 2, 3])
@pytest.mark.parametrize("sizes", [SIZES, (0.1, 0.07, 0.03)])
@pytest.mark.parametrize("sign", [1, -1])
def test_the_order_of_a_power_law_is_found(
    order: float, sizes: tuple[float, ...], sign: int
) -> None:
    assert observed_order(sizes, values(order, sizes, sign)) == pytest.approx(order)


@pytest.mark.parametrize("sizes", [SIZES, (0.1, 0.07, 0.03)])
def test_a_power_law_extrapolates_to_its_limit(sizes: tuple[float, ...]) -> None:
    f = values(2, sizes)
    made = estimate(sizes, f, 2)
    assert made.verdict == "converging" and made.factor == 1.25
    assert made.extrapolated == pytest.approx(7)
    assert made.index == pytest.approx(1.25 * (f[-1] - 7))  # 1.25 times the true error


def test_an_order_off_the_methods_gets_the_larger_factor() -> None:
    f = values(1.5)
    made = estimate(SIZES, f, 2)
    assert made.verdict == "converging" and made.factor == 3
    assert made.index == pytest.approx(3 * (f[-1] - 7))
    fast = estimate(SIZES, values(3), 2)  # the order used is never above the method's
    assert fast.index == pytest.approx(3 * (values(3)[1] - values(3)[2]) / 3)


@pytest.mark.parametrize(
    ("found", "verdict"),
    [
        ([1.0, 1.2, 1.1], "oscillating"),
        ([1.0, 1.1, 1.3], "diverging"),
        ([1.0, 1.1, 1.2], "diverging"),
        (values(0.3), "not_asymptotic"),
        (values(5), "not_asymptotic"),
    ],
)
def test_values_that_do_not_converge_get_no_index(found: list[float], verdict: str) -> None:
    made = estimate(SIZES, found, 2)
    assert made.verdict == verdict
    assert made.index is None and made.extrapolated is None
    assert made.reason


def test_values_that_do_not_change_are_resolved() -> None:
    made = estimate(SIZES, [5.0, 5.0 + 1e-13, 5.0], 2)
    assert made.verdict == "resolved"
    assert made.index is not None and made.index < 1e-8


# --- what to measure -----------------------------------------------------------------------


def test_quantities_are_read() -> None:
    hole = parse_quantity("max stress.xx in hole")
    assert (hole.kind, hole.field, hole.component, hole.region) == ("max", "stress", "xx", "hole")
    point = parse_quantity("probe temperature at 0.1, 20 mm of plate")
    assert (point.point, point.block) == ((0.1, "20 mm"), "plate")
    assert parse_quantity("integral heat_flux.x").region is None


@pytest.mark.parametrize(
    "text",
    ["", "max", "largest temperature", "probe temperature", "max temperature near hole"],
)
def test_other_texts_are_refused(text: str) -> None:
    with pytest.raises(InvalidQuantity) as caught:
        parse_quantity(text)
    assert caught.value.issue.code == "study.invalid_quantity"


# --- the command ---------------------------------------------------------------------------


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    installed = {"sized": Component("fake_backend:SizedBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    use_mesher(monkeypatch, "SizedMesher")
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    Path("case.yaml").write_text(CASE, "utf-8")
    return tmp_path


def use_mesher(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setattr(components, "mesher", lambda: Component(f"fake_backend:{name}", FAKES))


def study(
    capsys: pytest.CaptureFixture[str], *argv: str, case: str = "case.yaml"
) -> tuple[int, dict[str, Any]]:
    code = main(["study", case, *argv, "--json"])
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    return code, document


def test_a_study_estimates_the_error_of_the_cases_mesh(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = study(
        capsys, "--quantity", "max temperature", "--quantity", "mean temperature", "-o", "out"
    )
    assert code == 0 and document["ok"] and codes(document) == []
    result = document["result"]
    assert [level["factor"] for level in result["levels"]] == [4, 2, 1]
    assert result["levels"][-1]["h"] == pytest.approx(0.05 / math.sqrt(2), rel=1e-3)
    highest, mean = result["quantities"]
    assert highest["verdict"] == mean["verdict"] == "converging"
    assert highest["unit"] == "K" and highest["expected_order"] == 2
    assert highest["orders"] == [pytest.approx(2, abs=0.05)]
    assert highest["extrapolated"] == pytest.approx(2, abs=1e-3)
    assert abs(highest["values"][-1] - 2) <= highest["gci"]
    assert json.loads(Path("out/study.json").read_text("utf-8")) == result
    report = Path("out/study.md").read_text("utf-8")
    assert "max temperature" in report and "GCI" in report
    assert Path("out/study.html").is_file() and Path("out/level-3/run.json").is_file()
    assert Path("case.yaml").read_text("utf-8") == CASE


def test_more_levels_and_another_ratio(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, document = study(
        capsys, "--quantity", "max temperature", "--levels", "4", "--ratio", "1.5", "-o", "out"
    )
    result = document["result"]
    assert [level["factor"] for level in result["levels"]] == [3.375, 2.25, 1.5, 1]
    assert len(result["quantities"][0]["orders"]) == 2


def test_the_sizes_near_regions_are_scaled_too(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    near = "size: 50 mm, refine: [{near: xmin, size: 10 mm, distance: 50 mm}]"
    Path("case.yaml").write_text(CASE.replace("size: 50 mm", near), "utf-8")
    study(capsys, "--quantity", "max temperature", "-o", "out")
    coarse = json.loads(Path("out/cases/level-1.json").read_text("utf-8"))["mesh"]
    assert coarse["size"] == "0.2 m"
    assert coarse["refine"][0]["size"] == "0.04 m"
    assert coarse["refine"][0]["distance"] == "50 mm"


def test_text_output_gives_the_value_and_its_error(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["study", "case.yaml", "--quantity", "max temperature", "-o", "out"]) == 0
    out = capsys.readouterr().out
    assert "done: case.yaml" in out
    assert "error of the mesh: up to" in out and "converging" in out


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        ([], "study.invalid_request"),
        (["--quantity", "max temperature", "--levels", "2"], "study.invalid_request"),
        (["--quantity", "max temperature", "--ratio", "1"], "study.invalid_request"),
        (["--quantity", "highest temperature"], "study.invalid_quantity"),
        (["--quantity", "max temperature", "--backend", "nope"], "cli.unknown_backend"),
    ],
)
def test_requests_that_cannot_be_met_are_refused_before_solving(
    folder: Path, capsys: pytest.CaptureFixture[str], argv: list[str], code: str
) -> None:
    status, document = study(capsys, *argv, "-o", "out")
    assert status == 1 and codes(document) == [code]
    assert document["result"] is None and not Path("out/level-1").exists()


def test_a_field_the_run_did_not_write_is_an_error(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, document = study(capsys, "--quantity", "max stress", "-o", "out")
    assert status == 1 and codes(document) == ["query.unknown_field"]
    assert document["result"]["status"] == "failed"
    assert document["result"]["quantities"][0]["verdict"] == "not_measured"


def test_a_mesh_from_a_file_cannot_be_studied(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case = CASE.replace("geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}\n", "")
    case = case.replace("{generator: gmsh, size: 50 mm}", "{file: square.msh}")
    Path("case.yaml").write_text(case, "utf-8")
    status, document = study(capsys, "--quantity", "max temperature", "-o", "out")
    assert status == 1 and "study.mesh_fixed" in codes(document)


def test_meshes_that_stay_the_same_are_an_error(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    use_mesher(monkeypatch, "FakeMesher")
    status, document = study(capsys, "--quantity", "max temperature", "-o", "out")
    assert status == 1 and codes(document) == ["study.not_refined"]


def test_a_level_that_fails_stops_the_study(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    failing = {"failing": Component("fake_backend:FailingBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(failing))
    status, document = study(capsys, "--quantity", "max temperature", "-o", "out")
    assert status == 1 and codes(document) == ["study.level_failed"]
    assert len(document["result"]["levels"]) == 1


def test_no_estimate_is_a_warning(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def wave(*_: Any) -> tuple[float, str]:
        return next(numbers), "K"

    numbers = iter([1.0, 2.0, 1.5])
    monkeypatch.setattr("omsys.pipeline.internal.study.measure", wave)
    status, document = study(capsys, "--quantity", "max temperature", "-o", "out")
    assert status == 0 and codes(document) == ["study.no_estimate"]
    row = document["result"]["quantities"][0]
    assert row["verdict"] == "oscillating" and row["gci"] is None


def test_the_mcp_server_serves_studies(folder: Path) -> None:
    wanted = {"case": str(folder / "case.yaml"), "quantities": ["max temperature"]}
    _, documents = session(
        [
            ("study", {**wanted, "output": str(folder / "a")}),
            ("study", {**wanted, "levels": 2}),
        ]
    )
    for document in documents:
        Draft202012Validator(output_schema()).validate(document)
    assert documents[0]["result"]["quantities"][0]["verdict"] == "converging"
    assert codes(documents[1]) == ["study.invalid_request"]


# --- the benchmark rule --------------------------------------------------------------------

BENCHMARK = """\
benchmark: omsys-benchmark/v1
title: A fixture of second order
description: Values the fake backend writes, which no engine computes.
problem: Values the fake backend writes, which no engine computes.
source: The fake backend writes 1 + x + h^2.
case: case.yaml
exact: {temperature: 1 + x}
refinement: {pointer: /mesh/size, values: [0.2, 0.1, 0.05]}
rules:
  - rule: mesh_study
    quantity: max temperature
    value: 2
    expected: 2
    tolerance: 0.1
    reason: the fixture is of second order
"""


def verify(capsys: pytest.CaptureFixture[str], text: str, output: str) -> dict[str, Any]:
    Path("benchmark.yaml").write_text(text, "utf-8")
    main(["verify", "benchmark.yaml", "-o", output, "--json"])
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    return document


def test_a_benchmark_can_judge_a_mesh_study(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    passed = verify(capsys, BENCHMARK, "a")
    assert passed["ok"], passed["issues"]
    rule = passed["result"]["rules"][0]
    assert rule["status"] == "passed" and rule["order"] == pytest.approx(2, abs=0.05)
    for n, (old, new) in enumerate(
        [("    value: 2\n", "    value: 3\n"), ("    expected: 2\n", "    expected: 1.5\n")]
    ):
        failed = verify(capsys, BENCHMARK.replace(old, new), f"b{n}")
        assert codes(failed) == ["verify.rule_failed"]
    main(["verify", "benchmark.yaml", "-o", "text"])
    assert "mesh study of max temperature, order" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("old", "new"), [("[0.2, 0.1, 0.05]", "[0.2, 0.1]"), ("quantity: max ", "quantity: most ")]
)
def test_a_mesh_study_rule_that_cannot_be_judged_is_refused(
    folder: Path, capsys: pytest.CaptureFixture[str], old: str, new: str
) -> None:
    document = verify(capsys, BENCHMARK.replace(old, new), "c")
    assert codes(document) == ["verify.invalid_benchmark"]
