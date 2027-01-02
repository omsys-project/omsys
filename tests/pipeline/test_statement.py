"""Tests for the problem in words (ADR 0104): which loads it lists, and what it says.

The mesh is the fixture's unit square of two triangles, written by hand: the totals
checked here are of loads on a square of side 1, and no engine computes anything.
"""

from pathlib import Path
from typing import Any

import pytest
from test_dry_run import dry_run

from omsys.pipeline.internal.elements import BY_GMSH
from omsys.pipeline.internal.statement import GMSH_MIDDLES, _vtk_order, together

CASE = """\
schema: omsys/v0.1
problem: {{kind: field}}
geometry: {{shape: rectangle, min: [0, 0], max: [1, 1]}}
mesh: {{generator: gmsh, size: 1}}
materials: {{steel: {{conductivity: 1 W/(m*K), density: 1 kg/m^3, specific_heat: 1 J/(kg*K)}}}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
    {block}
{solver}
"""


def problem(tmp_path: Path, block: str, solver: str = "") -> dict[str, Any]:
    result = dry_run(tmp_path, "AcceptingBackend", CASE.format(block=block, solver=solver))
    assert result.problem is not None, result.issues
    return result.problem


def test_each_condition_is_said_and_the_rest_of_the_boundary_too(tmp_path: Path) -> None:
    found = problem(
        tmp_path,
        """boundary_conditions:
      - {boundary: xmin, type: temperature, value: 20 degC}
      - {boundary: xmax, type: heat_flux, value: 3 W/m^2}
      - {boundary: ymin, type: convection, coefficient: 5 W/(m^2*K), ambient: 300 K}""",
    )
    text = "\n".join(found["statement"])
    assert "On `xmin`: temperature held at 20 degC." in text
    assert "On `xmax`: heat flux of 3 W/m^2 into the body. In total a heat flow of 3 W" in text
    assert "surroundings at 300 K, with a coefficient of 5 W/(m^2*K)." in text
    assert "Any other part of the boundary, such as `ymax`, is insulated." in text
    (load,) = found["loads"]
    assert (load["load"], load["region"], load["unit"]) == ("heat_flux", "xmax", "W/m")
    assert load["condition"] == "/physics/body/boundary_conditions/1"
    assert load["time"] is None and load["reason"] is None


def test_a_load_that_changes_in_time_is_taken_at_the_start(tmp_path: Path) -> None:
    found = problem(
        tmp_path,
        """source: {expression: "2 + t", unit: W/m^3}
    initial_temperature: 0 K
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 1 K}""",
        "solver: {time: {end: 2 s, step: 1 s, scheme: implicit_euler}}",
    )
    (load,) = found["loads"]
    assert load["time"] == 0.0
    assert load["resultant"] == pytest.approx([2.0])
    (said,) = (s for s in found["statement"] if "heat source of `2 + t` W/m^3" in s)
    assert "at t = 0 s" in said


def test_a_load_without_a_total_says_why(tmp_path: Path) -> None:
    found = problem(
        tmp_path,
        """source: {expression: "1/(x - x)", unit: W/m^3}
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 1 K}""",
    )
    (load,) = found["loads"]
    assert load["resultant"] is None
    assert "not a finite number" in load["reason"]
    assert any("Its total is not known" in s for s in found["statement"])


def test_a_coupled_run_has_one_statement_once_every_block_has() -> None:
    one = {"statement": ["a"], "loads": []}
    two = {"statement": ["b"], "loads": []}
    assert together([one, two]) == {"statement": ["a", "b"], "loads": []}
    assert together([one, None]) is None


@pytest.mark.parametrize("kind", sorted(GMSH_MIDDLES))
def test_nodes_of_order_two_are_put_in_vtks_order(kind: int) -> None:
    found = BY_GMSH[kind]
    order = _vtk_order(kind)
    assert sorted(order) == list(range(found.nodes))
    for middle, place in zip(found.middles, order[found.corners :], strict=True):
        assert set(GMSH_MIDDLES[kind][place - found.corners]) == set(middle)
