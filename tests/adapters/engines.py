"""Helpers for tests that mesh with Gmsh and solve with a real engine (ADR 0010).

Each engine runs in its own environment through the isolated runner. A test that
needs an environment which is not installed is skipped locally; in CI it fails, unless
the job names the environment in ``OMSYS_TESTS_WITHOUT`` as one its machine cannot have
(ADR 0086).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.adapters.fenicsx import (
    FENICSX_BACKEND,
    fenicsx_environment_python,
)
from omsys.adapters.gmsh import GMSH_MESHER, gmsh_environment_python
from omsys.adapters.mfem import MFEM_BACKEND, mfem_environment_python
from omsys.adapters.openfoam import OPENFOAM_BACKEND, openfoam_environment_python
from omsys.adapters.openfoam.container import unavailable
from omsys.model.case_text import parse_case_text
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
    "openfoam": (
        OPENFOAM_BACKEND,
        Environment("openfoam", python=tuple(openfoam_environment_python())),
    ),
}
"""Each engine's backend factory and environment."""
VTK = Environment("vtk", python=(str(ROOT / ".pixi" / "envs" / "vtk" / "bin" / "python"), "-I"))
"""VTK alone, to open result files with the reader ParaView uses (ADR 0058)."""
PRECICE = Environment("precice", python=ENGINES["fenicsx"][1].python)
"""preCICE, which `pixi run precice` builds into the FEniCSx environment (ADR 0090)."""
OPENFOAM = ENGINES["openfoam"][1]
MODULES = {
    "fenicsx": "dolfinx",
    "precice": "precice",
    "mfem": "mfem",
    "openfoam": "gmsh, h5py",
    "openfoam_precice": "omsys.adapters.openfoam.container as c; assert not c.precice_missing(''), "
    "'build it: pixi run openfoam-precice'",  # the libraries its container loads (ADR 0094)
    "gmsh": "gmsh",
    "vtk": "vtkmodules",
}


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
    without = set(os.environ.get("OMSYS_TESTS_WITHOUT", "").split())
    unknown = without - set(MODULES)
    if unknown:
        raise RuntimeError(f"OMSYS_TESTS_WITHOUT names no environment: {sorted(unknown)}")
    if without & set(names):
        pytest.skip(f"OMSYS_TESTS_WITHOUT: {', '.join(sorted(without & set(names)))}")
    for name in names:
        if name not in _CHECKED:
            others = {"gmsh": GMSH, "vtk": VTK, "precice": PRECICE, "openfoam_precice": OPENFOAM}
            environment = others.get(name) or ENGINES[name][1]
            _CHECKED[name] = _import_error(environment, MODULES[name])
            if name == "openfoam" and _CHECKED[name] is None:  # its engine is in an image
                missing_container = unavailable()
                if missing_container is not None:
                    _CHECKED[name] = f"{missing_container.message}; {missing_container.fix}"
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


def square(physics: str, *, extra: str = "", material: str = "") -> str:
    """Return a heat conduction case on the unit square, k = 45 W/(m K)."""
    return f"""
schema: omsys/v0.1
problem: {{kind: field}}
geometry: {{shape: rectangle, min: [0, 0], max: [1, 1]}}
mesh: {{generator: gmsh, size: 0.125}}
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
    size: str = "0.25",
    extra: str = "",
) -> str:
    """Return a linear elasticity case, steel with E = 200 GPa and nu = 0.25."""
    return f"""
schema: omsys/v0.1
problem: {{kind: field}}
geometry: {{shape: rectangle, min: [0, 0], max: [1, 1]}}
mesh: {{generator: gmsh, size: {size}}}
materials: {{steel: {{youngs_modulus: 200 GPa, poisson_ratio: 0.25}}}}
physics:
  body:
    type: linear_elasticity
    region: domain
    material: steel
    {plane}
    boundary_conditions:
{conditions}
{extra}
"""


ROLLERS = """      - {boundary: xmin, type: displacement, x: 0 m}
      - {boundary: ymin, type: displacement, y: 0 m}"""
PULL = ROLLERS + "\n      - {boundary: xmax, type: traction, value: {x: 50 MPa}}"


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
