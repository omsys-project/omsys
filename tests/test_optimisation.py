"""Tests for optimisation (ADR 0133), with backends that solve nothing.

The fake's highest temperature is 2 + size², with the size in metres.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from omsys.cli import main
from omsys.pipeline.internal.optimisation import parse_constraint, parse_limits
from test_cli import codes
from test_mcp import session
from test_uncertainty import call, folder, use

__all__ = ["folder"]  # the fixture

SIZE = "size=50 mm, 300 mm"
LOWEST = ("--minimise", "max temperature")


def optimise(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    return call(capsys, "optimise", "case.yaml", *argv)


def metres(text: str) -> float:
    number, unit = text.split()
    assert unit == "mm"
    return float(number) / 1000


def test_the_best_point_is_found_and_written(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = optimise(capsys, "--vary", SIZE, *LOWEST, "-o", "out")
    result = document["result"]
    assert code == 0 and result["status"] == "done" and result["converged"], document["issues"]
    best = result["best"]
    assert best["parameters"] == {"size": "50.0 mm"} and best["at_limit"] == ["size"]
    row = next(p for p in result["points"] if p["directory"] == best["directory"])
    assert row["values"] == best["values"] == [best["objective"]] and row["feasible"] is True
    assert min(p["values"][0] for p in result["points"]) == best["objective"]
    assert json.loads(Path("out/optimisation.json").read_text("utf-8")) == result
    assert "At a limit: size" in Path("out/optimisation.md").read_text("utf-8")
    assert len(Path("out/optimisation.csv").read_text("utf-8").splitlines()) == (
        len(result["points"]) + 1
    )
    assert json.loads(Path("out", best["directory"], "run.json").read_text("utf-8"))


def test_a_parameter_can_be_the_objective_and_a_constraint_bounds_it(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asked = ("--maximise", "size", "--subject-to", "max temperature <= 2.04 K")
    code, document = optimise(capsys, "--vary", SIZE, *asked, "-o", "out")
    assert code == 0, document["issues"]
    best = document["result"]["best"]
    assert best["objective"] == best["parameters"]["size"] and best["at_limit"] == []
    assert best["values"][0] <= 2.04
    assert metres(best["objective"]) == pytest.approx(0.2, abs=0.01)
    assert False in [p["feasible"] for p in document["result"]["points"]]


def test_text_output(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["optimise", "case.yaml", "--vary", SIZE, *LOWEST, "--tolerance", "0.1", "-o"]
    assert main([*argv, "out"]) == 0
    out = capsys.readouterr().out
    assert "best: size = 50.0 mm" in out and "at a limit: size" in out
    assert main([*argv, "b", "--subject-to", "max temperature <= 1 K"]) == 1
    assert "no point that was solved meets every constraint" in capsys.readouterr().out


def test_constraints_no_point_meets(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    asked = (*LOWEST, "--subject-to", "max temperature <= 1 K", "--tolerance", "0.1")
    status, document = optimise(capsys, "--vary", SIZE, *asked, "-o", "out")
    assert status == 1 and codes(document) == ["optimise.infeasible"]
    assert document["result"]["best"] is None and document["result"]["converged"]
    assert "No point" in Path("out/optimisation.md").read_text("utf-8")


def test_a_search_that_made_its_runs(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status, document = optimise(capsys, "--vary", SIZE, *LOWEST, "--runs", "2", "-o", "out")
    assert status == 1 and codes(document) == ["optimise.not_converged"]
    result = document["result"]
    assert result["status"] == "failed" and len(result["points"]) == 2
    assert result["best"] is not None


def test_a_point_that_is_no_valid_case_is_gone_around(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from omsys.pipeline.internal import optimisation

    real = optimisation.cases_of

    def cases_of(text: str, points: Any, directory: Path) -> Any:
        if len(points) == 1 and metres(points[0]["size"]) < 0.1:  # not in the check before
            _, issues = real(text, [{"size": "-1 mm"}], directory)
            return [], issues
        return real(text, points, directory)

    monkeypatch.setattr(optimisation, "cases_of", cases_of)
    status, document = optimise(capsys, "--vary", SIZE, *LOWEST, "-o", "out")
    assert status == 0 and set(codes(document)) == {"optimise.point_avoided"}
    assert metres(document["result"]["best"]["parameters"]["size"]) == pytest.approx(0.1, abs=0.005)
    avoided = [p for p in document["result"]["points"] if p["status"] == "invalid"]
    assert avoided and all(p["feasible"] is None for p in avoided)


@pytest.mark.parametrize(
    ("backend", "asked", "code"),
    [
        ("FailingBackend", LOWEST, "sweep.point_failed"),
        ("SizedBackend", ("--minimise", "max stress"), "query.unknown_field"),
        (
            "SizedBackend",
            (*LOWEST, "--subject-to", "max temperature <= 1 mm"),
            "optimise.invalid_request",
        ),
    ],
)
def test_it_ends_when_the_first_point_says_nothing(
    folder: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
    asked: tuple[str, ...],
    code: str,
) -> None:
    use(monkeypatch, backend)
    status, document = optimise(capsys, "--vary", SIZE, *asked, "-o", "out")
    assert status == 1 and codes(document) == [code]
    assert document["result"]["status"] == "failed" and len(document["result"]["points"]) == 1


INVALID = "optimise.invalid_request"


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        ([*LOWEST], INVALID),
        (["--vary", SIZE], INVALID),
        (["--vary", SIZE, *LOWEST, "--maximise", "max temperature"], INVALID),
        (["--vary", "size=5 mm", *LOWEST], INVALID),
        (["--vary", "size=5 mm, 1 mm", *LOWEST], INVALID),
        (["--vary", "size=5 mm, 1 cm", *LOWEST], INVALID),
        (["--vary", SIZE, "--vary", SIZE, *LOWEST], INVALID),
        ([a for i in range(7) for a in ("--vary", f"p{i}=1, 2")] + [*LOWEST], INVALID),
        (["--vary", SIZE, "--minimise", "size"], INVALID),
        (["--vary", SIZE, *LOWEST, "--runs", "0"], INVALID),
        (["--vary", SIZE, *LOWEST, "--tolerance", "0.5"], INVALID),
        (["--vary", SIZE, *LOWEST, "--subject-to", "max temperature < 5 K"], INVALID),
        (["--vary", SIZE, *LOWEST, "--subject-to", "max temperature <= 5 degC"], INVALID),
        (["--vary", SIZE, *LOWEST, "--subject-to", "top temperature <= 5 K"], "study"),
        (["--vary", SIZE, "--minimise", "top temperature"], "study"),
        (["--vary", "length=1, 2", *LOWEST], "sweep.unknown_parameter"),
        (["--vary", "spare=1, 2", *LOWEST], "sweep.unused_parameter"),
        (["--vary", "size=-1 mm, 5 mm", *LOWEST], "schema"),
    ],
)
def test_requests_that_cannot_be_met_are_refused_before_solving(
    folder: Path, capsys: pytest.CaptureFixture[str], argv: list[str], code: str
) -> None:
    status, document = optimise(capsys, *argv, "-o", "out")
    found = codes(document)
    assert status == 1 and found and found[0].startswith(code), found
    assert document["result"] is None and not Path("out").exists()


def test_limits_and_constraints_are_read() -> None:
    limited = parse_limits("a = 2 mm, 4 mm")
    assert [limited.written(limited.at(x)) for x in (0, 0.5, 1)] == ["2.0 mm", "3.0 mm", "4.0 mm"]
    made = parse_constraint("max von_mises_stress in hole <= 100 MPa")
    assert made.quantity == "max von_mises_stress in hole" and made.limit == 1e8
    assert made.passed(1.5e8) == pytest.approx(0.5)
    least = parse_constraint("min temperature >= 300 K")
    assert least.passed(330) == pytest.approx(-0.1) and least.passed(270) == pytest.approx(0.1)


def test_the_mcp_server_serves_it(folder: Path) -> None:
    wanted = {"case": str(folder / "case.yaml"), "vary": [SIZE], "tolerance": 0.1}
    _, documents = session(
        [
            ("optimise", {**wanted, "minimise": "max temperature", "output": str(folder / "a")}),
            ("optimise", wanted),
        ]
    )
    assert documents[0]["result"]["best"]["parameters"] == {"size": "50.0 mm"}
    assert codes(documents[1]) == [INVALID]
