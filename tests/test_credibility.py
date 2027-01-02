"""Tests for the credibility summary of a run (ADR 0107)."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.cli import components, main
from omsys.pipeline.internal.credibility import STATUSES, brief, summary
from omsys.pipeline.internal.run import Component
from test_cli import BALANCED, CASE, FAKES, call, output_schema, write_rule_benchmarks
from test_mcp import session

QUALITY = {"minimum": 0.4, "percentile_5": 0.5, "median": 0.9, "poor": 0, "threshold": 0.1}


def record(**changes: Any) -> dict[str, Any]:
    made: dict[str, Any] = {
        "analysis": "steady",
        "formulation": {"body": {"physics": "linear_elasticity"}},
        "backend": {"name": "fenicsx"},
        "mesh": {"regions": {"domain": {"quality": QUALITY}, "xmin": {"quality": None}}},
        "post_solve": [
            {"check": "convergence", "physics": None, "status": "passed", "reason": "r"},
            {"check": "balance", "physics": "body", "status": "not_checked", "reason": "r"},
        ],
        "assumptions": [
            {"assumption": "small_strain", "physics": "body", "status": "holds", "reason": "r"},
            {"assumption": "below_yield", "physics": "body", "status": "may_not_hold"}
            | {"reason": "r"},
        ],
    }
    return made | changes


def statuses(made: list[dict[str, Any]] | None) -> dict[str, str]:
    assert made is not None
    return {line["check"]: line["status"] for line in made}


def test_every_check_is_listed_also_those_not_done() -> None:
    assert statuses(summary(record())) == {
        "convergence": "passed",
        "balance": "not_evaluated",
        "small_strain": "passed",
        "below_yield": "warning",
        "mesh_quality": "passed",
        "mesh_study": "not_evaluated",
        "other_engine": "not_evaluated",
        "benchmarks": "passed",
        "validation": "not_evaluated",
    }


def test_poor_elements_are_a_warning() -> None:
    mesh = {"regions": {"domain": {"quality": QUALITY | {"poor": 3, "minimum": 0.01}}}}
    assert statuses(summary(record(mesh=mesh)))["mesh_quality"] == "warning"


@pytest.mark.parametrize(
    "change",
    [{"backend": {"name": "mine"}}, {"backend": {"name": "mfem"}, "analysis": "transient"}],
    ids=["backend", "time"],
)
def test_what_no_benchmark_covers_is_said(change: dict[str, Any]) -> None:
    made = summary(record(**change))
    assert statuses(made)["benchmarks"] == "not_evaluated"


def test_two_blocks_solved_as_one_system_have_benchmarks_of_their_own() -> None:
    both = {name: {"physics": "heat_transfer"} for name in ("a", "b")}
    made = summary(
        record(formulation=both, backend={"name": "fenicsx"}, coupling={"strategy": "monolithic"})
    )
    assert made is not None
    (line,) = [e for e in made if e["check"] == "benchmarks"]
    assert line["status"] == "passed" and "as one system" in line["reason"]


def test_a_run_that_solved_nothing_has_no_summary() -> None:
    assert summary(record(post_solve=None)) is None
    assert brief(None) is None


def test_a_coupled_case_has_the_checks_of_both_blocks_and_one_rest() -> None:
    blocks = {}
    for name, physics, backend in (
        ("flow", "thermal_flow", "openfoam"),
        ("plate", "heat_transfer", "fenicsx"),
    ):
        own = record(
            analysis="transient",
            formulation={name: {"physics": physics}},
            backend={"name": backend},
            assumptions=None,
        )
        blocks[name] = own | {"credibility": summary(own)}
    whole = record(
        analysis="transient",
        formulation={
            "flow": {"physics": "thermal_flow"},
            "plate": {"physics": "heat_transfer"},
        },
        backend=None,
        post_solve=None,
    )
    made = summary(whole, blocks)
    assert made is not None
    assert [e["subject"] for e in made if e["check"] == "convergence"] == ["flow", "plate"]
    assert [e["status"] for e in made if e["check"] == "benchmarks"] == ["passed"]
    assert sum(e["check"] == "validation" for e in made) == 1


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    installed = {"fake": Component("fake_backend:ReactingBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SquareMesher", FAKES))
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    Path("case.yaml").write_text(BALANCED, "utf-8")
    return tmp_path


def kept(directory: str) -> list[dict[str, Any]]:
    made = json.loads(Path(directory, "run.json").read_text("utf-8"))["credibility"]
    assert isinstance(made, list)
    return made


def test_a_run_gives_its_summary_everywhere(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, document = call(capsys, "run", "case.yaml", "-o", "out")
    shown = document["result"]["credibility"]
    assert tuple(shown) == STATUSES
    assert "balance of body" in shown["passed"] and "validation" in shown["not_evaluated"]
    report = Path("out/report.md").read_text("utf-8")
    assert "## What is known of this result" in report and "only measured data" in report
    _, document = call(capsys, "query", "out", "checks")
    assert document["result"]["credibility"] == kept("out")
    main(["run", "case.yaml", "-o", "text"])
    out = capsys.readouterr().out
    assert "not checked: " in out and "mesh study, other engine, benchmarks, validation\n" in out
    main(["query", "out", "checks"])
    assert "validation: not evaluated" in capsys.readouterr().out


def test_the_mcp_server_gives_it_too(folder: Path) -> None:
    _, documents = session(
        [("run", {"case": str(folder / "case.yaml"), "output": str(folder / "out")})]
    )
    Draft202012Validator(output_schema()).validate(documents[0])
    assert "validation" in documents[0]["result"]["credibility"]["not_evaluated"]


def test_a_mesh_study_is_added_to_the_finest_run(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = {"fake": Component("fake_backend:SizedBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SizedMesher", FAKES))
    Path("case.yaml").write_text(CASE.replace("size: 1 cm", "size: 50 mm"), "utf-8")
    call(
        capsys,
        "study",
        "case.yaml",
        "--quantity",
        "max temperature",
        "--quantity",
        "min stress",
        "-o",
        "out",
    )
    made = [e for e in kept("out/level-3") if e["check"] == "mesh_study"]
    assert [(e["subject"], e["status"]) for e in made] == [
        ("max temperature", "passed"),
        ("min stress", "not_evaluated"),
    ]
    assert Path("out/level-3", made[0]["source"]).is_file()
    assert "ever finer mesh" in Path("out/level-3/report.md").read_text("utf-8")
    assert statuses(kept("out/level-1"))["mesh_study"] == "not_evaluated"


def test_a_comparison_is_added_to_each_run(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = {
        "one": Component("fake_backend:FieldBackend", FAKES),
        "two": Component("fake_backend:FieldBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    write_rule_benchmarks(folder)
    _, document = call(capsys, "compare", "temporal.yaml", "-o", "out")
    assert document["ok"], document["issues"]
    for entry in document["result"]["backends"]:
        for level in entry["verification"]["levels"]:
            run = Path("out", entry["directory"], level["directory"])
            found = next(e for e in kept(str(run)) if e["check"] == "other_engine")
            assert found["status"] == "passed"
            assert (run / found["source"]).resolve() == Path("out/comparison.json").resolve()
