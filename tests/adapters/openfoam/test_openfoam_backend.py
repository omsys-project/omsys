"""What only the OpenFOAM backend does: its container, refusals and residuals (ADR 0084).

Its results are checked by the benchmarks, in ``tests/adapters/test_benchmarks.py``, and it is
used through the command line and MCP in ``tests/acceptance/test_lid_driven_cavity.py``.
"""

import json
import os
import signal
import socket
import subprocess
import threading
import time
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from engines import ENGINES, GMSH, ROOT, VALID, backend, case_from, mesh_of, require, run_on, solve
from jsonschema import Draft202012Validator

from omsys.adapters.gmsh import GMSH_MESHER
from omsys.adapters.openfoam.backend import OpenfoamBackend, validate_case
from omsys.adapters.openfoam.container import (
    DOCKER_VARIABLE,
    IMAGE,
    LABEL,
    OPENFOAM_VERSION,
    PRECICE_LIBRARY,
    docker_command,
    run_openfoam,
)
from omsys.adapters.openfoam.foam import judged, read_steps
from omsys.adapters.openfoam.relay import PortUnavailable, relay
from omsys.pipeline.interfaces import Resources, manifest_schema
from omsys.pipeline.internal.checks import post_solve
from omsys.pipeline.internal.coupling import parts
from omsys.pipeline.internal.run import Component, PerBlock, RunResult, run_case
from omsys.pipeline.internal.steps import preflight

COUPLED = ROOT / "benchmarks" / "coupled"
CAVITY = (VALID / "lid_driven_cavity.yaml").read_text("utf-8")
CHANNEL = (VALID / "heated_channel.yaml").read_text("utf-8")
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
        "incompressible_flow": ["steady", "transient"],
        "thermal_flow": ["transient"],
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


BOX = (VALID / "flow_in_a_box.yaml").read_text("utf-8")


def test_a_flow_in_a_box_runs_and_keeps_its_balance(tmp_path: Path) -> None:
    result = run_on("openfoam", tmp_path, BOX)
    assert result.ok, result.issues
    dofs, nodes = result.record["diagnostics"]["dofs"], result.record["mesh"]["nodes"]
    assert dofs == {"velocity": 3 * nodes, "pressure": nodes}


@pytest.mark.parametrize(
    ("old", "new", "code"),
    [
        ("size: 0.25", "size: 0.5, order: 2", "openfoam.unsupported_element"),
        ("y: 0.5 m/s", "z: 0.5 m/s", "backend.net_boundary_flow"),
    ],
)
def test_what_a_flow_in_a_box_cannot_be_is_refused(
    tmp_path: Path, old: str, new: str, code: str
) -> None:
    assert old in BOX
    run = solve(case_from(BOX.replace(old, new)), tmp_path, "openfoam")
    assert [i.code for i in run.issues] == [code]


def test_a_coupled_flow_in_three_dimensions_is_refused() -> None:
    whole = case_from((COUPLED / "channel_on_slab.case.yaml").read_text("utf-8"), COUPLED)
    beside = parts(whole)["flow"].coupling
    case = case_from(BOX).model_copy(update={"coupling": beside})
    assert "openfoam.two_dimensions_only" in [i.code for i in validate_case(case)]


@pytest.mark.parametrize(("file", "refused"), [("sheared_layers", True), ("one_way_force", False)])
def test_a_flow_that_a_solid_moves_is_not_solved_with_bdf2(file: str, refused: bool) -> None:
    text = (COUPLED / f"{file}.case.yaml").read_text("utf-8")
    case = parts(case_from(text.replace("implicit_euler", "bdf2"), COUPLED))["flow"]
    found = [(i.code, i.pointer) for i in validate_case(case) if "missing" not in i.code]
    assert found == ([("backend.unsupported_coupling", "/solver/time/scheme")] if refused else [])


def geometry(text: str) -> str:
    """Return the geometry section of a case, as written."""
    lines = text.splitlines()
    start = next(n for n, line in enumerate(lines) if line.startswith("geometry:"))
    end = next(n for n in range(start + 1, len(lines)) if lines[n][:1].strip())
    return "\n".join(lines[start:end]).rstrip()


# --- in a coupled run (ADR 0094) --------------------------------------------------------------


def test_the_libraries_are_built_for_the_release_the_container_runs() -> None:
    text = (ROOT / "tools" / "openfoam_precice" / "Dockerfile").read_text("utf-8")
    assert f"/openfoam{OPENFOAM_VERSION.removeprefix('v')}/etc/bashrc" in text


