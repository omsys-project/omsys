"""Verification of the FEniCSx backend, run in its own environment (ADR 0010, ADR 0057).

Every case is meshed by the Gmsh mesher and solved by the FEniCSx backend through
the isolated runner, then checked against the exact solution at the nodes of the
result file as read back from disk. Locally the tests are skipped when the ``gmsh``
or ``fenicsx`` environment is not installed; in CI they must run.
"""

import json
import math
import os
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.adapters.fenicsx import (
    FENICSX_BACKEND,
    fenicsx_environment_python,
    fenicsx_environment_variables,
)
from omsys.adapters.gmsh import GMSH_MESHER, gmsh_environment_python
from omsys.model.case_text import parse_case_text
from omsys.model.expressions import evaluate, parse_expression
from omsys.model.validation import validate_case
from omsys.pipeline.interfaces import Backend, Mesh, Resources, SICase, manifest_schema
from omsys.pipeline.internal.runner import (
    Environment,
    RemoteBackend,
    RemoteMesher,
    SubprocessRunner,
)
from omsys.pipeline.internal.steps import BackendRun, check_mesh, execute, preflight

# Every FEniCSx process these tests start, directly or through the runner, gets
# the environment's MPI settings (ADR 0057).
os.environ.update(fenicsx_environment_variables())

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
VALID = ROOT / "tests" / "model" / "cases" / "valid"
FENICSX = Environment("fenicsx", python=tuple(fenicsx_environment_python()))
GMSH = Environment("gmsh", python=tuple(gmsh_environment_python()))


def _import_error(environment: Environment, module: str) -> str | None:
    """Return why ``module`` cannot be imported in ``environment``, or None when it can."""
    command = [*environment.python, "-c", f"import {module}"]
    try:
        completed = subprocess.run(command, capture_output=True, check=False, text=True)
    except OSError as err:
        return f"{command[0]}: {err}"
    if completed.returncode == 0:
        return None
    return f"import {module} with {command[0]} exited {completed.returncode}: {completed.stderr}"


_MISSING = [
    error
    for error in (_import_error(FENICSX, "dolfinx"), _import_error(GMSH, "gmsh"))
    if error is not None
]
if _MISSING:
    if os.environ.get("CI"):
        raise RuntimeError(
            "the fenicsx and gmsh environments are required in CI:\n" + "\n".join(_MISSING)
        )
    pytest.skip("the fenicsx or gmsh environment is not installed", allow_module_level=True)


def case_from(text: str, base: Path = VALID) -> SICase:
    path = VALID / text
    result = validate_case(
        parse_case_text(path.read_text("utf-8") if path.is_file() else text), directory=base
    )
    assert result.ok, result.issues
    return SICase.from_validation(result, source_directory=base)


def backend(tmp_path: Path) -> RemoteBackend:
    return RemoteBackend(FENICSX_BACKEND, SubprocessRunner(FENICSX, tmp_path / "steps"))


def mesh_of(case: SICase, tmp_path: Path) -> Mesh:
    mesher = RemoteMesher(GMSH_MESHER, SubprocessRunner(GMSH, tmp_path / "mesh-steps"))
    outcome = mesher.mesh(case, tmp_path / "mesh")
    assert outcome.mesh is not None, outcome.issues
    return outcome.mesh


def solve(case: SICase, tmp_path: Path) -> BackendRun:
    remote = backend(tmp_path)
    assert isinstance(remote, Backend)
    mesh = mesh_of(case, tmp_path)
    checked = preflight(remote, case)
    run = BackendRun(issues=list(checked.issues))
    if checked.ok:
        run.issues += check_mesh(checked.manifest, case, mesh)
    if run.ok_so_far:
        execute(remote, checked, case, mesh, tmp_path / "native", None, run)
    return run


def read(run: BackendRun, field: str = "temperature") -> dict[str, Any]:
    """Return a field's nodes and values, read back from its result file."""
    assert run.results is not None, run.issues
    (result,) = [r for r in run.results.files if [f.name for f in r.fields] == [field]]
    assert result.format == "vtkhdf"
    command = [*FENICSX.python, str(HERE / "read_vtkhdf.py"), str(result.path), field]
    out = subprocess.run(command, capture_output=True, check=True, text=True).stdout
    data: dict[str, Any] = json.loads(out)
    return data


