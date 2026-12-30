"""What only the OpenFOAM backend does: its container, refusals and residuals (ADR 0084).

Its results are checked by the benchmarks, in ``tests/adapters/test_benchmarks.py``.
"""

import json
import os
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any

import pytest
from engines import ROOT, VALID, backend, case_from, mesh_of, require, run_on, solve
from jsonschema import Draft202012Validator

from omsys.adapters.openfoam.backend import OpenfoamBackend, validate_case
from omsys.adapters.openfoam.container import (
    DOCKER_VARIABLE,
    IMAGE,
    LABEL,
    OPENFOAM_VERSION,
    docker_command,
)
from omsys.pipeline.interfaces import Resources, manifest_schema

CAVITY = (VALID / "lid_driven_cavity.yaml").read_text("utf-8")
SOLVER = "\nsolver: {nonlinear: {%s}}\n"


def test_capabilities_need_no_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DOCKER_VARIABLE, "/no/such/docker")
    manifest = OpenfoamBackend().capabilities()
    assert (manifest.name, manifest.engine, manifest.methods) == (
        "openfoam",
        f"OpenFOAM {OPENFOAM_VERSION}",
        ["fvm"],
    )
    assert {name: s.analyses for name, s in manifest.physics.items()} == {
        "incompressible_flow": ["steady"]
    }
    Draft202012Validator(manifest_schema()).validate(json.loads(manifest.to_json()))


def test_ci_downloads_the_image_the_backend_runs() -> None:
    pixi = tomllib.loads((ROOT / "pixi.toml").read_text("utf-8"))
    assert pixi["feature"]["dev"]["tasks"]["openfoam-image"]["cmd"] == f"docker pull {IMAGE}"


@pytest.mark.parametrize(
    ("docker", "code"),
    [
        (None, "openfoam.docker_unavailable"),
        ("exit 1", "openfoam.docker_unavailable"),
        ('[ "$1" = version ]', "openfoam.image_missing"),
        ("exit 0", None),
    ],
)
def test_a_container_that_cannot_start_is_refused_before_the_run(
    docker: str | None, code: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = tmp_path / "docker"
    if docker is not None:
        command.write_text(f"#!/bin/sh\n{docker}\n", encoding="utf-8")
        command.chmod(0o755)
    monkeypatch.setenv(DOCKER_VARIABLE, str(command))
    issues = OpenfoamBackend().validate(case_from("lid_driven_cavity.yaml")).issues
    assert [i.code for i in issues] == ([] if code is None else [code])
    assert all(i.fix for i in issues)


@pytest.mark.parametrize(
    ("extra", "code", "pointer"),
    [
        (
            "solver: {linear: {method: direct}}",
            "openfoam.setting_not_available",
            "/solver/linear",
        ),
        (
            "solver: {nonlinear: {absolute_tolerance: 1e-8}}",
            "openfoam.setting_not_available",
            "/solver/nonlinear/absolute_tolerance",
        ),
        (
            "solver: {backend_options: {openfoam: {writer: ascii}}}",
            "openfoam.unknown_option",
            "/solver/backend_options/openfoam",
        ),
    ],
)
def test_settings_it_cannot_apply_are_refused(extra: str, code: str, pointer: str) -> None:
    issues = validate_case(case_from(f"{CAVITY}\n{extra}\n"))
    assert [(i.code, i.pointer) for i in issues] == [(code, pointer)]


def test_three_dimensions_are_refused() -> None:
    text = CAVITY.replace(
        "    boundary_conditions:\n",
        "    boundary_conditions:\n"
        "      - {boundary: zmin, type: velocity, value: {x: 0 m/s}}\n"
        "      - {boundary: zmax, type: velocity, value: {x: 0 m/s}}\n",
    ).replace(geometry(CAVITY), "geometry: {shape: box, min: [0, 0, 0], max: [1, 1, 1]}")
    assert [i.code for i in validate_case(case_from(text))] == ["openfoam.two_dimensions_only"]


def geometry(text: str) -> str:
    """Return the geometry section of a case, as written."""
    lines = text.splitlines()
    start = next(n for n, line in enumerate(lines) if line.startswith("geometry:"))
    end = next(n for n in range(start + 1, len(lines)) if lines[n][:1].strip())
    return "\n".join(lines[start:end]).rstrip()


# --- with the container -----------------------------------------------------------------------


def test_the_cavity_runs_and_records_what_it_ran(tmp_path: Path) -> None:
    result = run_on("openfoam", tmp_path, CAVITY)
    assert result.ok, result.issues
    record = result.record
    settings = record["backend"]["settings"]
    assert settings["container_image"] == IMAGE
    assert settings["node_values"]["velocity"].startswith("interpolated")
    assert "no face on the boundary" in settings["node_values"]["pressure"]
    diagnostics = record["diagnostics"]
    cells = record["mesh"]["cells"]
    assert diagnostics["dofs"] == {"velocity": 2 * cells, "pressure": cells}
    assert [(r["system"], r["measure"]) for r in diagnostics["convergence"]] == [
        ("velocity", "nonlinear"),
        ("pressure", "nonlinear"),
    ]
    assert [(c["check"], c["status"]) for c in record["post_solve"]] == [
        ("convergence", "passed"),
        ("balance", "not_checked"),
    ]


def test_a_mesh_without_inner_cells_says_how_its_pressure_was_fitted(tmp_path: Path) -> None:
    coarse = CAVITY.replace("size: 0.05", "size: 1")
    run = solve(case_from(coarse), tmp_path, "openfoam")
    assert run.issues == [] and run.diagnostics is not None
    warned = [m.text for m in run.diagnostics.messages if m.severity == "warning"]
    assert any("too few cells away from the boundary" in text for text in warned)


def test_an_iteration_that_does_not_converge_is_an_error(tmp_path: Path) -> None:
    run = solve(case_from(CAVITY + SOLVER % "max_iterations: 5"), tmp_path, "openfoam")
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("backend.solver_failed", "/physics/cavity")
    ]
    assert run.results is None
    assert run.diagnostics is not None
    assert [r.iteration for r in run.diagnostics.convergence] == [5, 5]