def test_a_coupled_case_needs_precice_for_the_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = tmp_path / "docker"
    command.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    command.chmod(0o755)
    monkeypatch.setenv(DOCKER_VARIABLE, str(command))
    monkeypatch.setattr("omsys.adapters.openfoam.container.PRECICE_FOLDER", tmp_path)
    whole = case_from((COUPLED / "channel_on_slab.case.yaml").read_text("utf-8"), COUPLED)
    case = parts(whole)["flow"]
    assert [i.code for i in OpenfoamBackend().validate(case).issues] == ["backend.precice_missing"]
    (tmp_path / PRECICE_LIBRARY).touch()
    assert OpenfoamBackend().validate(case).ok


@pytest.fixture
def relayed(tmp_path: Path) -> Iterator[tuple[int, int]]:
    """Relay a port with a stand-in for ``docker exec`` that runs here, on another port."""
    with socket.create_server(("127.0.0.1", 0)) as one, socket.create_server(("127.0.0.1", 0)) as b:
        outside, inside = one.getsockname()[1], b.getsockname()[1]
    command = tmp_path / "docker"
    command.write_text(f'#!/bin/sh\nshift 3\nexec "$1" "$2" "$3" {inside}\n', encoding="utf-8")
    command.chmod(0o755)
    with relay(str(command), "container", outside):
        yield outside, inside


def test_the_relay_carries_both_ways_to_the_end(relayed: tuple[int, int]) -> None:
    outside, inside = relayed
    sent = os.urandom(3_000_000)  # more than any buffer on the way

    def read(peer: socket.socket) -> bytes:
        return b"".join(iter(lambda: peer.recv(65536), b""))

    def answer() -> None:
        peer, _ = server.accept()
        with peer:
            peer.sendall(read(peer)[::-1])  # once the other side has sent all of it

    with socket.create_connection(("127.0.0.1", outside), timeout=60) as client:
        # Nothing listened inside when it connected: preCICE may take a while to.
        time.sleep(0.5)
        with socket.create_server(("127.0.0.1", inside)) as server:
            thread = threading.Thread(target=answer)
            thread.start()
            client.sendall(sent)
            client.shutdown(socket.SHUT_WR)
            assert read(client) == sent[::-1]
            thread.join()


def test_a_port_that_is_taken_is_reported() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        with pytest.raises(PortUnavailable, match=str(port)), relay("docker", "container", port):
            pass


def test_a_flow_cannot_take_a_temperature(tmp_path: Path) -> None:
    text = (COUPLED / "channel_on_slab.case.yaml").read_text("utf-8")
    swapped = text.replace("temperature, from: flow", "temperature, from: plate").replace(
        "heat_flux, from: plate", "heat_flux, from: flow"
    )
    assert swapped != text
    result = run_coupled(swapped, tmp_path)
    record = json.loads((result.directory / "run.json").read_text("utf-8"))
    assert record["status"] == "refused"
    assert {i.code for i in result.issues} == {"backend.unsupported_coupling"}


def test_a_solid_displaced_at_the_start_does_not_jump_the_flow(tmp_path: Path) -> None:
    text = (COUPLED / "sheared_layers.case.yaml").read_text("utf-8")
    start = next(line for line in text.splitlines() if line.endswith("unit: m}"))
    moved = text.replace(start, '      x: {expression: "0.01*(y + 0.5)", unit: m}')
    result = run_coupled(moved, tmp_path, solid="layer")
    assert [(i.code, i.pointer) for i in result.issues] == [
        ("backend.start_conflict", "/coupling/contact")
    ]


def test_a_flow_says_how_far_its_mesh_has_moved(tmp_path: Path) -> None:
    text = (COUPLED / "sheared_layers.case.yaml").read_text("utf-8")
    result = run_coupled(text.replace("end: 0.1 s", "end: 0.004 s"), tmp_path, solid="layer")
    assert result.ok, result.issues
    record = json.loads((result.directory / "blocks" / "flow" / "run.json").read_text("utf-8"))
    assert (result.directory / "blocks" / "flow" / "results" / "mesh_displacement.vtkhdf").is_file()
    told = [m["text"] for m in record["diagnostics"]["messages"] if m["severity"] == "warning"]
    assert ["'left'" in told[0], "'right'" in told[1]] == [True, True]


def test_the_container_stops_when_the_other_solver_fails(tmp_path: Path) -> None:
    text = (COUPLED / "channel_on_slab.case.yaml").read_text("utf-8")
    result = run_coupled(f"{text}  linear: {{method: cg, max_iterations: 1}}\n", tmp_path)
    assert not result.ok
    wait_for(False, result.directory / "blocks" / "flow" / "native")


