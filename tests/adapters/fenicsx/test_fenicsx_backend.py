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


def case_from(text: str) -> SICase:
    path = VALID / text
    result = validate_case(
        parse_case_text(path.read_text("utf-8") if path.is_file() else text), directory=VALID
    )
    assert result.ok, result.issues
    return SICase.from_validation(result, source_directory=VALID)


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


def read(run: BackendRun) -> dict[str, Any]:
    assert run.results is not None, run.issues
    (result,) = run.results.files
    assert result.format == "vtkhdf"
    assert [f.name for f in result.fields] == ["temperature"]
    command = [*FENICSX.python, str(HERE / "read_vtkhdf.py"), str(result.path)]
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
