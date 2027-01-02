"""Acceptance case of milestone M4, Second method (docs/planning/milestones.md).

The lid-driven cavity at Reynolds number 100 on OpenFOAM must match Ghia, Ghia and Shin
within the tolerance of the shipped benchmark
``benchmarks/incompressible_flow/ghia_cavity.yaml``. The finite element backends must
refuse the case and suggest OpenFOAM, ``--backend auto`` must choose it, and a dry run
must count what the run solved. All are done as a user and an agent would: through the
``omsys`` command line, and through a scripted MCP session with ``omsys mcp`` over stdio.
The benchmark's own rules judge the numbers (ADR 0071); the test reads their verdicts.

Locally skipped when an environment or the OpenFOAM image is not installed; in CI they
must run, except in a job whose machine cannot run containers (ADR 0086).
"""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from engines import ROOT, require
from sessions import Call, assert_answered, command_line, mcp_session, query_arguments

SOLIDS = ["fenicsx", "mfem"]
CAVITY = ROOT / "benchmarks" / "incompressible_flow" / "ghia_cavity.yaml"
CASE = CAVITY.with_suffix(".case.yaml")
QUERIES = [
    {"kind": "contents"},
    {"kind": "stats", "field": "velocity"},
    {"kind": "stats", "field": "velocity", "region": "ymax"},
    {"kind": "integral", "field": "pressure", "region": "domain"},
    {"kind": "probe", "field": "velocity", "point": [0.5, 0.5]},
    {"kind": "line", "field": "velocity", "start": [0.5, 0], "end": [0.5, 1]},
    {"kind": "convergence"},
]


@pytest.fixture(autouse=True)
def installed() -> None:
    require("gmsh", "openfoam", *SOLIDS)


def assert_refused(document: dict[str, Any], backend: str) -> None:
    """The backend cannot solve a flow; the refusal suggests the one that can."""
    assert document["ok"] is False
    refusal, summary = document["issues"]
    assert (refusal["code"], refusal["pointer"]) == (
        "backend.unsupported_physics",
        "/physics/cavity/type",
    )
    assert (summary["code"], summary["found"]) == ("backend.cannot_run", backend)
    assert summary["alternatives"] == ["openfoam"]


def assert_chosen(selection: dict[str, Any]) -> None:
    """``--backend auto`` chose OpenFOAM, since the others' manifests refuse the case."""
    assert (selection["chosen"], selection["decided_by"]) == ("openfoam", "manifest")
    assert [(c["name"], c["status"], c["rule"]) for c in selection["candidates"]] == [
        ("fenicsx", "refused", "manifest"),
        ("mfem", "refused", "manifest"),
        ("openfoam", "chosen", None),
    ]


def assert_matches_ghia(document: dict[str, Any]) -> Path:
    """Both of Ghia's profiles are met within the benchmark's tolerance; return the run."""
    assert document["command"] == "verify"
    assert document["ok"] is True and document["issues"] == [], document["issues"]
    result = document["result"]
    assert result["status"] == "passed"
    rules = yaml.safe_load(CAVITY.read_text("utf-8"))["rules"]
    assert [(r["profile"], r["tolerance"]) for r in rules] == [
        ("u_vertical_centreline", 0.01),
        ("v_horizontal_centreline", 0.01),
    ]  # 1 % of the lid's speed (ADR 0085)
    for rule, reported in zip(rules, result["rules"], strict=True):
        assert (reported["rule"], reported["profile"]) == ("profile", rule["profile"])
        assert (reported["status"], reported["tolerance"]) == ("passed", rule["tolerance"])
    (level,) = result["levels"]
    run = Path(result["directory"]) / level["directory"]
    record = json.loads((run / "run.json").read_text("utf-8"))
    assert record["status"] == "succeeded"
    assert record["backend"]["name"] == "openfoam"  # the engine asked for ran
    assert (run / "report.md").is_file()
    return run


def assert_counted(document: dict[str, Any], run: Path) -> None:
    """The dry run chose OpenFOAM and counted the mesh and unknowns the run solved."""
    assert document["ok"] is True, document["issues"]
    result = document["result"]
    assert (result["status"], result["backend"]) == ("counted", "openfoam")
    assert_chosen(result["selection"])
    record = json.loads((run / "run.json").read_text("utf-8"))
    assert result["dofs"] == record["diagnostics"]["dofs"]
    size = ("dimension", "nodes", "cells")
    assert {k: result["mesh"][k] for k in size} == {k: record["mesh"][k] for k in size}


def assert_ran(document: dict[str, Any]) -> Path:
    """The run under ``auto`` chose OpenFOAM and succeeded; return its directory."""
    assert document["ok"] is True, document["issues"]
    result = document["result"]
    assert (result["status"], result["backend"]) == ("succeeded", "openfoam")
    assert_chosen(result["selection"])
    return Path(result["directory"])


def assert_checked(document: dict[str, Any], history: dict[str, Any]) -> None:
    """The flow converged, by its nonlinear residuals (ADR 0084); omsys has no balance for
    it, and says so (ADR 0083)."""
    assert {r["measure"] for r in history["result"]["history"]} == {"nonlinear"}
    assert document["ok"] is True, document["issues"]
    assert document["result"]["passed"] is False  # not every check was made; none failed
    assert [(c["check"], c["status"]) for c in document["result"]["checks"]] == [
        ("convergence", "passed"),
        ("balance", "not_checked"),
    ]


def test_through_the_command_line(tmp_path: Path) -> None:
    case = str(CASE)
    for backend in SOLIDS:
        assert_refused(command_line(tmp_path, "check", case, "--backend", backend), backend)
    verified = command_line(tmp_path, "verify", str(CAVITY), "--backend", "openfoam")
    assert_counted(
        command_line(tmp_path, "dry-run", case, "--backend", "auto"),
        assert_matches_ghia(verified),
    )
    run = assert_ran(command_line(tmp_path, "run", case, "--backend", "auto"))
    for query in QUERIES:
        assert_answered(query, command_line(tmp_path, *query_arguments(run, query)))
    assert_checked(
        command_line(tmp_path, "query", str(run), "checks"),
        command_line(tmp_path, "query", str(run), "convergence"),
    )


def test_through_a_scripted_mcp_session(tmp_path: Path) -> None:
    async def script(call: Call) -> None:
        catalog = await call("catalog", {"name": "incompressible_flow"})
        assert catalog["ok"] is True, catalog["issues"]
        case = str(CASE)
        for backend in SOLIDS:
            assert_refused(await call("check", {"case": case, "backend": backend}), backend)
        verified = await call("verify", {"benchmark": str(CAVITY), "backend": "openfoam"})
        solved = assert_matches_ghia(verified)
        assert_counted(await call("dry_run", {"case": case, "backend": "auto"}), solved)
        run = assert_ran(await call("run", {"case": case, "backend": "auto"}))
        for query in QUERIES:
            assert_answered(query, await call("query", {"run": str(run), **query}))
        assert_checked(
            await call("query", {"run": str(run), "kind": "checks"}),
            await call("query", {"run": str(run), "kind": "convergence"}),
        )

    mcp_session(tmp_path, script)
