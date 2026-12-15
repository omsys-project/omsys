"""Exact and manufactured solutions, solved by every engine (ADR 0010, ADR 0069, ADR 0070).

Each case is meshed by the Gmsh mesher and solved by each backend through the
isolated runner, then checked against the exact solution at the nodes of the result
files as read back from disk. The same mesh gives both engines the same nodes.
"""

import json
import math
import subprocess
from pathlib import Path

import pytest
from engines import (
    CONVECTION,
    ENGINES,
    EXACT,
    FLUX,
    HERE,
    LINEAR,
    NU,
    PULL,
    ROLLERS,
    ROOT,
    VALID,
    VON_MISES_PLANE_STRAIN,
    E,
    S,
    backend,
    case_from,
    elastic,
    field_error,
    mesh_of,
    nodal_error,
    open_with_vtk,
    require,
    run_on,
    solve,
    square,
    uniaxial,
)
from jsonschema import Draft202012Validator

from omsys.pipeline.interfaces import Resources

SQUARE = ROOT / "benchmarks" / "heat_transfer" / "manufactured_square.yaml"

pytestmark = pytest.mark.parametrize("engine", sorted(ENGINES))


# --- heat conduction -----------------------------------------------------------------------


@pytest.mark.parametrize(("physics", "name"), [(FLUX, "heat_flux"), (CONVECTION, "convection")])
def test_linear_solution_is_exact(engine: str, physics: str, name: str, tmp_path: Path) -> None:
    run = solve(case_from(square(physics)), tmp_path, engine)
    assert run.issues == []
    assert nodal_error(run, LINEAR) < 1e-8, name
    assert run.diagnostics is not None and run.diagnostics.converged


def test_cube_linear_solution_is_exact(engine: str, tmp_path: Path) -> None:
    text = square(CONVECTION, size="0.5").replace(
        "{shape: rectangle, min: [0, 0], max: [1, 1]}",
        "{shape: box, min: [0, 0, 0], max: [1, 1, 1]}",
    )
    run = solve(case_from(text), tmp_path, engine)
    assert run.issues == []
    assert nodal_error(run, LINEAR) < 1e-8


