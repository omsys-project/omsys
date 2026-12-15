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
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from omsys.adapters.fenicsx import fenicsx_environment_python
from omsys.adapters.gmsh import gmsh_environment_python
from omsys.cli.commands import output_schema

ROOT = Path(__file__).parents[2]
BENCHMARK = ROOT / "benchmarks" / "heat_transfer" / "manufactured_square.yaml"


def _import_error(python: list[str], module: str) -> str | None:
    try:
        completed = subprocess.run(
            [*python, "-c", f"import {module}"], capture_output=True, check=False, text=True
        )
    except OSError as err:
        return f"{python[0]}: {err}"
    if completed.returncode == 0:
        return None
    return f"import {module} with {python[0]} exited {completed.returncode}: {completed.stderr}"


_MISSING = [
    error
    for error in (
        _import_error(fenicsx_environment_python(), "dolfinx"),
        _import_error(gmsh_environment_python(), "gmsh"),
    )
    if error is not None
]
if _MISSING:
    if os.environ.get("CI"):
        raise RuntimeError(
            "the fenicsx and gmsh environments are required in CI:\n" + "\n".join(_MISSING)
        )
    pytest.skip("the fenicsx or gmsh environment is not installed", allow_module_level=True)


def environment(tmp_path: Path) -> dict[str, str]:
    """A user's environment, with no limits file of theirs and state kept in ``tmp_path``."""
    return {
        **os.environ,
        "OMSYS_CONFIG": str(tmp_path / "no-config.toml"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }


def assert_converges(document: dict[str, Any]) -> None:
    """The verify document reports the benchmark passed, each rate within its tolerance."""
    Draft202012Validator(output_schema()).validate(document)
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
    def omsys(*arguments: str) -> tuple[int, dict[str, Any]]:
        completed = subprocess.run(
            [sys.executable, "-m", "omsys.cli", *arguments, "--json"],
            capture_output=True,
            check=False,
            text=True,
            cwd=tmp_path,
            env=environment(tmp_path),
            timeout=900,
        )
        document: dict[str, Any] = json.loads(completed.stdout)
        Draft202012Validator(output_schema()).validate(document)
        return completed.returncode, document

    case = BENCHMARK.parent / yaml.safe_load(BENCHMARK.read_text("utf-8"))["case"]
    code, checked = omsys("check", str(case), "--backend", "fenicsx")
    assert code == 0 and checked["result"]["valid"] is True, checked["issues"]

    code, verified = omsys(
        "verify", str(BENCHMARK), "--backend", "fenicsx", "-o", str(tmp_path / "runs")
    )
    assert code == 0
    assert_converges(verified)


def test_through_a_scripted_mcp_session(tmp_path: Path) -> None:
    import anyio
    from mcp import Client, StdioServerParameters

    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "omsys.cli", "mcp"],
        cwd=str(tmp_path),
        env=environment(tmp_path),
    )
    case = BENCHMARK.parent / yaml.safe_load(BENCHMARK.read_text("utf-8"))["case"]

    async def session() -> list[dict[str, Any]]:
        async with Client(server, read_timeout_seconds=900) as client:
            documents = []
            for name, arguments in [
                ("catalog", {"name": "heat_transfer"}),
                ("check", {"case": str(case), "backend": "fenicsx"}),
                ("verify", {"benchmark": str(BENCHMARK), "backend": "fenicsx"}),
            ]:
                result = await client.call_tool(name, arguments)
                assert not result.is_error, result
                assert result.structured_content is not None
                documents.append(result.structured_content)
            verified = documents[-1]["result"]
            finest = Path(verified["directory"]) / verified["levels"][-1]["directory"]
            result = await client.call_tool("report", {"directory": str(finest)})
            assert result.structured_content is not None
            documents.append(result.structured_content)
            return documents

    catalog, checked, verified, report = anyio.run(session)
    for document in (catalog, checked, report):
        Draft202012Validator(output_schema()).validate(document)
        assert document["ok"] is True, document["issues"]
    assert checked["result"]["valid"] is True
    assert_converges(verified)
    assert Path(verified["result"]["directory"]).parent == tmp_path / "runs"