def nodal_error(run: BackendRun, exact: str, *, t: float = 0.0) -> float:
    data = read(run)
    tree = parse_expression(exact)
    last = data["steps"][-1]
    return max(
        abs(value - evaluate(tree, x=p[0], y=p[1], z=p[2], t=t))
        for p, value in zip(data["points"], last, strict=True)
    )


def square(physics: str, *, size: str = "0.125", extra: str = "", material: str = "") -> str:
    return f"""
schema: omsys/v0.1
problem: {{kind: field}}
geometry: {{shape: rectangle, min: [0, 0], max: [1, 1]}}
mesh: {{generator: gmsh, size: {size}}}
materials:
  steel:
    conductivity: 45
    {material}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
{physics}
{extra}
"""


def test_capabilities(tmp_path: Path) -> None:
    manifest = backend(tmp_path).capabilities()
    assert manifest.name == "fenicsx"
    assert manifest.engine.startswith("dolfinx 0.10.")
    assert manifest.physics["heat_transfer"].analyses == ["steady", "transient"]
    # The published manifest schema accepts what the backend publishes (M2-2).
    Draft202012Validator(manifest_schema()).validate(json.loads(manifest.to_json()))
    # It runs where its pixi environment installs.
    pixi = tomllib.loads((Path(__file__).parents[3] / "pixi.toml").read_text("utf-8"))
    assert sorted(manifest.platforms) == sorted(pixi["workspace"]["platforms"])


# Exact for linear elements: T = 300 + 100 x, with k = 45 W/(m K).
LINEAR = "300 + 100*x"
FLUX = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: xmax, type: heat_flux, value: 4500 W/m^2}"""
# k dT/dx = h (T_inf - T(1)): 4500 = 10 (T_inf - 400), so T_inf = 850 K.
CONVECTION = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: xmax, type: convection, coefficient: 10 W/(m^2*K), ambient: 850 K}"""


@pytest.mark.parametrize(("physics", "name"), [(FLUX, "heat_flux"), (CONVECTION, "convection")])
def test_linear_solution_is_exact(physics: str, name: str, tmp_path: Path) -> None:
    run = solve(case_from(square(physics)), tmp_path)
    assert run.issues == []
    assert nodal_error(run, LINEAR) < 1e-8, name
    assert run.diagnostics is not None and run.diagnostics.converged


def test_two_ranks_give_the_same_exact_solution(tmp_path: Path) -> None:
    run = solve(case_from(square(FLUX, extra="resources: {ranks: 2}")), tmp_path)
    assert run.issues == []
    assert nodal_error(run, LINEAR) < 1e-8
    assert run.diagnostics is not None
    assert "ran on 2 MPI ranks" in [m.text for m in run.diagnostics.messages]


def test_cube_linear_solution_is_exact(tmp_path: Path) -> None:
    text = square(CONVECTION, size="0.5").replace(
        "{shape: rectangle, min: [0, 0], max: [1, 1]}",
        "{shape: box, min: [0, 0, 0], max: [1, 1, 1]}",
    )
    run = solve(case_from(text), tmp_path)
    assert run.issues == []
    assert nodal_error(run, LINEAR) < 1e-8


def test_boundary_value_is_checked_only_on_its_boundary(tmp_path: Path) -> None:
    # 400 - 500 x is 400 K on xmin and negative across most of the square.
    physics = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: {expression: "400 - 500*x"}}
      - {boundary: xmax, type: convection, coefficient: 10 W/(m^2*K),
         ambient: {expression: "300 - 400*(1 - x)"}}"""
    run = solve(case_from(square(physics)), tmp_path)
    assert run.issues == []


def test_ambient_below_absolute_zero_is_reported(tmp_path: Path) -> None:
    physics = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: xmax, type: convection, coefficient: 10 W/(m^2*K),
         ambient: {expression: "100 - 200*y"}}"""
    run = solve(case_from(square(physics)), tmp_path)
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("units.below_absolute_zero", "/physics/body/boundary_conditions/1/ambient")
    ]


