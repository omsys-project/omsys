"""Acceptance case of milestone M1, First solve (docs/planning/milestones.md).

Heat conduction with a manufactured solution on FEniCSx: the shipped benchmark
``benchmarks/heat_transfer/manufactured_square.yaml`` must converge at its
theoretical rate, within the benchmark's tolerance of 0.1. It is run twice, as
a user and an agent would: through the ``omsys`` command line, and through a
scripted MCP session with ``omsys mcp`` over stdio. Every number asserted here
is one the run computed; the test only compares it with the rule.

Locally skipped when the ``gmsh`` or ``fenicsx`` environment is not installed;
in CI they must run.
"""

import json
import math
from pathlib import Path
from typing import Any

import pytest
import yaml
from engines import ROOT, require
from sessions import Call, command_line, mcp_session

BENCHMARK = ROOT / "benchmarks" / "heat_transfer" / "manufactured_square.yaml"


@pytest.fixture(autouse=True)
def installed() -> None:
    require("gmsh", "fenicsx")


def assert_converges(document: dict[str, Any]) -> None:
    """The verify document reports the benchmark passed, each rate within its tolerance."""
    assert document["command"] == "verify"
    assert document["ok"] is True and document["issues"] == [], document["issues"]
    result = document["result"]
    assert result["status"] == "passed"
    levels = result["levels"]
    assert [level["status"] for level in levels] == ["succeeded"] * 3
    cells = [level["cells"] for level in levels]
    assert cells == sorted(cells) and len(set(cells)) == 3  # the meshes refine
    rule = yaml.safe_load(BENCHMARK.read_text("utf-8"))["rules"][0]
    assert (rule["expected"], rule["tolerance"]) == (2, 0.1)  # the milestone's ±0.1
    (reported,) = result["rules"]
    assert reported["status"] == "passed"
    assert len(reported["rates"]) == 2
    for rate in reported["rates"]:
        assert abs(rate - rule["expected"]) <= rule["tolerance"], reported
    for i, rate in enumerate(reported["rates"]):  # each rate follows from the errors
        h = math.log(cells[i + 1] / cells[i]) / 2
        errors = reported["errors"]
        assert rate == pytest.approx(math.log(errors[i] / errors[i + 1]) / h)
    for level in levels:  # every level has its run record and report
        directory = Path(result["directory"]) / level["directory"]
        record = json.loads((directory / "run.json").read_text("utf-8"))
        assert record["status"] == "succeeded"
        assert (directory / "report.md").is_file()


def test_through_the_command_line(tmp_path: Path) -> None:
    case = BENCHMARK.parent / yaml.safe_load(BENCHMARK.read_text("utf-8"))["case"]
    checked = command_line(tmp_path, "check", str(case), "--backend", "fenicsx")
    assert checked["ok"] is True and checked["result"]["valid"] is True, checked["issues"]
    output = str(tmp_path / "runs")
    assert_converges(
        command_line(tmp_path, "verify", str(BENCHMARK), "--backend", "fenicsx", "-o", output)
    )


def test_through_a_scripted_mcp_session(tmp_path: Path) -> None:
    case = BENCHMARK.parent / yaml.safe_load(BENCHMARK.read_text("utf-8"))["case"]

    async def script(call: Call) -> None:
        catalog = await call("catalog", {"name": "heat_transfer"})
        assert catalog["ok"] is True, catalog["issues"]
        checked = await call("check", {"case": str(case), "backend": "fenicsx"})
        assert checked["ok"] is True and checked["result"]["valid"] is True, checked["issues"]
        document = await call("verify", {"benchmark": str(BENCHMARK), "backend": "fenicsx"})
        assert_converges(document)
        verified = document["result"]
        assert Path(verified["directory"]).parent == tmp_path / "runs"
        finest = Path(verified["directory"]) / verified["levels"][-1]["directory"]
        report = await call("report", {"directory": str(finest)})
        assert report["ok"] is True, report["issues"]

    mcp_session(tmp_path, script)
