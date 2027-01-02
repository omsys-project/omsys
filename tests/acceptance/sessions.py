"""Call omsys as a user and as an agent do: the command line, and MCP over stdio.

Both run in a process of their own, from a given folder. Every document they return
is checked against the output schema.
"""

import json
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from omsys.cli.commands import output_schema

TIMEOUT = 900  # seconds, for one command or one tool call
Call = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


def environment(folder: Path) -> dict[str, str]:
    """A user's environment, with limits of its own and state kept in ``folder``.

    The limits allow 4 ranks whatever the machine's CPU count, which is the default
    limit: the M2 case must be refused by the backend, not by the limits.
    """
    config = folder / "config.toml"
    config.write_text("[limits]\nranks = 4\n", encoding="utf-8")
    return {
        **os.environ,
        "OMSYS_CONFIG": str(config),
        "XDG_STATE_HOME": str(folder / "state"),
    }


def command_line(folder: Path, *arguments: str) -> dict[str, Any]:
    """Run ``omsys`` with ``arguments`` and ``--json`` from ``folder``; return its document."""
    completed = subprocess.run(
        [sys.executable, "-m", "omsys.cli", *arguments, "--json"],
        capture_output=True,
        check=False,
        text=True,
        cwd=folder,
        env=environment(folder),
        timeout=TIMEOUT,
    )
    document: dict[str, Any] = json.loads(completed.stdout)
    Draft202012Validator(output_schema()).validate(document)
    assert completed.returncode == (0 if document["ok"] else 1), completed.stderr
    return document


def mcp_session(folder: Path, script: Callable[[Call], Awaitable[None]]) -> None:
    """Run ``script`` in one session with ``omsys mcp``, started from ``folder``.

    The script gets a function that calls a tool and returns its document.
    """
    import anyio
    from mcp import Client, StdioServerParameters

    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "omsys.cli", "mcp"],
        cwd=str(folder),
        env=environment(folder),
    )

    failures: list[Exception] = []

    async def session() -> None:
        async with Client(server, read_timeout_seconds=TIMEOUT) as client:

            async def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
                result = await client.call_tool(tool, arguments)
                assert not result.is_error, result
                document = result.structured_content
                assert document is not None
                Draft202012Validator(output_schema()).validate(document)
                return document

            try:
                await script(call)
            except Exception as err:  # raised below, outside the client's task groups
                failures.append(err)

    anyio.run(session)
    if failures:
        raise failures[0]


def query_arguments(run: Path, query: dict[str, Any]) -> list[str]:
    """Return the command-line arguments of a query given as MCP tool arguments."""
    argv = ["query", str(run), query["kind"]]
    if "field" in query:
        argv.append(query["field"])
    if "region" in query:
        argv += ["--region", query["region"]]
    if "point" in query:
        argv += ["--point", *(str(c) for c in query["point"])]
    for end in ("start", "end"):
        if end in query:
            argv += [f"--{end}", *(str(c) for c in query[end])]
    return argv


def assert_answered(query: dict[str, Any], document: dict[str, Any]) -> None:
    """The query was answered, of the kind asked, about what was asked.

    Only the form of the answer is checked: the numbers are the benchmarks' to judge
    (ADR 0071).
    """
    assert document["command"] == "query"
    assert document["ok"] is True and document["issues"] == [], document["issues"]
    result = document["result"]
    assert result["query"] == query["kind"]
    if "field" in query:
        assert result["field"] == query["field"]
        width = len(result["components"])
        kinds = ("statistics", "values", "integrals", "profiles")
        rows = next((result[k] for k in kinds if k in result), None)
        assert rows is not None and len(rows) in (width, width + 1)  # a vector's magnitude
    if "region" in query:
        assert result["region"] == query["region"] and result["measure"] > 0
    if query["kind"] == "convergence":
        assert result["converged"] is True and result["records"] >= 1
    if query["kind"] == "checks":  # a verdict: convergence and balance both passed
        assert result["passed"] is True
        assert [c["check"] for c in result["checks"]] == ["convergence", "balance"]
