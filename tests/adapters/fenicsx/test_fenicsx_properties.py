"""What FEniCSx refuses of material properties that vary (ADR 0110)."""

from pathlib import Path

import pytest
from engines import run_on

CASE = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 0.25]}
mesh: {generator: gmsh, size: 0.25}
materials: {m: {conductivity: CONDUCTIVITY}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: m
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 100 degC}
      - {boundary: xmax, type: convection, coefficient: 50 W/(m^2*K), ambient: 0 degC}
"""
GROWS = '{expression: "10 + 0.1*T", temperature_unit: degC}'


@pytest.mark.parametrize(
    ("conductivity", "solver", "code", "pointer"),
    [
        ('{expression: "x - 0.5"}', "", "material.out_of_range", "/materials/m/conductivity"),
        (
            '{expression: "1/(x - x)"}',
            "",
            "backend.non_finite_value",
            "/materials/m/conductivity",
        ),
        (
            "{table: [[0 degC, 10], [50 degC, 20]]}",
            "",
            "backend.outside_table",
            "/materials/m/conductivity/table",
        ),
        (
            GROWS,
            "solver: {nonlinear: {max_iterations: 1}}\n",
            "backend.solver_failed",
            "/solver/nonlinear",
        ),
    ],
)
def test_a_property_the_solve_cannot_use_stops_the_run(
    conductivity: str, solver: str, code: str, pointer: str, tmp_path: Path
) -> None:
    result = run_on("fenicsx", tmp_path, CASE.replace("CONDUCTIVITY", conductivity) + solver)
    assert not result.ok
    assert (code, pointer) in [(i.code, i.pointer) for i in result.issues]


def test_the_record_tells_of_the_iteration(tmp_path: Path) -> None:
    text = CASE.replace("CONDUCTIVITY", GROWS) + "solver: {linear: {method: iterative}}\n"
    result = run_on("fenicsx", tmp_path, text)
    assert result.ok, result.issues
    settings = result.record["backend"]["settings"]
    assert settings["nonlinear_solver"]["method"] == "newton"
    assert settings["petsc_options"]["ksp_type"] == "gmres"
    (solve,) = result.record["diagnostics"]["convergence"]
    assert solve["measure"] == "nonlinear"
    assert solve["iteration"] > 1
