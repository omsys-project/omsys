"""What only the FEniCSx backend does: MPI ranks, time stepping and GAMG (ADR 0057, ADR 0069).

The exact solutions every engine must reproduce are in ``tests/adapters/test_engines.py``.
Locally the tests are skipped when the ``gmsh`` or ``fenicsx`` environment is not
installed; in CI they must run.
"""

import json
import math
import tomllib
from pathlib import Path

import pytest
from engines import (
    FLUX,
    LINEAR,
    NU,
    PULL,
    ROOT,
    E,
    S,
    backend,
    case_from,
    elastic,
    field_error,
    nodal_error,
    read,
    solve,
    square,
    uniaxial,
)
from jsonschema import Draft202012Validator

from omsys.pipeline.interfaces import SICase, manifest_schema


def test_capabilities(tmp_path: Path) -> None:
    manifest = backend("fenicsx", tmp_path).capabilities()
    assert manifest.name == "fenicsx"
    assert manifest.engine.startswith("dolfinx 0.10.")
    assert manifest.physics["heat_transfer"].analyses == ["steady", "transient"]
    support = manifest.physics["linear_elasticity"]
    assert support.analyses == ["steady"]
    assert sorted(support.boundary_conditions) == ["displacement", "pressure", "traction"]
    # The published manifest schema accepts what the backend publishes (M2-2).
    Draft202012Validator(manifest_schema()).validate(json.loads(manifest.to_json()))
    # It runs where its pixi environment installs.
    pixi = tomllib.loads((ROOT / "pixi.toml").read_text("utf-8"))
    assert sorted(manifest.platforms) == sorted(pixi["workspace"]["platforms"])


def test_two_ranks_give_the_same_exact_solution(tmp_path: Path) -> None:
    run = solve(case_from(square(FLUX, extra="resources: {ranks: 2}")), tmp_path)
    assert run.issues == []
    assert nodal_error(run, LINEAR) < 1e-8
    assert run.diagnostics is not None
    assert "ran on 2 MPI ranks" in [m.text for m in run.diagnostics.messages]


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


# --- time stepping ---------------------------------------------------------------------------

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
