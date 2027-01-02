"""Acceptance case of milestone M2, Same model, two engines (docs/planning/milestones.md).

The shipped benchmark ``benchmarks/linear_elasticity/nafems_le1.yaml`` must pass on
FEniCSx and on MFEM, and the same case asking MFEM for 4 processes must be refused with
FEniCSx suggested; a dry run on each engine counts what its run solved. All are done
as a user and an agent would: through the ``omsys`` command line, and through a
scripted MCP session with ``omsys mcp`` over stdio. The benchmark's own rule judges the
numbers (ADR 0071); the test reads its verdicts.

Locally skipped when the ``gmsh``, ``fenicsx`` or ``mfem`` environment is not
installed; in CI they must run.
"""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from engines import ROOT, require
from sessions import Call, assert_answered, command_line, mcp_session, query_arguments

ENGINES = ["fenicsx", "mfem"]
LE1 = ROOT / "benchmarks" / "linear_elasticity" / "nafems_le1.yaml"
CASE = LE1.with_suffix(".case.yaml")
QUERIES = [
    {"kind": "contents"},
    {"kind": "stats", "field": "von_mises_stress", "region": "membrane"},
    {"kind": "stats", "field": "displacement", "region": "outer"},
    {"kind": "integral", "field": "stress", "region": "membrane"},
    {"kind": "probe", "field": "stress", "point": [2, 0]},
    {"kind": "convergence"},
    {"kind": "checks"},
]
"""Queries of each engine's LE1 results (milestone task M3-1)."""


@pytest.fixture(autouse=True)
def installed() -> None:
    require("gmsh", *ENGINES)


@pytest.fixture
def four_processes(tmp_path: Path) -> Path:
    """Write LE1's case, asking for 4 processes, beside a copy of its geometry."""
    shutil.copy(LE1.with_suffix(".geo"), tmp_path)
    case = tmp_path / "four_processes.yaml"
    text = LE1.with_suffix(".case.yaml").read_text("utf-8")
    case.write_text(text + "resources: {ranks: 4}\n", encoding="utf-8")
    return case


def assert_passes_on_both(document: dict[str, Any]) -> list[Path]:
    """LE1 passed on each engine, by its published value, and the report shows both.

    Return each engine's run directory.
    """
    assert document["ok"] is True and document["issues"] == [], document["issues"]
    result = document["result"]
    assert result["status"] == "passed"
    assert [(b["name"], b["status"]) for b in result["backends"]] == [
        (name, "passed") for name in ENGINES
    ]
    directory = Path(result["directory"])
    runs = []
    for backend in result["backends"]:
        (rule,) = backend["verification"]["rules"]
        assert (rule["rule"], rule["status"]) == ("point_value", "passed")
        (level,) = backend["verification"]["levels"]
        run = directory / backend["directory"] / level["directory"]
        runs.append(run)
        record = json.loads((run / "run.json").read_text("utf-8"))
        assert record["status"] == "succeeded"
        assert record["backend"]["name"] == backend["name"]  # the engine asked for ran
        assert backend["engine"]
    (compared,) = result["rules"]
    assert set(compared["by_backend"]) == set(ENGINES)
    assert len(compared["spread"]) == 1 and None not in compared["spread"]
    report = (directory / "comparison.md").read_text("utf-8")
    assert all(f"`{name}`" in report for name in ENGINES)
    return runs


def assert_counted(document: dict[str, Any], run: Path) -> None:
    """The dry run counted what the run solved: the same mesh and unknowns (ADR 0078)."""
    assert document["ok"] is True, document["issues"]
    record = json.loads((run / "run.json").read_text("utf-8"))
    result = document["result"]
    assert result["status"] == "counted"
    assert result["backend"] == record["backend"]["name"]
    assert result["dofs"] == record["diagnostics"]["dofs"]
    size = ("dimension", "nodes", "cells")
    assert {k: result["mesh"][k] for k in size} == {k: record["mesh"][k] for k in size}