def run_coupled(text: str, tmp_path: Path, solid: str = "plate") -> RunResult:
    """Run a case in ``benchmarks/coupled``, the flow on OpenFOAM and the solid on FEniCSx."""
    require("gmsh", "precice", "openfoam", "openfoam_precice")
    case = tmp_path / "case.yaml"
    case.write_text(text, "utf-8")
    return run_case(
        case,
        tmp_path / "run",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=PerBlock(
            {"flow": Component(*ENGINES["openfoam"]), solid: Component(*ENGINES["fenicsx"])}
        ),
        source_directory=COUPLED,
    )


# --- with the container -----------------------------------------------------------------------


def test_the_cavity_runs_and_records_what_it_ran(tmp_path: Path) -> None:
    result = run_on("openfoam", tmp_path, CAVITY)
    assert result.ok, result.issues
    record = result.record
    settings = record["backend"]["settings"]
    assert settings["container_image"] == IMAGE
    assert settings["node_values"]["velocity"].startswith("interpolated")
    assert "no face on a `velocity` or `slip` boundary" in settings["node_values"]["pressure"]
    diagnostics = record["diagnostics"]
    nodes = record["mesh"]["nodes"]  # one cell around each (ADR 0096)
    assert diagnostics["dofs"] == {"velocity": 2 * nodes, "pressure": nodes}
    assert [(r["system"], r["measure"]) for r in diagnostics["convergence"]] == [
        ("velocity", "nonlinear"),
        ("pressure", "nonlinear"),
    ]
    assert [(c["check"], c["status"]) for c in record["post_solve"]] == [
        ("convergence", "passed"),
        ("balance", "passed"),
        ("balance", "passed"),
    ]


def test_a_mesh_without_inner_cells_says_how_its_pressure_was_fitted(tmp_path: Path) -> None:
    coarse = CAVITY.replace("size: 0.05", "size: 0.5")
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


TURNED = """SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 1};
Rotate {{1, 0, 0}, {0, 0, 0}, Pi/2} { Surface{1}; }
Physical Surface("domain") = {1};
Physical Curve("lid") = {3};
Physical Curve("walls") = {1, 2, 4};
"""
"""A square in the x-z plane."""
APART = """SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 1};
Rectangle(2) = {%s, 0, 1, 1};
Coherence;
eps = 1e-3;
Physical Surface("domain") = Surface{:};
Physical Curve("lid") = Curve In BoundingBox{-eps, 1 - eps, -eps, 1 + eps, 1 + eps, eps};
all() = Curve{:};
lid() = Curve In BoundingBox{-eps, 1 - eps, -eps, 1 + eps, 1 + eps, eps};
all() -= lid();
Physical Curve("walls") = {all()};
"""
"""Two squares, the second with its corner at the point given."""


@pytest.mark.parametrize(
    ("geo", "code", "pointer"),
    [
        (TURNED, "openfoam.outside_xy_plane", "/geometry"),
        (APART % "2, 0", "backend.not_well_posed", "/physics/cavity/region"),
        (APART % "1, 1", "backend.not_well_posed", "/physics/cavity/region"),  # at a corner
    ],
)
def test_a_geometry_it_would_solve_wrongly_is_refused(
    geo: str, code: str, pointer: str, tmp_path: Path
) -> None:
    (tmp_path / "shape.geo").write_text(geo, encoding="utf-8")
    text = CAVITY.replace(geometry(CAVITY), "geometry: {file: shape.geo}")
    text = f"""{text[: text.index("    boundary_conditions:")]}    boundary_conditions:
      - {{boundary: walls, type: velocity, value: {{x: 0 m/s}}}}
      - {{boundary: lid, type: velocity, value: {{x: 1 m/s}}}}
"""
    run = solve(case_from(text, base=tmp_path), tmp_path, "openfoam")
    assert [(i.code, i.pointer) for i in run.issues] == [(code, pointer)]
    assert run.results is None


def test_a_uniform_flow_is_refused_before_it_iterates(tmp_path: Path) -> None:
    text = CAVITY.replace("x: 0 m/s", "x: 1 m/s")
    run = solve(case_from(text), tmp_path, "openfoam")
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("openfoam.uniform_flow", "/physics/cavity/boundary_conditions")
    ]
    assert not (tmp_path / "native" / "openfoam" / "simpleFoam.log").exists()


