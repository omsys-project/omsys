"""What only the MFEM backend does: one process, no AMG, its own platforms (ADR 0026, ADR 0070).

Its results are checked by the benchmarks, in ``tests/adapters/test_benchmarks.py``.
"""

import json
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from engines import (
    CONVECTION,
    HERE,
    ROOT,
    backend,
    case_from,
    require,
    solve,
    square,
)
from jsonschema import Draft202012Validator

from omsys.adapters.mfem.backend import MfemBackend
from omsys.pipeline.interfaces import Mesh, MeshRegion, SICase, SolverChoices, manifest_schema


def test_capabilities(tmp_path: Path) -> None:
    manifest = backend("mfem", tmp_path).capabilities()
    assert manifest.name == "mfem"
    assert manifest.engine.startswith("PyMFEM 4.10.")
    assert manifest.parallel is False
    assert {name: s.analyses for name, s in manifest.physics.items()} == {
        "heat_transfer": ["steady"],
        "linear_elasticity": ["steady"],
    }
    Draft202012Validator(manifest_schema()).validate(json.loads(manifest.to_json()))
    # It runs where PyMFEM ships wheels, as its pixi environment says.
    pixi = tomllib.loads((ROOT / "pixi.toml").read_text("utf-8"))
    assert sorted(manifest.platforms) == sorted(pixi["feature"]["mfem"]["platforms"])


def codes(extra: str) -> list[tuple[str, str]]:
    case = case_from(square(CONVECTION, extra=extra))
    return [(i.code, i.pointer) for i in MfemBackend().validate(case).issues]


def test_algebraic_multigrid_is_refused() -> None:
    assert codes("solver: {linear: {method: iterative, preconditioner: amg}}") == [
        ("mfem.preconditioner_not_available", "/solver/linear/preconditioner")
    ]


def test_backend_options_are_refused() -> None:
    assert codes("solver: {backend_options: {mfem: {order: 3}}}") == [
        ("mfem.unknown_option", "/solver/backend_options/mfem")
    ]


REFUSED = {
    "ranks": (square(CONVECTION, extra="resources: {ranks: 4}"), "backend.unsupported_resources"),
    "transient": (
        square(
            CONVECTION + "\n    initial_temperature: 300 K",
            material="density: 2\n    specific_heat: 3",
            extra="solver: {time: {end: 1 s, step: 0.5 s}}",
        ),
        "backend.unsupported_analysis",
    ),
}
"""Cases MFEM refuses, one process and steady only, and the code it refuses each with."""


def refusals(tmp_path: Path) -> dict[str, str]:
    """Write each refused case into ``tmp_path``; return the environment the commands need."""
    require("mfem", "fenicsx")
    for name, (text, _) in REFUSED.items():
        (tmp_path / f"{name}.yaml").write_text(text, encoding="utf-8")
    return {
        "OMSYS_CONFIG": str(tmp_path / "no-config.toml"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }


def assert_names_fenicsx(document: dict[str, Any], name: str) -> None:
    """The refusal gives its code, and names FEniCSx as the backend that can run it (ADR 0068)."""
    from omsys.cli.commands import output_schema

    Draft202012Validator(output_schema()).validate(document)
    issues = {i["code"]: i for i in document["issues"]}
    assert REFUSED[name][1] in issues, document["issues"]
    assert issues["backend.cannot_run"]["alternatives"] == ["fenicsx"]


def test_a_refusal_names_fenicsx_through_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from omsys.cli import main

    for variable, value in refusals(tmp_path).items():
        monkeypatch.setenv(variable, value)
    for name in REFUSED:
        main(["check", str(tmp_path / f"{name}.yaml"), "--backend", "mfem", "--json"])
        assert_names_fenicsx(json.loads(capsys.readouterr().out), name)


def test_a_refusal_names_fenicsx_through_mcp(tmp_path: Path) -> None:
    import anyio
    from mcp import Client, StdioServerParameters

    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "omsys.cli", "mcp"],
        cwd=str(tmp_path),
        env={**os.environ, **refusals(tmp_path)},
    )

    async def session() -> list[dict[str, Any]]:
        async with Client(server, read_timeout_seconds=600) as client:
            documents = []
            for name in REFUSED:
                arguments = {"case": str(tmp_path / f"{name}.yaml"), "backend": "mfem"}
                result = await client.call_tool("check", arguments)
                assert result.structured_content is not None
                documents.append(result.structured_content)
            return documents

    for name, document in zip(REFUSED, anyio.run(session), strict=True):
        assert_names_fenicsx(document, name)


def test_a_mesh_of_order_three_is_refused(tmp_path: Path) -> None:
    # MFEM places nodes of order 3 and more where VTK's Lagrange cells do not.
    physics = "    boundary_conditions:\n      - {boundary: xmin, type: temperature, value: 300 K}"
    text = square(physics).replace(
        "geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}",
        "geometry: {file: square_order3.geo}",
    )
    run = solve(case_from(text, base=HERE), tmp_path, "mfem")
    assert [(i.code, i.pointer, i.found) for i in run.issues] == [
        ("mfem.unsupported_element", "/mesh", "order 3")
    ]
    assert run.results is None


def test_a_retry_choice_reaches_the_problem_with_jacobi(tmp_path: Path) -> None:
    """ADR 0080: the iterative alternative gets MFEM's own preconditioner."""
    from omsys.model.case_text import parse_case_text
    from omsys.model.validation import validate_case

    text = (
        "schema: omsys/v0.1\nproblem: {kind: field}\n"
        "geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}\n"
        "mesh: {generator: gmsh, size: 1}\nmaterials: {steel: {conductivity: 45}}\n"
        "physics:\n  body:\n    type: heat_transfer\n    region: domain\n"
        "    material: steel\n    boundary_conditions:\n"
        "      - {boundary: xmin, type: temperature, value: 300 K}\n"
    )
    validation = validate_case(parse_case_text(text))
    assert validation.ok, validation.issues
    choice = SolverChoices(linear_method="iterative", chosen_by="retry", reason="r")
    si = SICase.from_validation(validation).model_copy(update={"choices": choice})
    (tmp_path / "m.msh").write_text("", encoding="utf-8")
    regions = {
        "domain": MeshRegion(kind="domain", tag=1),
        "xmin": MeshRegion(kind="boundary", tag=2),
    }
    mesh = Mesh(
        path=tmp_path / "m.msh", format="msh4", dimension=2, regions=regions, nodes=4, cells=2
    )
    native = MfemBackend().translate(si, mesh, tmp_path / "native")
    linear = native.settings["linear_solver"]
    assert (linear["method"], linear["preconditioner"], linear["chosen_by"]) == (
        "iterative",
        "jacobi",
        "retry",
    )
