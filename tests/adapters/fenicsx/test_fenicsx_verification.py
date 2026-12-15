"""The verification harness on FEniCSx: the shipped benchmarks pass, wrong ones fail (ADR 0062).

Locally skipped when the ``gmsh`` or ``fenicsx`` environment is not installed; in CI
they must run. Every engine passing the shipped benchmark is tested in
``tests/adapters/test_engines.py``.
"""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from engines import ENGINES, GMSH, ROOT, require

from omsys.adapters.fenicsx import FENICSX_BACKEND
from omsys.adapters.gmsh import GMSH_MESHER
from omsys.pipeline.internal.run import Component
from omsys.pipeline.internal.verification import VerificationResult, verify_benchmark


@pytest.fixture(autouse=True)
def _environments() -> None:
    require("fenicsx", "gmsh")


SQUARE = ROOT / "benchmarks" / "heat_transfer" / "manufactured_square.yaml"


def verify(tmp_path: Path, **changes: Any) -> VerificationResult:
    """Run the square benchmark with top-level keys changed, its case beside it."""
    data = yaml.safe_load(SQUARE.read_text("utf-8"))
    data.update(changes)
    data["case"] = str(SQUARE.parent / data["case"])
    path = tmp_path / "benchmark.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return verify_benchmark(
        path,
        tmp_path / "runs",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(FENICSX_BACKEND, ENGINES["fenicsx"][1]),
    )


COARSE = {"pointer": "/mesh/size", "values": [0.125, 0.0625]}


def test_a_wrong_exact_solution_fails(tmp_path: Path) -> None:
    done = verify(tmp_path, refinement=COARSE, exact={"temperature": "1 + 1.1*sin(pi*x)*cos(pi*y)"})
    assert done.result is not None and done.result["status"] == "failed"
    (rule,) = done.result["rules"]
    assert rule["status"] == "failed"
    assert rule["rates"][0] < 1  # the error stays near the 10 % mismatch
    assert [i.code for i in done.issues] == ["verify.rule_failed"]


def test_a_wrong_expected_rate_fails(tmp_path: Path) -> None:
    data = yaml.safe_load(SQUARE.read_text("utf-8"))
    rules = [{**data["rules"][0], "expected": 3}]
    done = verify(tmp_path, refinement=COARSE, rules=rules)
    assert done.result is not None and done.result["status"] == "failed"
    (rule,) = done.result["rules"]
    assert rule["status"] == "failed" and len(rule["rates"]) == 1
    assert "must converge at rate 3 ± 0.1 with the mesh size; measured" in done.issues[-1].message


def test_identical_levels_do_not_refine(tmp_path: Path) -> None:
    done = verify(tmp_path, refinement={"pointer": "/mesh/size", "values": [0.125, 0.125]})
    assert done.result is not None and done.result["status"] == "failed"
    assert [i.code for i in done.issues] == ["verify.not_refined", "verify.rule_failed"]
    assert done.result["rules"][0]["rates"] == []


CUBE = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: box, min: [0, 0, 0], max: [1, 1, 1]}
mesh: {generator: gmsh, size: 0.25}
materials: {unit: {conductivity: 1}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: unit
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: xmax, type: temperature, value: 310 K}
"""
