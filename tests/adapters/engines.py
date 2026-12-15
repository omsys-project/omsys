"""Helpers for tests that mesh with Gmsh and solve with a real engine (ADR 0010).

Each engine runs in its own environment through the isolated runner. A test that
needs an environment which is not installed is skipped locally; in CI it fails.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
from pathlib import Path
from typing import Any

import h5py
import pytest
from jsonschema import Draft202012Validator

from omsys.adapters.fenicsx import (
    FENICSX_BACKEND,
    fenicsx_environment_python,
    fenicsx_environment_variables,
)
from omsys.adapters.gmsh import GMSH_MESHER, gmsh_environment_python
from omsys.adapters.mfem import MFEM_BACKEND, mfem_environment_python
from omsys.model.case_text import parse_case_text
from omsys.model.expressions import evaluate, parse_expression
from omsys.model.validation import validate_case
from omsys.pipeline.interfaces import Backend, Mesh, SICase
from omsys.pipeline.internal.run import Component, RunResult, run_case, run_record_schema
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
ROOT = HERE.parents[1]
VALID = ROOT / "tests" / "model" / "cases" / "valid"
GMSH = Environment("gmsh", python=tuple(gmsh_environment_python()))
ENGINES = {
    "fenicsx": (
        FENICSX_BACKEND,
        Environment("fenicsx", python=tuple(fenicsx_environment_python())),
    ),
    "mfem": (MFEM_BACKEND, Environment("mfem", python=tuple(mfem_environment_python()))),
}
"""Each engine's backend factory and environment."""
VTK = Environment("vtk", python=(str(ROOT / ".pixi" / "envs" / "vtk" / "bin" / "python"), "-I"))
"""VTK alone, to open result files with the reader ParaView uses (ADR 0058)."""
MODULES = {"fenicsx": "dolfinx", "mfem": "mfem", "gmsh": "gmsh", "vtk": "vtkmodules"}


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


_CHECKED: dict[str, str | None] = {}


def require(*names: str) -> None:
    """Skip the test unless the named environments are installed; in CI, fail instead."""
    for name in names:
        if name not in _CHECKED:
            environment = {"gmsh": GMSH, "vtk": VTK}.get(name) or ENGINES[name][1]
            _CHECKED[name] = _import_error(environment, MODULES[name])
    missing = [error for name in names if (error := _CHECKED[name]) is not None]
    if not missing:
        return
    if os.environ.get("CI"):
        raise RuntimeError("environments required in CI:\n" + "\n".join(missing))
    pytest.skip("not installed: " + ", ".join(names))


def case_from(text: str, base: Path = VALID) -> SICase:
    """Return the SI case of a file in ``VALID`` or of case text, read relative to ``base``."""
    path = VALID / text
    result = validate_case(
        parse_case_text(path.read_text("utf-8") if path.is_file() else text), directory=base
    )
    assert result.ok, result.issues
    return SICase.from_validation(result, source_directory=base)


def backend(engine: str, tmp_path: Path) -> RemoteBackend:
    """Return the engine's backend, run through the isolated runner."""
    require(engine)
    factory, environment = ENGINES[engine]
    return RemoteBackend(factory, SubprocessRunner(environment, tmp_path / "steps"))


def mesh_of(case: SICase, tmp_path: Path) -> Mesh:
    """Mesh the case with Gmsh."""
    require("gmsh")
    mesher = RemoteMesher(GMSH_MESHER, SubprocessRunner(GMSH, tmp_path / "mesh-steps"))
    outcome = mesher.mesh(case, tmp_path / "mesh")
    assert outcome.mesh is not None, outcome.issues
    return outcome.mesh


def solve(case: SICase, tmp_path: Path, engine: str = "fenicsx") -> BackendRun:
    """Check, mesh and solve the case on the engine, as a run does."""
    remote = backend(engine, tmp_path)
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
    """Return a field's nodes, output times and values per step, read back from its file.

    Each step holds one value per node for a scalar, and a list of components for any
    other field.
    """
    assert run.results is not None, run.issues
    (result,) = [r for r in run.results.files if [f.name for f in r.fields] == [field]]
    assert result.format == "vtkhdf"
    with h5py.File(result.path) as file:
        root = file["VTKHDF"]
        points = root["Points"][:]
        offsets = root["Steps"]["PointDataOffsets"][field][:]
        data = root["PointData"][field][:]
        times = root["Steps"]["Values"][:].tolist()
    if data.shape[1] == 1:
        data = data[:, 0]
    count = points.shape[0]
    steps = [data[int(o) : int(o) + count].tolist() for o in offsets]
    return {"points": points.tolist(), "times": times, "steps": steps}


def nodal_error(run: BackendRun, exact: str, *, t: float = 0.0) -> float:
    """Return the largest difference of the temperature at the last step from ``exact``."""
    data = read(run)
    tree = parse_expression(exact)
    last = data["steps"][-1]
    return max(
        abs(value - evaluate(tree, x=p[0], y=p[1], z=p[2], t=t))
        for p, value in zip(data["points"], last, strict=True)
    )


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


def square(physics: str, *, size: str = "0.125", extra: str = "", material: str = "") -> str:
    """Return a heat conduction case on the unit square, k = 45 W/(m K)."""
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


# Exact for linear elements: T = 300 + 100 x, with k = 45 W/(m K).
LINEAR = "300 + 100*x"
FLUX = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: xmax, type: heat_flux, value: 4500 W/m^2}"""
# k dT/dx = h (T_inf - T(1)): 4500 = 10 (T_inf - 400), so T_inf = 850 K.
CONVECTION = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: xmax, type: convection, coefficient: 10 W/(m^2*K), ambient: 850 K}"""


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
    """Return a linear elasticity case, steel with E = 200 GPa and nu = 0.25."""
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


def uniaxial(strain_x: float, strain_y: float, strain_z: float = 0.0) -> Any:
    """Return the displacement of a uniform strain, as a function of a point."""
    return lambda x, y, z: [strain_x * x, strain_y * y, strain_z * z]


VON_MISES_PLANE_STRAIN = S * math.sqrt(1 - NU + NU**2)
"""The von Mises stress of uniaxial tension S in plane strain, where sigma_zz = nu S."""


def run_on(engine: str, tmp_path: Path, text: str, name: str = "run") -> RunResult:
    """Run case text as ``omsys run`` does, on the engine; check its record and report."""
    require(engine, "gmsh")
    case = tmp_path / "case.yaml"
    case.write_text(text, encoding="utf-8")
    factory, environment = ENGINES[engine]
    result = run_case(
        case,
        tmp_path / name,
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(factory, environment),
    )
    record = json.loads((result.directory / "run.json").read_text("utf-8"))
    Draft202012Validator(run_record_schema()).validate(record)
    assert (result.directory / "report.md").is_file()
    assert (result.directory / "report.html").is_file()
    return result


def open_with_vtk(path: Path) -> dict[str, Any]:
    """Return what VTK's VTKHDF reader sees in a result file (``read_with_vtk.py``)."""
    require("vtk")
    command = [*VTK.python, str(HERE / "read_with_vtk.py"), str(path)]
    out = subprocess.run(command, capture_output=True, check=True, text=True).stdout
    data: dict[str, Any] = json.loads(out)
    return data