def test_solver_failure_is_reported(tmp_path: Path) -> None:
    extra = (
        "solver: {linear: {method: iterative, preconditioner: none, max_iterations: 1, "
        "relative_tolerance: 1e-12}}"
    )
    run = solve(case_from(square(FLUX, extra=extra)), tmp_path)
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("backend.solver_failed", "/solver/linear")
    ]
    assert run.results is None


def test_iterative_solver(tmp_path: Path) -> None:
    extra = "solver: {linear: {method: iterative, relative_tolerance: 1e-12}}"
    run = solve(case_from(square(CONVECTION, extra=extra)), tmp_path)
    assert run.issues == []
    assert nodal_error(run, LINEAR) < 1e-6
    assert run.diagnostics is not None and run.diagnostics.convergence[0].iteration > 0


def test_manufactured_solution_converges_at_second_order(tmp_path: Path) -> None:
    text = (VALID / "manufactured_solution.yaml").read_text("utf-8")
    errors = []
    for size in ("0.0625", "0.03125"):
        case = case_from(text.replace("size: 0.0625", f"size: {size}"))
        run = solve(case, tmp_path / size)
        assert run.issues == []
        errors.append(nodal_error(run, "1 + sin(pi*x)*cos(pi*y)"))
    assert errors[0] < 5e-3
    assert errors[0] / errors[1] > 3.0  # second order: 4 in the limit


# Uniform in space, so only the time integration contributes error:
# rho c dT/dt = Q = 6 cos(t) with rho c = 2 * 3 gives T = 300 + sin(t).
MATERIAL = "density: 2\n    specific_heat: 3"


def transient(scheme: str, step: str, physics: str | None = None) -> SICase:
    physics = (
        physics
        or """    source: {expression: "6*cos(t)", unit: W/m^3}
    initial_temperature: {expression: "26.85 + 0*x", unit: degC}"""
    )
    extra = f"solver: {{time: {{end: 1 s, step: {step}, scheme: {scheme}}}}}"
    return case_from(square(physics, size="0.5", extra=extra, material=MATERIAL))


# T = 300 + t solves rho c dT/dt = Q = 6 with T = 300 + t on xmin, exactly for every scheme.
MOVING_BOUNDARY = """    source: 6 W/m^3
    initial_temperature: 300 K
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: {expression: "300 + t"}}"""


@pytest.mark.parametrize("scheme", ["implicit_euler", "bdf2", "crank_nicolson"])
def test_time_dependent_boundary_value_is_exact(scheme: str, tmp_path: Path) -> None:
    run = solve(transient(scheme, "0.25 s", MOVING_BOUNDARY), tmp_path)
    assert run.issues == []
    assert nodal_error(run, "300 + t", t=1.0) < 1e-8
    assert len(read(run)["steps"]) == 5


@pytest.mark.parametrize(
    ("scheme", "order"), [("implicit_euler", 1), ("bdf2", 2), ("crank_nicolson", 2)]
)
def test_time_schemes_converge_at_their_order(scheme: str, order: int, tmp_path: Path) -> None:
    errors = []
    for step in ("0.1 s", "0.05 s"):
        run = solve(transient(scheme, step), tmp_path / step.split()[0])
        assert run.issues == []
        data = read(run)
        assert data["times"][0] == 0.0
        assert data["times"][-1] == pytest.approx(1.0)
        errors.append(nodal_error(run, "300 + sin(t)", t=1.0))
    rate = math.log2(errors[0] / errors[1])
    assert rate == pytest.approx(order, abs=0.1), errors  # ADR 0032


