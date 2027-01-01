"""A coupled run: two solvers at once, and one record of both (ADR 0091)."""

import json
import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from test_run_record import ENVIRONMENT, written

from omsys.pipeline.internal.limits import Limits
from omsys.pipeline.internal.run import (
    Component,
    PerBlock,
    RunResult,
    dry_run_case,
    run_case,
    run_record_schema,
)

CASE = Path(__file__).parents[1] / "model" / "cases" / "valid" / "coupled_plates.yaml"


def fake(name: str) -> Component:
    return Component(f"fake_backend:{name}", ENVIRONMENT)


def run(
    tmp_path: Path,
    plate: str = "CoupledBackend",
    block: str | None = None,
    mesher: str = "PlatesMesher",
    **changes: Any,
) -> RunResult:
    data = yaml.safe_load(CASE.read_text("utf-8"))
    resources = changes.pop("resources", None)
    if resources:
        data["resources"] = resources
    case = tmp_path / "plates.yaml"
    case.write_text(yaml.safe_dump(data, sort_keys=False), "utf-8")
    backend = (
        fake(plate) if block is None else PerBlock({"plate": fake(plate), "block": fake(block)})
    )
    return run_case(case, tmp_path / "run", mesher=fake(mesher), backend=backend, **changes)


def codes(issues: Any) -> list[str]:
    return [i["code"] if isinstance(i, dict) else i.code for i in issues]


def block_record(result: RunResult, name: str) -> dict[str, Any]:
    path = result.directory / "blocks" / name / "run.json"
    record: dict[str, Any] = json.loads(path.read_text("utf-8"))
    Draft202012Validator(run_record_schema()).validate(record)
    assert record == result.blocks[name]
    assert (path.parent / "report.md").is_file()
    return record


def test_both_solvers_run_at_the_same_time(tmp_path: Path) -> None:
    result = run(tmp_path, jobs_directory=tmp_path / "jobs", limits=Limits.defaults())
    assert result.ok, result.issues  # each fake waits for the other, so neither ran alone
    record = written(result)
    assert record["mesh"] is record["backend"] is record["diagnostics"] is None
    size = {"dimension": 2, "nodes": 4, "cells": 2}
    assert record["blocks"] == {
        name: {
            "directory": f"blocks/{name}",
            "status": "succeeded",
            "backend": "fake",
            "mesh": size,
        }
        for name in ("plate", "block")
    }
    assert [(r["block"], r["file"]) for r in record["results"]] == [
        ("plate", "blocks/plate/results/results.vtkhdf"),
        ("block", "blocks/block/results/results.vtkhdf"),
    ]
    coupling = record["coupling"]
    assert (coupling["steps"], coupling["steps_done"]) == (60, 2)
    assert (coupling["iterations"], coupling["most_iterations"]) == (6, 3)
    assert coupling["steps_not_converged"] == 0
    assert coupling["settings"]["chosen_by"]["acceleration"] == "omsys"
    for name in ("plate", "block"):
        own = block_record(result, name)
        assert own["status"] == "succeeded"
        assert list(own["formulation"]) == [name]
        assert own["case"]["hash"] == record["case"]["hash"]
        assert own["mesh"]["file"] == "mesh/mesh.msh"
    report = (result.directory / "report.md").read_text("utf-8")
    assert "## Coupling" in report and "## Mesh" not in report
    assert (result.directory / "coupling" / "precice-config.xml").is_file()


@pytest.mark.parametrize(
    ("plate", "block"), [("DyingBackend", "CoupledBackend"), ("CoupledBackend", "DyingBackend")]
)
def test_when_one_solver_gives_up_the_other_is_stopped(
    tmp_path: Path, plate: str, block: str
) -> None:
    started = time.monotonic()
    result = run(tmp_path, plate, block)
    assert time.monotonic() - started < 40  # the other would wait for ever
    record = written(result)
    dead, stopped = ("plate", "block") if plate == "DyingBackend" else ("block", "plate")
    assert record["status"] == "failed"
    assert [(i["code"], i["pointer"]) for i in record["issues"] if i["severity"] == "error"] == [
        ("backend.run_failed", f"/physics/{dead}")
    ]
    assert block_record(result, dead)["status"] == "failed"
    assert codes(block_record(result, stopped)["issues"])[-1] == "run.other_block_stopped"


def test_the_disk_limit_counts_both_blocks(tmp_path: Path) -> None:
    limits = Limits(ranks=2, wall_time=60, disk=1, jobs=1)
    result = run(tmp_path, limits=limits, jobs_directory=tmp_path / "jobs")
    assert result.record["status"] == "failed"
    assert "limits.disk_exceeded" in codes(result.issues)