def test_a_net_flow_through_the_boundary_is_refused(tmp_path: Path) -> None:
    inflow = "{boundary: xmin, type: velocity, value: {x: 1 m/s}}"
    walls = ", ".join(
        f"{{boundary: {b}, type: velocity, value: {{x: 0 m/s}}}}" for b in ("xmax", "ymin", "ymax")
    )
    start = CAVITY.index("    boundary_conditions:")
    text = f"{CAVITY[:start]}    boundary_conditions: [{inflow}, {walls}]\n"
    run = solve(case_from(text), tmp_path, "openfoam")
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("backend.net_boundary_flow", "/physics/cavity/boundary_conditions")
    ]
    assert "into the domain than out of it" in run.issues[0].message


def test_a_boundary_no_condition_covers_is_refused_on_the_mesh(tmp_path: Path) -> None:
    # `most` is the bottom and not the top: validation cannot tell, only the mesh can.
    text = CAVITY.replace("boundary: ymax", "boundary: most") + (
        "\nregions: {most: {dim: boundary, select: {plane: {point: [0, 0], normal: [0, 1]}}}}\n"
    )
    kept = [line for line in text.splitlines() if "boundary: ymin" not in line]
    text = "\n".join(kept) + "\n"
    run = solve(case_from(text), tmp_path, "openfoam")
    assert [i.code for i in run.issues] == ["model.boundary_without_condition"]
    assert run.native is None


def test_a_mesh_of_order_two_is_refused(tmp_path: Path) -> None:
    text = CAVITY.replace("size: 0.05", "size: 0.25\n  order: 2")
    run = solve(case_from(text), tmp_path, "openfoam")
    assert [(i.code, i.pointer) for i in run.issues] == [("openfoam.unsupported_element", "/mesh")]


def test_a_velocity_inside_the_domain_is_refused(tmp_path: Path) -> None:
    (tmp_path / "split.geo").write_text(SPLIT, encoding="utf-8")
    text = CAVITY.replace(geometry(CAVITY), "geometry: {file: split.geo}") + (
        "      - { boundary: middle, type: velocity, value: { x: 0 m/s } }\n"
    )
    run = solve(case_from(text, base=tmp_path), tmp_path, "openfoam")
    assert [(i.code, i.found) for i in run.issues] == [("openfoam.boundary_inside", "middle")]


SPLIT = """SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 0.5, 1};
Rectangle(2) = {0.5, 0, 0, 0.5, 1};
Coherence;
eps = 1e-3;
Physical Surface("domain") = Surface{:};
Physical Curve("xmin") = Curve In BoundingBox{-eps, -eps, -eps, eps, 1 + eps, eps};
Physical Curve("xmax") = Curve In BoundingBox{1 - eps, -eps, -eps, 1 + eps, 1 + eps, eps};
Physical Curve("ymin") = Curve In BoundingBox{-eps, -eps, -eps, 1 + eps, eps, eps};
Physical Curve("ymax") = Curve In BoundingBox{-eps, 1 - eps, -eps, 1 + eps, 1 + eps, eps};
Physical Curve("middle") = Curve In BoundingBox{0.5 - eps, -eps, -eps, 0.5 + eps, 1 + eps, eps};
"""
"""A square cut in two by a line inside it."""