def test_boundary_value_is_checked_only_on_its_boundary(engine: str, tmp_path: Path) -> None:
    # 400 - 500 x is 400 K on xmin and negative across most of the square.
    physics = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: {expression: "400 - 500*x"}}
      - {boundary: xmax, type: convection, coefficient: 10 W/(m^2*K),
         ambient: {expression: "300 - 400*(1 - x)"}}"""
    run = solve(case_from(square(physics)), tmp_path, engine)
    assert run.issues == []


BELOW_ZERO = {
    "temperature": """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: {expression: "100 - 200*y"}}""",
    "ambient": """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: xmax, type: convection, coefficient: 10 W/(m^2*K),
         ambient: {expression: "100 - 200*y"}}""",
}


@pytest.mark.parametrize(
    ("physics", "pointer"),
    [(BELOW_ZERO["temperature"], "0/value"), (BELOW_ZERO["ambient"], "1/ambient")],
    ids=["temperature", "ambient"],
)
def test_temperature_below_absolute_zero_is_reported(
    engine: str, physics: str, pointer: str, tmp_path: Path
) -> None:
    run = solve(case_from(square(physics)), tmp_path, engine)
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("units.below_absolute_zero", f"/physics/body/boundary_conditions/{pointer}")
    ]
    assert run.results is None


def test_iterative_solver(engine: str, tmp_path: Path) -> None:
    extra = "solver: {linear: {method: iterative, relative_tolerance: 1e-12}}"
    run = solve(case_from(square(CONVECTION, extra=extra)), tmp_path, engine)
    assert run.issues == []
    assert nodal_error(run, LINEAR) < 1e-6
    assert run.diagnostics is not None and run.diagnostics.convergence[0].iteration > 0


def test_solver_failure_is_reported(engine: str, tmp_path: Path) -> None:
    extra = (
        "solver: {linear: {method: iterative, preconditioner: none, max_iterations: 1, "
        "relative_tolerance: 1e-12}}"
    )
    run = solve(case_from(square(FLUX, extra=extra)), tmp_path, engine)
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("backend.solver_failed", "/solver/linear")
    ]
    assert run.results is None


def test_manufactured_solution_converges_at_second_order(engine: str, tmp_path: Path) -> None:
    text = (VALID / "manufactured_solution.yaml").read_text("utf-8")
    errors = []
    for size in ("0.0625", "0.03125"):
        case = case_from(text.replace("size: 0.0625", f"size: {size}"))
        run = solve(case, tmp_path / size, engine)
        assert run.issues == []
        errors.append(nodal_error(run, "1 + sin(pi*x)*cos(pi*y)"))
    assert errors[0] < 5e-3
    assert errors[0] / errors[1] > 3.0  # second order: 4 in the limit


def test_wall_time_stops_the_solver(engine: str, tmp_path: Path) -> None:
    case = case_from(square(FLUX))
    remote = backend(engine, tmp_path)
    native = remote.translate(case, mesh_of(case, tmp_path), tmp_path / "native")
    outcome = remote.run(native, Resources(wall_time=0.2))
    assert not outcome.succeeded
    assert (native.directory / "timed_out").is_file()
    diagnostics = remote.diagnostics(native, outcome)
    assert [i.code for i in diagnostics.issues] == ["backend.timed_out"]
    left = subprocess.run(
        ["pgrep", "-f", f"omsys.adapters.{engine}.solver {native.directory}"],
        capture_output=True,
        check=False,
    )
    assert left.stdout == b""


# --- linear elasticity ---------------------------------------------------------------------


def test_plane_stress_tension_is_exact(engine: str, tmp_path: Path) -> None:
    run = solve(case_from(elastic(PULL)), tmp_path, engine)
    assert run.issues == []
    assert run.results is not None
    assert [f.name for r in run.results.files for f in r.fields] == [
        "displacement",
        "stress",
        "von_mises_stress",
    ]
    # Exact for linear elements: u = (S x / E, -nu S y / E, 0).
    assert field_error(run, "displacement", uniaxial(S / E, -NU * S / E)) < EXACT
    stress = [S, 0, 0, 0, 0, 0, 0, 0, 0]
    assert field_error(run, "stress", lambda x, y, z: stress) < 1e-6 * S
    assert field_error(run, "von_mises_stress", lambda x, y, z: S) < 1e-6 * S


def test_plane_strain_tension_is_exact(engine: str, tmp_path: Path) -> None:
    run = solve(case_from(elastic(PULL, plane="plane: strain")), tmp_path, engine)
    assert run.issues == []
    # The plate cannot thin: eps_zz = 0 makes sigma_zz = nu S.
    strain_x, strain_y = S * (1 - NU**2) / E, -S * NU * (1 + NU) / E
    assert field_error(run, "displacement", uniaxial(strain_x, strain_y)) < EXACT
    stress = [S, 0, 0, 0, 0, 0, 0, 0, NU * S]
    assert field_error(run, "stress", lambda x, y, z: stress) < 1e-6 * S
    von_mises = VON_MISES_PLANE_STRAIN
    assert field_error(run, "von_mises_stress", lambda x, y, z: von_mises) < 1e-6 * S


def test_pressure_pushes_against_the_normal(engine: str, tmp_path: Path) -> None:
    # A pressure of -S pulls the edge outward as a traction of S along x does.
    conditions = ROLLERS + "\n      - {boundary: xmax, type: pressure, value: -50 MPa}"
    run = solve(case_from(elastic(conditions)), tmp_path, engine)
    assert run.issues == []
    assert field_error(run, "displacement", uniaxial(S / E, -NU * S / E)) < EXACT


def test_cube_tension_is_exact(engine: str, tmp_path: Path) -> None:
    conditions = PULL + "\n      - {boundary: zmin, type: displacement, z: 0 m}"
    text = elastic(conditions, plane="", shape="{shape: box, min: [0, 0, 0], max: [1, 1, 1]}")
    run = solve(case_from(text), tmp_path, engine)
    assert run.issues == []
    exact = uniaxial(S / E, -NU * S / E, -NU * S / E)
    assert field_error(run, "displacement", exact) < EXACT
    assert field_error(run, "von_mises_stress", lambda x, y, z: S) < 1e-6 * S


def test_hanging_plate_is_exact_on_second_order_elements(engine: str, tmp_path: Path) -> None:
    # Plane stress under its own weight w, free at the top y = 1: sigma_yy = w (y - 1),
    # all else 0. The displacement is quadratic, so exact for second-order elements:
    # u = (-nu w x (y - 1) / E, w (y^2 / 2 - y + nu x^2 / 2) / E). The bottom edge is
    # held at that displacement; the other edges are free.
    w = 1e6  # N/m^3
    a = w / E
    conditions = f"""      - {{boundary: ymin, type: displacement,
         x: {{expression: "{NU * a}*x", unit: m}},
         y: {{expression: "{NU * a / 2}*x^2", unit: m}}}}"""
    body_force = f"body_force: {{y: -{w} N/m^3}}"
    text = elastic(conditions, order=2, body_force=body_force)
    run = solve(case_from(text), tmp_path, engine)
    assert run.issues == []

    def exact(x: float, y: float, z: float) -> list[float]:
        return [-NU * a * x * (y - 1), a * (y**2 / 2 - y + NU * x**2 / 2), 0.0]

    assert field_error(run, "displacement", exact) < 1e-12 * a

    def stress(x: float, y: float, z: float) -> list[float]:
        return [0, 0, 0, 0, w * (y - 1), 0, 0, 0, 0]

    assert field_error(run, "stress", stress) < 1e-6 * w
    assert field_error(run, "von_mises_stress", lambda x, y, z: w * (1 - y)) < 1e-6 * w


def test_constant_expressions_hold_the_body(engine: str, tmp_path: Path) -> None:
    # Expressions that fold to constants (one through z, 0 on a 2D mesh) are constants.
    conditions = """      - {boundary: xmin, type: displacement, x: {expression: "2*0", unit: mm}}
      - {boundary: ymin, type: displacement, y: {expression: "z", unit: m}}
      - {boundary: xmax, type: traction, value: {x: 50 MPa}}"""
    run = solve(case_from(elastic(conditions)), tmp_path, engine)
    assert run.issues == []
    assert field_error(run, "displacement", uniaxial(S / E, -NU * S / E)) < EXACT


def test_displacements_alone_stretch_the_plate(engine: str, tmp_path: Path) -> None:
    # No load at all: the right-hand side is empty, and the edge is moved instead.
    conditions = ROLLERS + "\n      - {boundary: xmax, type: displacement, x: 0.25 mm}"
    run = solve(case_from(elastic(conditions)), tmp_path, engine)
    assert run.issues == []
    assert field_error(run, "displacement", uniaxial(2.5e-4, -NU * 2.5e-4)) < EXACT


def test_elastic_plate_without_support_is_refused(engine: str, tmp_path: Path) -> None:
    conditions = "      - {boundary: xmax, type: traction, value: {x: 50 MPa}}"
    run = solve(case_from(elastic(conditions)), tmp_path, engine)
    assert [(i.code, i.pointer, i.found) for i in run.issues] == [
        ("backend.not_well_posed", "/physics/body/boundary_conditions", "x, y")
    ]
    assert run.results is None


def test_cube_from_a_file_free_along_z_is_refused_once_meshed(engine: str, tmp_path: Path) -> None:
    text = elastic(PULL, plane="").replace(
        "geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}", "geometry: {file: cube.geo}"
    )
    run = solve(case_from(text, base=HERE), tmp_path, engine)
    assert [(i.code, i.pointer, i.found) for i in run.issues] == [
        ("backend.not_well_posed", "/physics/body/boundary_conditions", "z")
    ]
    assert run.results is None


# --- whole runs ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["elastic_plate.yaml", "elastic_cube.yaml"])
def test_elasticity_results_open_with_vtk(engine: str, name: str, tmp_path: Path) -> None:
    result = run_on(engine, tmp_path, (VALID / name).read_text("utf-8"))
    assert result.ok, result.issues
    record = result.record
    seen = {}
    for file in record["results"]:
        (field,) = file["fields"]
        (step,) = open_with_vtk(result.directory / file["file"])["steps"]
        assert step["arrays"] == [field["name"]]
        assert step["points"] == record["mesh"]["nodes"]
        seen[field["name"]] = (step["components"][0], field["unit"])
    # Vectors have three components and the stress nine, in 2D as in 3D (ADR 0066).
    assert seen == {"displacement": (3, "m"), "stress": (9, "Pa"), "von_mises_stress": (1, "Pa")}
    if engine == "mfem":
        settings = record["backend"]["settings"]["linear_solver"]
        assert settings["implementation"] == "SciPy's SuperLU on the matrix MFEM assembles"


def test_shipped_benchmark_passes_through_the_cli(
    engine: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from omsys.cli import main
    from omsys.cli.commands import output_schema

    require(engine, "gmsh")  # every engine passes the shipped benchmark (ADR 0010)

    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    output = str(tmp_path / "runs")
    code = main(["verify", str(SQUARE), "--backend", engine, "-o", output, "--json"])
    document = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    assert code == 0 and document["ok"] is True
    assert document["issues"] == []
    result = document["result"]
    assert result["status"] == "passed"
    assert [level["status"] for level in result["levels"]] == ["succeeded"] * 3
    cells = [level["cells"] for level in result["levels"]]
    assert cells == sorted(cells)
    (rule,) = result["rules"]
    assert rule["status"] == "passed"
    assert len(rule["rates"]) == 2
    assert all(abs(rate - 2) <= 0.1 for rate in rule["rates"]), rule
    errors = rule["errors"]
    for i, rate in enumerate(rule["rates"]):  # the reported rate follows from the errors
        h = math.log(cells[i + 1] / cells[i]) / 2
        assert rate == pytest.approx(math.log(errors[i] / errors[i + 1]) / h)