def iterations(*residuals: float) -> str:
    """Return the log of one time step with these residuals, one for each iteration."""
    solved = "DILUPBiCGStab:  Solving for T, Initial residual = %s, Final residual = 1e-9, No"
    return "Time = 0.5\n\n" + "".join(
        f"PIMPLE: iteration {n}\n{solved % value} Iterations 6\n"
        for n, value in enumerate(residuals, 1)
    )


@pytest.mark.parametrize(
    ("residuals", "iteration", "largest"),
    [
        ((1e-3, 4e-7, 1e-7), 3, 1e-7),
        ((1e-3, 3.9e-7, 1.3e-6), 2, 3.9e-7),  # round-off in the iteration after it converged
        ((1e-9, 1e-3, 1e-2), 2, 1e-3),  # an iteration before those two does not count
        ((1e-3, float("nan")), 1, 1e-3),
        ((1e-3,), 1, 1e-3),
    ],
)
def test_a_time_step_is_judged_by_the_better_of_its_last_two_iterations(
    residuals: tuple[float, ...], iteration: int, largest: float
) -> None:
    (step,) = read_steps(iterations(*residuals))
    assert judged(step) == (iteration, {"T": largest})


@pytest.mark.parametrize(("options", "as_user"), [("[]", True), ('["name=rootless"]', False)])
def test_the_container_writes_as_the_user(
    options: str, as_user: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker, given = tmp_path / "docker", tmp_path / "arguments"
    docker.write_text(
        f"#!/bin/sh\n[ \"$1\" = info ] && echo '{options}' || echo \"$@\" > '{given}'\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    monkeypatch.setenv(DOCKER_VARIABLE, str(docker))
    assert run_openfoam(tmp_path, "simpleFoam", None) == 0
    assert (f"--user={os.getuid()}:{os.getgid()}" in given.read_text("utf-8")) is as_user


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


def test_it_writes_every_step_and_keeps_its_length() -> None:
    step = "step: 0.1 s"
    asked = f"{step}, output: {{every: 0.2 s}}, adaptive: {{tolerance: 1 K}}"
    issues = preflight(OpenfoamBackend(), case_from(CHANNEL.replace(step, asked))).issues
    assert [(i.code, i.pointer) for i in issues if i.code.startswith("backend.")] == [
        ("backend.unsupported_time_stepping", "/solver/time/output"),
        ("backend.unsupported_time_stepping", "/solver/time/adaptive"),
    ]


# --- flow that carries heat (ADR 0093) ------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "step: 0.1 s",
            "step: 0.1 s, scheme: crank_nicolson",
            ("openfoam.setting_not_available", "/solver/time/scheme"),
        ),
        (
            "value: 5 W/m^2",
            'value: {expression: "5*t", unit: W/m^2}',
            ("openfoam.time_dependent_condition", "/physics/flow/boundary_conditions/4/value"),
        ),
    ],
)
def test_what_a_thermal_flow_cannot_have_is_refused(
    old: str, new: str, expected: tuple[str, str]
) -> None:
    assert CHANNEL.count(old) == 1
    issues = validate_case(case_from(CHANNEL.replace(old, new)))
    assert [(i.code, i.pointer) for i in issues] == [expected]


def test_a_thermal_flow_has_every_field_at_every_step(tmp_path: Path) -> None:
    run = solve(case_from(CHANNEL), tmp_path, "openfoam")
    assert run.issues == []
    assert run.results is not None
    assert [f.path.name for f in run.results.files] == [
        "velocity.vtkhdf",
        "pressure.vtkhdf",
        "temperature.vtkhdf",
    ]
    assert run.diagnostics is not None
    assert [(r.system, r.time) for r in run.diagnostics.convergence] == [
        (system, time) for time in (0.1, 0.2) for system in ("velocity", "pressure", "temperature")
    ]


def without_heat(text: str) -> str:
    """Return the heated channel's case as a flow alone."""
    text = text.replace("thermal_flow", "incompressible_flow")
    text = text.replace(", conductivity: 1 W/(m*K), specific_heat: 2 J/(kg*K)", "")
    kept = [
        line for line in text.splitlines() if "temperature" not in line and "heat_flux" not in line
    ]
    return "\n".join(kept) + "\n"