def test_a_container_that_solves_nothing_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = tmp_path / "docker"  # answers questions, and cannot start a container
    docker.write_text('#!/bin/sh\n[ "$1" != run ] || exit 125\n', encoding="utf-8")
    docker.chmod(0o755)
    require("openfoam", "gmsh")
    monkeypatch.setenv(DOCKER_VARIABLE, str(docker))
    run = solve(case_from("lid_driven_cavity.yaml"), tmp_path, "openfoam")
    assert [(i.code, i.found) for i in run.issues] == [("openfoam.container_failed", "125")]


SLOW = CAVITY.replace("size: 0.05", "size: 0.0125") + SOLVER % (
    "relative_tolerance: 1e-15, max_iterations: 1000000"
)


def containers(directory: Path) -> list[str]:
    """Return the containers running for the OpenFOAM case of a native directory."""
    docker = docker_command()
    assert docker is not None
    label = f"label={LABEL}={directory / 'openfoam'}"
    command = [docker, "ps", "--quiet", "--filter", label]
    return subprocess.run(command, capture_output=True, check=True, text=True).stdout.split()


def wait_for(running: bool, directory: Path) -> None:
    for _ in range(100):
        if bool(containers(directory)) is running:
            return
        time.sleep(0.1)
    raise AssertionError(f"a container is {'not running' if running else 'left running'}")


def test_the_container_stops_at_the_wall_time(tmp_path: Path) -> None:
    case = case_from(SLOW)
    remote = backend("openfoam", tmp_path)
    native = remote.translate(case, mesh_of(case, tmp_path), tmp_path / "native")
    outcome = remote.run(native, Resources(wall_time=5))
    assert not outcome.succeeded
    issues = remote.diagnostics(native, outcome).issues
    assert [i.code for i in issues] == ["backend.timed_out"]
    wait_for(False, native.directory)


def test_the_container_stops_when_the_solver_process_is_killed(tmp_path: Path) -> None:
    from engines import ENGINES

    case = case_from(SLOW)
    remote = backend("openfoam", tmp_path)
    native = remote.translate(case, mesh_of(case, tmp_path), tmp_path / "native")
    python = ENGINES["openfoam"][1].python
    command = [*python, "-m", "omsys.adapters.openfoam.solver", str(native.directory)]
    with subprocess.Popen(command) as process:
        try:
            wait_for(True, native.directory)
        finally:
            os.kill(process.pid, signal.SIGKILL)  # it cannot clean up after itself
    wait_for(False, native.directory)


# --- through the command line and MCP ---------------------------------------------------------


def environment(tmp_path: Path) -> dict[str, str]:
    require("openfoam", "gmsh", "fenicsx")
    return {
        "OMSYS_CONFIG": str(tmp_path / "no-config.toml"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }


def assert_flow_loop(check: dict[str, Any], run: dict[str, Any], history: dict[str, Any]) -> None:
    """FEniCSx refuses the flow and names OpenFOAM; ``auto`` chooses it, and it converges."""
    issues = {i["code"]: i for i in check["issues"]}
    assert issues["backend.cannot_run"]["alternatives"] == ["openfoam"]
    assert run["ok"] is True, run["issues"]
    assert run["result"]["backend"] == "openfoam"
    assert {r["measure"] for r in history["result"]["history"]} == {"nonlinear"}


def test_a_flow_runs_through_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from omsys.cli import main
    from omsys.cli.commands import output_schema

    for variable, value in environment(tmp_path).items():
        monkeypatch.setenv(variable, value)
    case, output = str(VALID / "lid_driven_cavity.yaml"), str(tmp_path / "run")
    documents = []
    for command in (
        ["check", case, "--backend", "fenicsx"],
        ["run", case, "--backend", "auto", "--output", output],
        ["query", output, "convergence"],
    ):
        main([*command, "--json"])
        documents.append(json.loads(capsys.readouterr().out))
        Draft202012Validator(output_schema()).validate(documents[-1])
    assert_flow_loop(*documents)


def test_a_flow_runs_through_mcp(tmp_path: Path) -> None:
    import anyio
    from mcp import Client, StdioServerParameters

    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "omsys.cli", "mcp"],
        cwd=str(tmp_path),
        env={**os.environ, **environment(tmp_path)},
    )
    case, output = str(VALID / "lid_driven_cavity.yaml"), str(tmp_path / "run")

    async def session() -> list[dict[str, Any]]:
        async with Client(server, read_timeout_seconds=600) as client:
            documents = []
            for tool, arguments in (
                ("check", {"case": case, "backend": "fenicsx"}),
                ("run", {"case": case, "backend": "auto", "output": output}),
                ("query", {"run": output, "kind": "convergence"}),
            ):
                result = await client.call_tool(tool, arguments)
                assert result.structured_content is not None
                documents.append(result.structured_content)
            return documents

    assert_flow_loop(*anyio.run(session))
