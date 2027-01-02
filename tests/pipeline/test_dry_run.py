"""Tests for dry runs: the unknowns of each system, counted without solving (ADR 0078).

The fake backends report fixture counts: these tests check how omsys asks for a count
and reports it, not any engine. Engine counts are checked against real runs in
tests/adapters/test_engines.py.
"""

import tempfile
from pathlib import Path

import omsys.adapters.gmsh  # noqa: F401  (registers the mesh.* codes, as the CLI does)
from omsys.pipeline.internal.run import Component, DryRunResult, dry_run_case
from omsys.pipeline.internal.runner import Environment

HERE = Path(__file__).parent
ENVIRONMENT = Environment("test", variables={"PYTHONPATH": str(HERE)})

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


def dry_run(tmp_path: Path, backend: str, text: str = CASE) -> DryRunResult:
    case = tmp_path / "case.yaml"
    case.write_text(text, encoding="utf-8")
    return dry_run_case(
        case,
        mesher=Component("fake_backend:SquareMesher", ENVIRONMENT),
        backend=Component(f"fake_backend:{backend}", ENVIRONMENT),
    )


def codes(result: DryRunResult) -> list[str]:
    return [i.code for i in result.issues if i.severity == "error"]


def leftovers() -> list[Path]:
    return list(Path(tempfile.gettempdir()).glob("omsys-dry-run-*"))


def test_a_dry_run_reports_the_mesh_and_the_count_and_leaves_nothing(tmp_path: Path) -> None:
    before = leftovers()
    result = dry_run(tmp_path, "CountingBackend")
    assert result.status == "counted", result.issues
    assert result.ok
    assert result.backend == "fake"
    assert result.mesh is not None
    regions = result.mesh.pop("regions")
    assert result.mesh == {"dimension": 2, "nodes": 4, "cells": 2}
    assert [r["name"] for r in regions] == ["domain", "xmax", "xmin", "ymax", "ymin"]
    assert result.dofs == {"temperature": 4}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["case.yaml"]
    assert leftovers() == before


def test_a_backend_without_dry_runs_is_refused_with_its_code(tmp_path: Path) -> None:
    result = dry_run(tmp_path, "FakeBackend")
    assert result.status == "refused"
    assert codes(result) == ["run.dry_run_unsupported"]
    assert result.mesh is None and result.dofs is None
    assert "omsys backends" in (result.issues[0].fix or "")


def test_an_invalid_case_is_reported_as_a_run_would(tmp_path: Path) -> None:
    result = dry_run(tmp_path, "CountingBackend", CASE.replace("steel: {", "iron: {"))
    assert result.status == "invalid"
    assert result.backend is None and result.dofs is None
    assert codes(result)


def test_a_count_of_nothing_is_a_coded_failure(tmp_path: Path) -> None:
    result = dry_run(tmp_path, "UncountingBackend")
    assert result.status == "failed"
    assert codes(result) == ["run.not_counted"]
    assert result.mesh is not None and result.dofs is None


def test_an_engine_that_fails_fails_the_dry_run(tmp_path: Path) -> None:
    result = dry_run(tmp_path, "FailingCounterBackend")
    assert result.status == "failed"
    assert codes(result) == ["backend.run_failed"]
    assert result.dofs is None
    # The engine log it names was in the removed directory: the fix does not point there.
    assert all("omsys-dry-run-" not in (i.fix or "") for i in result.issues)
    assert result.issues[0].fix == "run the case with `omsys run` to keep its engine log"
