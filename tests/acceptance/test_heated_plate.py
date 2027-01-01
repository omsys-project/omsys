"""Acceptance case of milestone M5, Coupled (docs/planning/milestones.md).

preCICE's flow over a heated plate, the fluid on OpenFOAM and the plate on FEniCSx, must
give the interface temperature preCICE publishes, within the tolerance of the shipped
benchmark ``benchmarks/coupled/heated_plate.yaml``. It is started as an asynchronous job,
followed while it runs and read when it has ended, as an agent would over MCP and as a user
would with the ``omsys`` command line. No single backend may take the case, and
``--backend auto`` must choose the two. The benchmark's own rules judge the numbers
(ADR 0071); the test reads their verdicts.

Locally skipped when an environment, the OpenFOAM image or preCICE is not installed; in CI
it must run, except in a job whose machine cannot run containers (ADR 0086).
"""

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from engines import ROOT, require
from sessions import Call, assert_answered, command_line, mcp_session

PLATE = ROOT / "benchmarks" / "coupled" / "heated_plate.yaml"
CASE = PLATE.with_suffix(".case.yaml")
SOLVERS = {"flow": "openfoam", "heated_plate": "fenicsx"}
NAMED = ",".join(f"{block}={backend}" for block, backend in SOLVERS.items())
UNABLE = {"fenicsx": "flow", "openfoam": "heated_plate"}
"""The block each backend cannot solve."""
QUERIES = [
    {"kind": "stats", "field": "temperature", "region": "plate"},
    {"kind": "probe", "field": "temperature", "point": [0.5, 0]},
]
ENDED = 120  # tries of a few seconds


@pytest.fixture(autouse=True)
def installed() -> None:
    require("gmsh", "precice", "openfoam_precice", *SOLVERS.values())


def assert_refused(document: dict[str, Any], backend: str) -> None:
    """One backend cannot solve both blocks: the refusal points to the one it cannot."""
    assert document["ok"] is False
    assert ("backend.unsupported_physics", f"/physics/{UNABLE[backend]}/type") in [
        (i["code"], i["pointer"]) for i in document["issues"]
    ]


def assert_accepted(document: dict[str, Any]) -> None:
    """``--backend auto`` chose a backend for each block, both of which accept the case."""
    assert document["ok"] is True, document["issues"]
    blocks = document["result"]["blocks"]
    assert {name: block["backend"] for name, block in blocks.items()} == {
        name: {"name": backend, "accepted": True} for name, backend in SOLVERS.items()
    }


def assert_matches_precice(document: dict[str, Any]) -> Path:
    """The interface temperature is preCICE's, in both blocks; return the coupled run."""
    assert document["command"] == "verify"
    assert document["ok"] is True, document["issues"]
    result = document["result"]
    assert result["status"] == "passed"
    rules = yaml.safe_load(PLATE.read_text("utf-8"))["rules"]
    assert [(r["block"], r["tolerance"]) for r in rules] == [(b, 0.05) for b in SOLVERS]
    for rule, reported in zip(rules, result["rules"], strict=True):
        assert (reported["rule"], reported["block"]) == ("profile", rule["block"])
        assert (reported["status"], reported["tolerance"]) == ("passed", rule["tolerance"])
    (level,) = result["levels"]
    run = Path(result["directory"]) / level["directory"]
    record = json.loads((run / "run.json").read_text("utf-8"))
    assert record["status"] == "succeeded"
    ran = {name: block["backend"] for name, block in record["blocks"].items()}
    assert ran == SOLVERS  # the engines asked for ran
    coupling = record["coupling"]
    assert (coupling["strength"], coupling["steps_not_converged"]) == ("strong", 0)
    assert coupling["steps_done"] == coupling["steps"] == 100
    return run


async def follow(ask: Callable[..., Awaitable[dict[str, Any]]], started: dict[str, Any]) -> Path:
    """Follow the job to its end, seeing it run and reading its logs; return its run."""
    assert started["ok"] is True, started["issues"]
    job = started["result"]["job"]
    states = []
    for _ in range(ENDED):
        answer = await ask("status", job=job, wait="5 s")
        assert answer["ok"] is True, answer["issues"]
        status = answer["result"]["job"]
        states.append(status["state"])
        if states[-1] != "running":
            break
        assert status["outcome"] is None
        logs = await ask("logs", job=job)
        assert logs["ok"] is True and logs["result"]["job"] == job
    assert states[0] == "running"  # `start` did not wait for the run
    assert states[-1] == "finished"
    return assert_matches_precice(status["outcome"])


def test_through_a_scripted_mcp_session(tmp_path: Path) -> None:
    async def script(call: Call) -> None:
        async def ask(tool: str, **arguments: Any) -> dict[str, Any]:
            return await call(tool, arguments)

        case = str(CASE)
        for backend in UNABLE:
            assert_refused(await ask("check", case=case, backend=backend), backend)
        assert_accepted(await ask("check", case=case, backend="auto"))
        started = await ask("start", file=str(PLATE), command="verify", backend=NAMED)
        run = str(await follow(ask, started))
        contents = await ask("query", run=run, kind="contents")
        assert [b["block"] for b in contents["result"]["blocks"]] == list(SOLVERS)
        for block in SOLVERS:
            for query in QUERIES:
                assert_answered(query, await ask("query", run=run, block=block, **query))

    mcp_session(tmp_path, script)


def test_through_the_command_line(tmp_path: Path) -> None:
    import anyio

    async def ask(command: str, *, job: str, wait: str | None = None) -> dict[str, Any]:
        options = [] if wait is None else ["--wait", wait]
        return command_line(tmp_path, command, job, *options)

    case = str(CASE)
    for backend in UNABLE:
        assert_refused(command_line(tmp_path, "check", case, "--backend", backend), backend)
    assert_accepted(command_line(tmp_path, "check", case, "--backend", "auto"))
    started = command_line(tmp_path, "start", "verify", str(PLATE), "--backend", "auto")
    anyio.run(follow, ask, started)