def assert_chosen_automatically(ran: dict[str, Any], counted: dict[str, Any]) -> None:
    """`--backend auto` ran the case on the backend that accepts 4 processes, recorded why,
    and a dry run under `auto` chose the same backend and counted what it solved."""
    assert ran["ok"] is True, ran["issues"]
    result = ran["result"]
    assert result["status"] == "succeeded"
    assert result["backend"] == "fenicsx"
    selection = result["selection"]
    assert (selection["chosen"], selection["decided_by"]) == ("fenicsx", "manifest")
    assert [(c["name"], c["status"], c["rule"]) for c in selection["candidates"]] == [
        ("fenicsx", "chosen", None),
        ("mfem", "refused", "manifest"),
        ("openfoam", "refused", "manifest"),
    ]
    run = Path(result["directory"])
    record = json.loads((run / "run.json").read_text("utf-8"))
    mfem = next(c for c in record["selection"]["candidates"] if c["name"] == "mfem")
    assert [i["code"] for i in mfem["issues"]] == ["backend.unsupported_resources"]
    assert counted["result"]["selection"]["chosen"] == "fenicsx"
    assert_counted(counted, run)


def suggested_backend(document: dict[str, Any]) -> str:
    """MFEM refused the 4 processes; return the one backend the refusal suggests."""
    assert document["ok"] is False
    refusal, summary = document["issues"]
    assert (refusal["code"], refusal["pointer"], refusal["found"]) == (
        "backend.unsupported_resources",
        "/resources/ranks",
        "4",
    )
    assert (summary["code"], summary["found"]) == ("backend.cannot_run", "mfem")
    (name,) = summary["alternatives"]
    assert name in summary["fix"]
    return str(name)


def assert_nothing_ran(document: dict[str, Any]) -> None:
    """The run was refused before meshing or solving."""
    assert document["result"]["status"] == "refused"
    record = json.loads((Path(document["result"]["directory"]) / "run.json").read_text("utf-8"))
    assert record["mesh"] is None and record["results"] == []


def test_through_the_command_line(tmp_path: Path, four_processes: Path) -> None:
    named = [argument for name in ENGINES for argument in ("--backend", name)]
    runs = assert_passes_on_both(command_line(tmp_path, "compare", str(LE1), *named))
    for name, run in zip(ENGINES, runs, strict=True):
        counted = command_line(tmp_path, "dry-run", str(CASE), "--backend", name)
        assert_counted(counted, run)
        for query in QUERIES:
            assert_answered(query, command_line(tmp_path, *query_arguments(run, query)))

    case = str(four_processes)
    suggested = suggested_backend(command_line(tmp_path, "check", case, "--backend", "mfem"))
    assert suggested == "fenicsx"
    ran = command_line(tmp_path, "run", case, "--backend", "mfem")
    assert suggested_backend(ran) == "fenicsx"
    assert_nothing_ran(ran)
    # The suggestion holds: FEniCSx accepts the same case.
    accepted = command_line(tmp_path, "check", case, "--backend", suggested)
    assert accepted["ok"] is True and accepted["result"]["backend"]["accepted"] is True
    # Or omsys chooses, and says why (milestone task M3-5).
    assert_chosen_automatically(
        command_line(tmp_path, "run", case, "--backend", "auto"),
        command_line(tmp_path, "dry-run", case, "--backend", "auto"),
    )


def test_through_a_scripted_mcp_session(tmp_path: Path, four_processes: Path) -> None:
    async def script(call: Call) -> None:
        listed = await call("backends", {})
        assert set(ENGINES) <= {b["name"] for b in listed["result"]["backends"]}
        compared = await call("compare", {"benchmark": str(LE1), "backends": ENGINES})
        runs = assert_passes_on_both(compared)
        for name, run in zip(ENGINES, runs, strict=True):
            counted = await call("dry_run", {"case": str(CASE), "backend": name})
            assert_counted(counted, run)
            for query in QUERIES:
                assert_answered(query, await call("query", {"run": str(run), **query}))

        case = str(four_processes)
        suggested = suggested_backend(await call("check", {"case": case, "backend": "mfem"}))
        assert suggested == "fenicsx"
        ran = await call("run", {"case": case, "backend": "mfem"})
        assert suggested_backend(ran) == "fenicsx"
        assert_nothing_ran(ran)
        accepted = await call("check", {"case": case, "backend": suggested})
        assert accepted["ok"] is True and accepted["result"]["backend"]["accepted"] is True
        assert_chosen_automatically(
            await call("run", {"case": case, "backend": "auto"}),
            await call("dry_run", {"case": case, "backend": "auto"}),
        )

    mcp_session(tmp_path, script)