def test_temperature_below_absolute_zero_is_reported(tmp_path: Path) -> None:
    physics = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: {expression: "100 - 200*y"}}"""
    run = solve(case_from(square(physics)), tmp_path)
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("units.below_absolute_zero", "/physics/body/boundary_conditions/0/value")
    ]
    assert run.results is None


def test_wall_time_stops_the_solver(tmp_path: Path) -> None:
    case = case_from(square(FLUX))
    remote = backend(tmp_path)
    native = remote.translate(case, mesh_of(case, tmp_path), tmp_path / "native")
    outcome = remote.run(native, Resources(wall_time=0.2))
    assert not outcome.succeeded
    assert (native.directory / "timed_out").is_file()
    diagnostics = remote.diagnostics(native, outcome)
    assert [i.code for i in diagnostics.issues] == ["backend.timed_out"]
    left = subprocess.run(
        ["pgrep", "-f", f"omsys.adapters.fenicsx.solver {native.directory}"],
        capture_output=True,
        check=False,
    )
    assert left.stdout == b""


# --- linear elasticity (ADR 0066) ----------------------------------------------------------


def elastic(
    conditions: str,
    *,
    plane: str = "plane: stress",
    shape: str = "{shape: rectangle, min: [0, 0], max: [1, 1]}",
    size: str = "0.25",
    order: int = 1,
    extra: str = "",
    body_force: str = "",
) -> str:
    return f"""
