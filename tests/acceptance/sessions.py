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
    """A user's environment, with no limits file of theirs and state kept in ``folder``."""
    return {
        **os.environ,
        "OMSYS_CONFIG": str(folder / "no-config.toml"),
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

    async def session() -> None:
        async with Client(server, read_timeout_seconds=TIMEOUT) as client:

            async def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
                result = await client.call_tool(tool, arguments)
                assert not result.is_error, result
                document = result.structured_content
                assert document is not None
                Draft202012Validator(output_schema()).validate(document)
                return document

            await script(call)

    anyio.run(session)
