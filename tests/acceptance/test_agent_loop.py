"""Acceptance case of milestone M3, Agent loop (docs/planning/milestones.md).

A scripted MCP session with ``omsys mcp`` over stdio writes an LE1 case, checks it,
dry-runs it, runs it with ``--backend auto``, queries the largest stress and gets a
passing balance check; the same loop runs through the ``omsys`` command line. No value
is asserted: LE1's numbers are judged by its benchmark (ADR 0071). The test checks
that every step answered, what was chosen and why, that the dry run counted what the
run solved, and the checks' verdicts.

Locally skipped when the ``gmsh``, ``fenicsx`` or ``mfem`` environment is not
installed; in CI they must run.
"""

import json
import math
import shutil
from pathlib import Path
from typing import Any

import pytest
from engines import ROOT, require
from sessions import Call, command_line, mcp_session

GEOMETRY = ROOT / "benchmarks" / "linear_elasticity" / "nafems_le1.geo"
CASE = """\
# NAFEMS LE1 as an agent writes it: the quarter of the elliptic membrane the symmetry
# allows, under an outward pressure of 10 MPa on its outer edge.
schema: omsys/v0.1
problem: {kind: field}
geometry: {file: nafems_le1.geo}
mesh: {generator: gmsh, size: 5 cm, order: 2}
materials:
  steel: {youngs_modulus: 210 GPa, poisson_ratio: 0.3}
physics:
  membrane:
    type: linear_elasticity
    region: membrane
    material: steel
    plane: stress
    boundary_conditions:
      - {boundary: x_symmetry, type: displacement, x: 0 m}
      - {boundary: y_symmetry, type: displacement, y: 0 m}
      - {boundary: outer, type: pressure, value: -10 MPa}
"""


@pytest.fixture(autouse=True)
def installed() -> None:
    require("gmsh", "fenicsx", "mfem")


@pytest.fixture
def case(tmp_path: Path) -> Path:
    """The agent's case file, beside the geometry it names."""
    shutil.copy(GEOMETRY, tmp_path)
    path = tmp_path / "le1.yaml"
    path.write_text(CASE, encoding="utf-8")
    return path


def assert_ok(document: dict[str, Any], command: str) -> dict[str, Any]:
    assert document["command"] == command
    assert document["ok"] is True, document["issues"]
    assert not [i for i in document["issues"] if i["severity"] == "error"]
    result: dict[str, Any] = document["result"]
    return result


def assert_chosen(selection: dict[str, Any] | None) -> str:
    """`auto` chose a backend that accepted the case, and said why."""
    assert selection is not None
    chosen = selection["chosen"]
    assert chosen in {"fenicsx", "mfem"} and selection["reason"].startswith(f"{chosen}:")
    statuses = {c["name"]: c["status"] for c in selection["candidates"]}
    assert statuses[chosen] == "chosen" and set(statuses) == {"fenicsx", "mfem", "openfoam"}
    name: str = chosen
    return name


def assert_loop(steps: dict[str, dict[str, Any]]) -> None:
    """Every step of the loop answered, consistently, and the checks passed."""
    assert assert_ok(steps["check"], "check")["valid"] is True
    chosen = assert_chosen(assert_ok(steps["check_auto"], "check")["selection"])
    counted = assert_ok(steps["dry_run"], "dry-run")
    assert counted["status"] == "counted" and counted["backend"] == chosen
    assert assert_chosen(counted["selection"]) == chosen
    ran = assert_ok(steps["run"], "run")
    assert ran["status"] == "succeeded" and ran["backend"] == chosen
    assert assert_chosen(ran["selection"]) == chosen
    run = Path(ran["directory"])
    record = json.loads((run / "run.json").read_text("utf-8"))
    assert record["backend"]["name"] == chosen
    assert record["selection"]["chosen"] == chosen  # the choice and its reasons are recorded
    assert record["diagnostics"]["dofs"] == counted["dofs"]  # the dry run counted what ran

    stats = assert_ok(steps["stress"], "query")
    assert stats["field"] == "von_mises_stress" and stats["unit"] == "Pa"
    (largest,) = stats["statistics"]
    assert math.isfinite(largest["max"]) and len(largest["max_at"]) == 3

    checks = assert_ok(steps["checks"], "query")
    assert checks["passed"] is True
    verdicts = {c["check"]: c["status"] for c in checks["checks"]}
    assert verdicts == {"convergence": "passed", "balance": "passed"}
    (balance,) = [c for c in checks["checks"] if c["check"] == "balance"]
    assert balance["physics"] == "membrane" and balance["quantity"] == "force"


def test_through_a_scripted_mcp_session(tmp_path: Path, case: Path) -> None:
    steps: dict[str, dict[str, Any]] = {}

    async def script(call: Call) -> None:
        entry = await call("catalog", {"name": "linear_elasticity"})
        assert entry["ok"] is True
        steps["check"] = await call("check", {"case": str(case)})
        steps["check_auto"] = await call("check", {"case": str(case), "backend": "auto"})
        steps["dry_run"] = await call("dry_run", {"case": str(case), "backend": "auto"})
        run = str(tmp_path / "runs" / "le1")
        steps["run"] = await call("run", {"case": str(case), "backend": "auto", "output": run})
        steps["stress"] = await call(
            "query", {"run": run, "kind": "stats", "field": "von_mises_stress"}
        )
        steps["checks"] = await call("query", {"run": run, "kind": "checks"})

    mcp_session(tmp_path, script)
    assert_loop(steps)


def test_through_the_command_line(tmp_path: Path, case: Path) -> None:
    run = str(tmp_path / "runs" / "le1")
    assert_loop(
        {
            "check": command_line(tmp_path, "check", str(case)),
            "check_auto": command_line(tmp_path, "check", str(case), "--backend", "auto"),
            "dry_run": command_line(tmp_path, "dry-run", str(case), "--backend", "auto"),
            "run": command_line(tmp_path, "run", str(case), "--backend", "auto", "-o", run),
            "stress": command_line(tmp_path, "query", run, "stats", "von_mises_stress"),
            "checks": command_line(tmp_path, "query", run, "checks"),
        }
    )