def test_the_ranks_of_both_solvers_count(tmp_path: Path) -> None:
    limits = Limits(ranks=3, wall_time=60, disk=None, jobs=1)
    result = run(tmp_path, limits=limits, resources={"ranks": 2}, jobs_directory=tmp_path / "jobs")
    assert result.record["status"] == "refused"
    found = [i for i in result.issues if i.code == "limits.ranks_exceeded"]
    assert [(i.pointer, i.found) for i in found] == [("/resources/ranks", "4")]


def test_a_step_the_solvers_did_not_agree_in_fails_the_run(tmp_path: Path) -> None:
    result = run(tmp_path, "DisagreeingBackend")
    record = written(result)
    assert record["status"] == "failed"
    coupling = record["coupling"]
    assert (coupling["steps_done"], coupling["steps_not_converged"]) == (1, 1)
    assert (coupling["iterations"], coupling["most_iterations"]) == (53, 50)
    (issue,) = [i for i in result.issues if i.code == "run.coupling_not_converged"]
    assert issue.pointer == "/coupling/contact"
    assert "time step 2 of 60" in issue.message


def test_one_solver_may_ask_the_other_to_connect(tmp_path: Path) -> None:
    result = run(tmp_path, "ListeningBackend", "CoupledBackend")
    assert result.ok, result.issues
    text = (result.directory / "coupling" / "precice-config.xml").read_text("utf-8")
    port = (result.directory / "coupling" / "plate.here").read_text("utf-8")
    assert f'connector="plate" port="{port}"' in text
    assert (result.directory / "coupling" / "block.here").read_text("utf-8") == "None"


@pytest.mark.parametrize(
    ("plate", "block", "pointer"),
    [
        ("ListeningBackend", "ListeningBackend", "/coupling/contact"),
        ("FakeBackend", "CoupledBackend", "/coupling/contact"),
        ("TemperatureOnlyBackend", "CoupledBackend", "/coupling/contact"),
    ],
)
def test_backends_that_cannot_play_their_part_are_refused(
    tmp_path: Path, plate: str, block: str, pointer: str
) -> None:
    result = run(tmp_path, plate, block)
    record = written(result)
    assert record["status"] == "refused"
    assert ("backend.unsupported_coupling", pointer) in [(i.code, i.pointer) for i in result.issues]
    assert all(b["status"] == "refused" for b in record["blocks"].values())
    assert all(b["mesh"] is None for b in record["blocks"].values())


def test_a_condition_on_the_interface_by_another_name_is_refused(tmp_path: Path) -> None:
    result = run(tmp_path, mesher="SameNameMesher")
    assert written(result)["status"] == "refused"
    assert [(i.code, i.pointer) for i in result.issues if i.severity == "error"] == [
        ("coupling.condition_on_interface", "/physics/plate/boundary_conditions/0")
    ]


def test_backends_are_named_for_each_block_of_a_coupled_case(tmp_path: Path) -> None:
    result = run_case(
        CASE,
        tmp_path / "run",
        mesher=fake("PlatesMesher"),
        backend=PerBlock({"plate": fake("CoupledBackend")}),
    )
    assert codes(result.issues) == ["run.backend_for_each_block"]
    assert result.issues[0].alternatives == ("plate", "block")


def test_alternatives_are_not_retried(tmp_path: Path) -> None:
    result = run(tmp_path, retry_alternatives=True)
    assert result.record["status"] == "refused"
    assert codes(result.issues) == ["run.no_coupled_retry"]


def test_omsys_chooses_a_backend_for_each_block(tmp_path: Path) -> None:
    candidates = {"none": fake("FakeBackend"), "able": fake("CoupledBackend")}
    result = run_case(CASE, tmp_path / "run", mesher=fake("PlatesMesher"), backend=candidates)
    assert result.ok, result.issues
    for name in ("plate", "block"):
        assert block_record(result, name)["selection"]["chosen"] == "able"


def test_a_dry_run_counts_each_block(tmp_path: Path) -> None:
    done = dry_run_case(CASE, mesher=fake("PlatesMesher"), backend=fake("CoupledBackend"))
    assert done.ok, done.issues
    assert done.blocks is not None and done.dofs is None
    assert {name: b["dofs"] for name, b in done.blocks.items()} == {
        "plate": {"temperature": 4},
        "block": {"temperature": 4},
    }