schema: omsys/v0.1
problem: {{kind: field}}
geometry: {shape}
mesh: {{generator: gmsh, size: {size}, order: {order}}}
materials: {{steel: {{youngs_modulus: 200 GPa, poisson_ratio: 0.25}}}}
physics:
  body:
    type: linear_elasticity
    region: domain
    material: steel
    {plane}
    {body_force}
    boundary_conditions:
{conditions}
{extra}
"""


E, NU, S = 200e9, 0.25, 50e6  # Young's modulus, Poisson's ratio and the applied stress
EXACT = 1e-10 * S / E  # a displacement error within rounding: the strain is S / E
ROLLERS = """      - {boundary: xmin, type: displacement, x: 0 m}
      - {boundary: ymin, type: displacement, y: 0 m}"""
PULL = ROLLERS + "\n      - {boundary: xmax, type: traction, value: {x: 50 MPa}}"


def field_error(run: BackendRun, field: str, exact: Any) -> float:
    """Return the largest nodal difference from ``exact(x, y, z)``, a value or a list."""
    data = read(run, field)
    (values,) = data["steps"]
    worst = 0.0
    for point, value in zip(data["points"], values, strict=True):
        expected = exact(*point)
        given = value if isinstance(value, list) else [value]
        wanted = expected if isinstance(expected, list) else [expected]
        worst = max(worst, *(abs(a - b) for a, b in zip(given, wanted, strict=True)))
    return worst


def uniaxial(strain_x: float, strain_y: float, strain_z: float = 0.0) -> Any:
    return lambda x, y, z: [strain_x * x, strain_y * y, strain_z * z]


def test_capabilities_include_linear_elasticity(tmp_path: Path) -> None:
    support = backend(tmp_path).capabilities().physics["linear_elasticity"]
    assert support.analyses == ["steady"]
    assert sorted(support.boundary_conditions) == ["displacement", "pressure", "traction"]


def test_plane_stress_tension_is_exact(tmp_path: Path) -> None:
    run = solve(case_from(elastic(PULL)), tmp_path)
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


def test_plane_strain_tension_is_exact(tmp_path: Path) -> None:
    run = solve(case_from(elastic(PULL, plane="plane: strain")), tmp_path)
    assert run.issues == []
    # The plate cannot thin: eps_zz = 0 makes sigma_zz = nu S.
    strain_x, strain_y = S * (1 - NU**2) / E, -S * NU * (1 + NU) / E
    assert field_error(run, "displacement", uniaxial(strain_x, strain_y)) < EXACT
    stress = [S, 0, 0, 0, 0, 0, 0, 0, NU * S]
    assert field_error(run, "stress", lambda x, y, z: stress) < 1e-6 * S
    von_mises = S * math.sqrt(1 - NU + NU**2)
    assert field_error(run, "von_mises_stress", lambda x, y, z: von_mises) < 1e-6 * S


def test_pressure_pushes_against_the_normal(tmp_path: Path) -> None:
    # A pressure of -S pulls the edge outward as a traction of S along x does.
    conditions = ROLLERS + "\n      - {boundary: xmax, type: pressure, value: -50 MPa}"
    run = solve(case_from(elastic(conditions)), tmp_path)
    assert run.issues == []
    assert field_error(run, "displacement", uniaxial(S / E, -NU * S / E)) < EXACT


def test_cube_tension_is_exact(tmp_path: Path) -> None:
    conditions = PULL + "\n      - {boundary: zmin, type: displacement, z: 0 m}"
    text = elastic(conditions, plane="", shape="{shape: box, min: [0, 0, 0], max: [1, 1, 1]}")
    run = solve(case_from(text), tmp_path)
    assert run.issues == []
    exact = uniaxial(S / E, -NU * S / E, -NU * S / E)
    assert field_error(run, "displacement", exact) < EXACT
    assert field_error(run, "von_mises_stress", lambda x, y, z: S) < 1e-6 * S


def test_two_ranks_with_multigrid_give_the_exact_solution(tmp_path: Path) -> None:
    extra = (
        "resources: {ranks: 2}\nsolver: {linear: {method: iterative, relative_tolerance: 1e-12}}"
    )
    run = solve(case_from(elastic(PULL, size="0.1", extra=extra)), tmp_path)
    assert run.issues == []
    assert run.diagnostics is not None and run.diagnostics.converged
    iterations = run.diagnostics.convergence[-1].iteration
    assert 0 < iterations <= 15  # GAMG with the rigid-body modes takes 12
    assert field_error(run, "displacement", uniaxial(S / E, -NU * S / E)) < 1e-10


def test_hanging_plate_is_exact_on_second_order_elements(tmp_path: Path) -> None:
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
    run = solve(case_from(elastic(conditions, order=2, body_force=body_force)), tmp_path)
    assert run.issues == []

    def exact(x: float, y: float, z: float) -> list[float]:
        return [-NU * a * x * (y - 1), a * (y**2 / 2 - y + NU * x**2 / 2), 0.0]

    assert field_error(run, "displacement", exact) < 1e-12 * a
    stress = lambda x, y, z: [0, 0, 0, 0, w * (y - 1), 0, 0, 0, 0]  # noqa: E731
    assert field_error(run, "stress", stress) < 1e-6 * w
    assert field_error(run, "von_mises_stress", lambda x, y, z: w * (1 - y)) < 1e-6 * w


def test_constant_expressions_hold_the_body(tmp_path: Path) -> None:
    # Expressions that fold to constants (one through z, 0 on a 2D mesh) are constants.
    conditions = """      - {boundary: xmin, type: displacement, x: {expression: "2*0", unit: mm}}
      - {boundary: ymin, type: displacement, y: {expression: "z", unit: m}}
      - {boundary: xmax, type: traction, value: {x: 50 MPa}}"""
    run = solve(case_from(elastic(conditions)), tmp_path)
    assert run.issues == []
    assert field_error(run, "displacement", uniaxial(S / E, -NU * S / E)) < EXACT


def test_displacements_alone_stretch_the_plate(tmp_path: Path) -> None:
    # No load at all: the right-hand side is empty, and the edge is moved instead.
    conditions = ROLLERS + "\n      - {boundary: xmax, type: displacement, x: 0.25 mm}"
    run = solve(case_from(elastic(conditions)), tmp_path)
    assert run.issues == []
    assert field_error(run, "displacement", uniaxial(2.5e-4, -NU * 2.5e-4)) < EXACT


def test_cube_from_a_file_free_along_z_is_refused_once_meshed(tmp_path: Path) -> None:
    text = elastic(PULL, plane="").replace(
        "geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}", "geometry: {file: cube.geo}"
    )
    run = solve(case_from(text, base=HERE), tmp_path)
    assert [(i.code, i.pointer, i.found) for i in run.issues] == [
        ("backend.not_well_posed", "/physics/body/boundary_conditions", "z")
    ]
    assert run.results is None


def test_elastic_plate_without_support_is_refused(tmp_path: Path) -> None:
    conditions = "      - {boundary: xmax, type: traction, value: {x: 50 MPa}}"
    run = solve(case_from(elastic(conditions)), tmp_path)
    assert [(i.code, i.pointer, i.found) for i in run.issues] == [
        ("backend.not_well_posed", "/physics/body/boundary_conditions", "x, y")
    ]
    assert run.results is None