def test_a_flow_without_heat_runs_in_time_and_steady(tmp_path: Path) -> None:
    text = without_heat(CHANNEL)
    run = solve(case_from(text), tmp_path / "time", "openfoam")
    assert run.issues == []
    assert run.results is not None and run.diagnostics is not None
    assert [f.path.name for f in run.results.files] == ["velocity.vtkhdf", "pressure.vtkhdf"]
    assert [(r.system, r.time) for r in run.diagnostics.convergence] == [
        (system, time) for time in (0.1, 0.2) for system in ("velocity", "pressure")
    ]
    steady = text[: text.index("solver:")].replace("    initial_velocity: {x: 1 m/s}\n", "")
    run = solve(case_from(steady), tmp_path / "steady", "openfoam")
    assert run.issues == []
    assert run.diagnostics is not None
    assert {r.time for r in run.diagnostics.convergence} == {None}
    # The whole fluid moves as one when the wall does not hold it back.
    uniform = steady.replace("value: {x: 0 m/s}", "value: {x: 1 m/s}")
    run = solve(case_from(uniform), tmp_path / "uniform", "openfoam")
    assert [i.code for i in run.issues] == ["openfoam.uniform_flow"]


@pytest.mark.parametrize(
    ("given", "other", "failed"),
    [
        ("dynamic_viscosity: 0.1 ", "dynamic_viscosity: 0.2 ", "momentum"),
        ("conductivity: 1 ", "conductivity: 2 ", "energy"),
        ("velocity, value: {x: 1 m/s}", "velocity, value: {x: 1.5 m/s}", "mass"),
    ],
)
def test_the_results_of_another_case_fail_their_balance(
    tmp_path: Path, given: str, other: str, failed: str
) -> None:
    result = run_on("openfoam", tmp_path, CHANNEL)
    made = [c for c in result.record["post_solve"] if c["check"] == "balance"]
    assert [(c["quantity"], c["status"]) for c in made] == [
        (quantity, "passed") for quantity in ("mass", "momentum", "energy")
    ]
    assert given in CHANNEL
    wrong = case_from(CHANNEL.replace(given, other))
    checks, issues = post_solve(result.directory, wrong, result.record)
    assert [c["quantity"] for c in checks if c["status"] == "failed"] == [failed]
    assert [i.code for i in issues] == ["check.balance_failed"]


def test_a_density_that_changes_too_much_is_warned_of(tmp_path: Path) -> None:
    text = (VALID / "buoyant_channel.yaml").read_text("utf-8")
    result = run_on("openfoam", tmp_path, text, "small")
    assert result.ok and result.issues == [], result.issues
    made = {a["assumption"]: a["status"] for a in result.record["assumptions"]}
    assert made["small_density_change"] == "holds"
    assert "Boussinesq" in result.record["backend"]["settings"]["gravity"]
    text = text.replace("volumetric_expansion: 2e-3", "volumetric_expansion: 2e-2")
    result = run_on("openfoam", tmp_path, text, "large")
    assert "assumption.small_density_change" in [i.code for i in result.issues]
    # Without gravity nothing is assumed of the density.
    result = run_on("openfoam", tmp_path, CHANNEL, "none")
    assert "small_density_change" not in {a["assumption"] for a in result.record["assumptions"]}


def test_a_time_step_that_does_not_converge_is_named(tmp_path: Path) -> None:
    text = CHANNEL.rstrip() + "\n  nonlinear: {max_iterations: 2}\n"
    run = solve(case_from(text), tmp_path, "openfoam")
    assert [(i.code, i.pointer) for i in run.issues] == [("backend.solver_failed", "/physics/flow")]
    assert "the time step to t = 0.1 s did not converge" in run.issues[0].message
    assert run.results is None


@pytest.mark.parametrize("step", [1, 2])
def test_a_field_that_does_not_vary_converges_at_once(step: int, tmp_path: Path) -> None:
    # At rest and at one temperature: round-off must not be taken for a residual.
    text = CHANNEL.replace("x: 1 m/s", "x: 0 m/s").replace("value: 5 W/m^2", "value: 0 W/m^2")
    text = text.replace("value: 0 Pa", "value: 100000 Pa").replace("end: 0.2 s", f"end: 0.{step} s")
    run = solve(case_from(text), tmp_path, "openfoam")
    assert run.issues == []
    assert run.diagnostics is not None
    assert {r.residual for r in run.diagnostics.convergence} == {0.0}


def test_a_uniform_thermal_flow_is_refused(tmp_path: Path) -> None:
    text = CHANNEL.replace("type: velocity, value: {x: 0 m/s}", "type: slip")
    run = solve(case_from(text), tmp_path, "openfoam")
    assert [i.code for i in run.issues] == ["openfoam.uniform_flow"]


def test_a_closed_thermal_flow_must_balance(tmp_path: Path) -> None:
    text = CHANNEL.replace("type: pressure, value: 0 Pa", "type: slip")
    run = solve(case_from(text), tmp_path, "openfoam")
    assert [i.code for i in run.issues] == ["backend.net_boundary_flow"]
