"""Tests for the spread of results (ADR 0132), with backends that solve nothing.

The statistics of a real solver are checked by the benchmark heat_transfer/uncertain_wall.
"""

import json
import statistics
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.cli import components, main
from omsys.pipeline.internal.run import Component
from omsys.pipeline.internal.uncertainty import parse_distribution, samples_of
from test_cli import FAKES, codes, output_schema
from test_mcp import session
from test_sweep import CASE

SIZE = "size=uniform(100 mm, 200 mm)"
K = "k=normal(50 W/(m*K), 5 W/(m*K))"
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


def call(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    code = main([*argv, "--json"])
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    return code, document


def uncertainty(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    return call(capsys, "uncertainty", "case.yaml", *argv)


def test_the_statistics_are_those_of_the_samples(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asked = ("--vary", SIZE, "--vary", K, *HIGHEST, "--samples", "12")
    code, document = uncertainty(capsys, *asked, "-o", "out")
    result = document["result"]
    assert code == 0 and result["status"] == "done", document["issues"]
    assert result["samples"] == len(result["points"]) == 12 and result["seed"] == 1
    values = [p["values"][0] for p in result["points"]]
    found = result["quantities"][0]["statistics"]
    assert result["quantities"][0]["unit"] == "K"
    assert found["mean"] == pytest.approx(statistics.fmean(values))
    assert found["standard_deviation"] == pytest.approx(statistics.stdev(values))
    assert found["minimum"] == min(values) and found["maximum"] == max(values)
    low, middle, high = found["percentiles"].values()
    assert min(values) <= low < middle < high <= max(values)
    # The fake's values depend on the mesh alone.
    assert found["correlations"]["size"] > 0.9 > abs(found["correlations"]["k"])
    assert json.loads(Path("out/uncertainty.json").read_text("utf-8")) == result
    assert "standard error" in Path("out/uncertainty.md").read_text("utf-8")
    assert len(Path("out/uncertainty.csv").read_text("utf-8").splitlines()) == 13
    _, again = uncertainty(capsys, *asked, "-o", "again")
    assert again["result"]["points"] == result["points"]
    _, other = uncertainty(capsys, *asked, "--seed", "2", "-o", "other")
    assert other["result"]["points"] != result["points"]


def test_a_quantity_that_does_not_change_has_no_correlation(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["uncertainty", "case.yaml", "--vary", K, *HIGHEST, "--samples", "10", "-o", "out"]
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert "correlation with k: -" in out and "standard deviation 0 K" in out


@pytest.mark.parametrize(
    ("text", "shares"),
    [
        ("a=uniform(2 mm, 4 mm)", (2.2, 3, 3.8)),
        ("a=normal(3, 1)", (1.7184, 3, 4.2816)),
        ("a = lognormal(3 W/(m*K), 0.5)", (1.5806, 3, 5.6939)),
        ("a=normal(-1.5e3 Pa, .5 Pa)", (-1500.6408, -1500, -1499.3592)),
    ],
)
def test_distributions(text: str, shares: tuple[float, float, float]) -> None:
    made = parse_distribution(text)
    assert made.name == "a"
    assert [made.value(u) for u in (0.1, 0.5, 0.9)] == pytest.approx(shares, abs=1e-4)


def test_each_part_of_a_distribution_is_drawn_from_once() -> None:
    made = [parse_distribution("a=uniform(0, 20)"), parse_distribution("b=uniform(0, 20)")]
    drawn = samples_of(made, 20, seed=3)
    for name in "ab":
        assert sorted(int(sample[name]) for sample in drawn) == list(range(20))


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        ([*HIGHEST], "uncertainty.invalid_request"),
        (["--vary", K], "uncertainty.invalid_request"),
        (["--vary", K, "--vary", K, *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", K, "--samples", "9", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", K, "--samples", "1001", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=5", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=normal(5)", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=normal(5, x)", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=normal(5, 1e999)", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=normal(5, 0)", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=normal(5 mm, 1 cm)", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=uniform(5, 5)", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=lognormal(5, 1 mm)", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=lognormal(-5, 1)", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "k=beta(5, 1)", *HIGHEST], "uncertainty.invalid_request"),
        (["--vary", "length=uniform(1, 2)", *HIGHEST], "sweep.unknown_parameter"),
        (["--vary", "spare=uniform(1, 2)", *HIGHEST], "sweep.unused_parameter"),
        (["--vary", K, "--quantity", "highest temperature"], "study.invalid_quantity"),
        (["--vary", "size=uniform(1 s, 2 s)", *HIGHEST], "units.wrong_dimension"),
    ],
)
def test_requests_that_cannot_be_met_are_refused_before_solving(
    folder: Path, capsys: pytest.CaptureFixture[str], argv: list[str], code: str
) -> None:
    status, document = uncertainty(capsys, *argv, "-o", "out")
    assert status == 1 and codes(document) == [code]
    assert document["result"] is None and not Path("out").exists()


def test_a_sample_that_is_no_valid_case_stops_it_before_solving(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wide = "k=normal(5 W/(m*K), 50 W/(m*K))"  # half of it is below 0
    status, document = uncertainty(capsys, "--vary", wide, *HIGHEST, "-o", "out")
    assert status == 1 and document["result"] is None and not Path("out").exists()
    assert "at point" in document["issues"][0]["message"]


@pytest.mark.parametrize(
    ("backend", "quantity", "code"),
    [
        ("FailingBackend", "max temperature", "sweep.point_failed"),
        ("SizedBackend", "max stress", "query.unknown_field"),
    ],
)
def test_it_stops_without_statistics_at_a_sample_without_its_values(
    folder: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
    quantity: str,
    code: str,
) -> None:
    use(monkeypatch, backend)
    status, document = uncertainty(capsys, "--vary", K, "--quantity", quantity, "-o", "out")
    assert status == 1 and codes(document) == [code]
    result = document["result"]
    assert result["status"] == "failed" and len(result["points"]) == 1
    assert result["quantities"][0]["statistics"] is None
    assert "no statistics" in Path("out/uncertainty.md").read_text("utf-8")


def test_the_mcp_server_serves_it(folder: Path) -> None:
    wanted = {"case": str(folder / "case.yaml"), "quantities": ["max temperature"]}
    _, documents = session(
        [
            ("uncertainty", {**wanted, "vary": [K], "samples": 10, "output": str(folder / "a")}),
            ("uncertainty", {**wanted, "vary": ["k=5"]}),
        ]
    )
    for document in documents:
        Draft202012Validator(output_schema()).validate(document)
    assert len(documents[0]["result"]["points"]) == 10
    assert codes(documents[1]) == ["uncertainty.invalid_request"]


BENCHMARK = """\
benchmark: omsys-benchmark/v1
title: A fixture
problem: Values the fake backend writes, which no engine computes.
source: The fake backend writes 1 + x + h^2.
case: case.yaml
exact: {temperature: 1 + x}
command:
  name: uncertainty
  vary: ["k=normal(50 W/(m*K), 5 W/(m*K))"]
  quantities: [max temperature]
  samples: 10
  seed: 1
rules:
  - rule: result
    pointer: /quantities/0/statistics/standard_deviation
    expected: 0
    tolerance: 1.0e-12
    reason: the values do not depend on k
"""


def verify(capsys: pytest.CaptureFixture[str], text: str, output: str) -> dict[str, Any]:
    Path("benchmark.yaml").write_text(text, "utf-8")
    return call(capsys, "verify", "benchmark.yaml", "-o", output)[1]


def test_a_benchmark_can_judge_a_commands_result(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    passed = verify(capsys, BENCHMARK, "a")
    assert passed["ok"], passed["issues"]
    assert passed["result"]["rules"][0]["values"] == [0]
    failed = verify(capsys, BENCHMARK.replace("0/statistics", "7/statistics"), "b")
    assert codes(failed) == ["verify.rule_failed"]
    wrong = BENCHMARK.replace("expected: 0", "expected: 1")
    Path("benchmark.yaml").write_text(wrong, "utf-8")
    assert main(["verify", "benchmark.yaml", "-o", "text"]) == 1
    printed = capsys.readouterr()
    assert "statistics/standard_deviation, 1" in printed.out and "it is 0" in printed.err
    fake = Component("fake_backend:SizedBackend", FAKES)
    monkeypatch.setattr(components, "backends", lambda: {"a": fake, "b": fake})
    _, compared = call(capsys, "compare", "benchmark.yaml", "-o", "compared")
    assert compared["result"] is not None, compared["issues"]
    assert compared["result"]["rules"][0]["subject"].endswith("standard_deviation")
    assert [b["engine"] for b in compared["result"]["backends"]] != [None, None]


REFINEMENT = "refinement: {pointer: /mesh/size, values: [1, 2]}\n"
RATE = """\
  - {rule: max_error, field: temperature, norm: l2, tolerance: 1, reason: none}
"""


@pytest.mark.parametrize(
    "text",
    [
        BENCHMARK + RATE,
        BENCHMARK.replace(
            "command:", "refinement: {pointer: /mesh/size, values: [1, 2]}\ncommand:"
        ),
        BENCHMARK[: BENCHMARK.index("command:")] + BENCHMARK[BENCHMARK.index("rules:") :],
    ],
)
def test_benchmarks_that_mix_a_command_with_other_rules_are_refused(
    folder: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    document = verify(capsys, text, "c")
    assert codes(document) == ["verify.invalid_benchmark"]
