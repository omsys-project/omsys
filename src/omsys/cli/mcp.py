"""The MCP server: one tool per command, each returning the ``omsys-output/v1`` document (ADR 0061).

The server holds no logic of its own. Every tool calls the same function in
:mod:`omsys.cli.commands` as the CLI, so the two cannot drift apart (ADR 0027).
It speaks MCP over standard input and output, through the official ``mcp``
package, which is imported only here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from omsys import __version__

from . import commands
from .commands import Outcome

INSTRUCTIONS = """\
omsys checks and runs engineering simulations described in case files (YAML, schema
omsys/v0.1). Every tool returns an omsys-output/v1 document: `ok`, the command's
`result`, and `issues`, each with a stable code, a JSON pointer into the case file and,
where possible, alternatives and a fix. Read `schema` and `catalog` before writing a
case; `check` it before you `run` it. Paths are files on the machine running omsys;
give absolute paths. omsys reports only numbers its solvers computed.
"""

TOOL_NAMES = ("check", "run", "report", "verify", "schema", "catalog", "backends", "errors")

_READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def _document(command: str, outcome: Outcome) -> dict[str, Any]:
    from . import output_document  # the CLI's envelope, so both print the same document

    return output_document(command, outcome.result, outcome.issues)


def build_server() -> MCPServer:
    """Build the MCP server and its tools."""
    server = MCPServer(name="omsys", version=__version__, instructions=INSTRUCTIONS)

    @server.tool(
        title="Check a case file",
        description=(
            "Validate a case file without meshing or solving. With `backend`, also check "
            "it against that backend's capabilities and the user's limits. `strict` warns "
            "about numbers written without units."
        ),
        annotations=_READ_ONLY,
    )
    async def check(case: str, backend: str | None = None, strict: bool = False) -> dict[str, Any]:
        outcome = await anyio.to_thread.run_sync(
            lambda: commands.check(Path(case), backend=backend, strict=strict)
        )
        return _document("check", outcome)

    @server.tool(
        title="Run a case",
        description=(
            "Run a case file: validate, mesh, solve, and write run.json and the report "
            "into a new run directory. `output` names the directory, which must be new or "
            "empty; by default runs/<case name>-<n> under the server's working folder. "
            "`backend` is needed when several are installed. Returns the status and the "
            "run directory; read run.json there for the full record."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def run(
        case: str, output: str | None = None, backend: str | None = None
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        outcome = await anyio.to_thread.run_sync(
            lambda: commands.run(Path(case), output=directory, backend=backend)
        )
        return _document("run", outcome)

    @server.tool(
        title="Write a run report again",
        description="Write report.md and report.html of a run again from its run.json.",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def report(directory: str) -> dict[str, Any]:
        outcome = await anyio.to_thread.run_sync(lambda: commands.report(Path(directory)))
        return _document("report", outcome)

    @server.tool(
        title="Run a verification benchmark",
        description=(
            "Run a verification benchmark file (omsys-benchmark/v1): run its case once per "
            "refinement level, measure each result against the exact solution and report "
            "every rule as passed or failed, with the measured errors and convergence rates. "
            "`output` names the new or empty directory for the runs; by default "
            "runs/<benchmark name>-<n>. `backend` is needed when several are installed."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def verify(
        benchmark: str, output: str | None = None, backend: str | None = None
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        outcome = await anyio.to_thread.run_sync(
            lambda: commands.verify(Path(benchmark), output=directory, backend=backend)
        )
        return _document("verify", outcome)

    @server.tool(
        title="Get a published schema",
        description=(
            "Return a JSON Schema: `case` for case files, `run` for run.json records, "
            "`output` for the documents these tools return, `benchmark` for verification "
            "benchmark files."
        ),
        annotations=_READ_ONLY,
    )
    def schema(name: str = "case") -> dict[str, Any]:
        return _document("schema", commands.schema(name))

    @server.tool(
        title="Read the physics catalog",
        description=(
            "List the physics a case can use or, with `name`, return one entry: its "
            "equation, assumptions, parameters, boundary conditions, result fields, "
            "examples and documentation."
        ),
        annotations=_READ_ONLY,
    )
    def catalog(name: str | None = None) -> dict[str, Any]:
        return _document("catalog", commands.catalog(name))

    @server.tool(
        title="List the backends",
        description=(
            "List the installed backends and the mesher, each with its capability "
            "manifest and whether its environment starts."
        ),
        annotations=_READ_ONLY,
    )
    async def backends() -> dict[str, Any]:
        outcome = await anyio.to_thread.run_sync(commands.backends)
        return _document("backends", outcome)

    @server.tool(
        title="List the error codes",
        description="List every error code omsys can report, with how to fix it.",
        annotations=_READ_ONLY,
    )
    def errors() -> dict[str, Any]:
        return _document("errors", commands.errors())

    return server


def serve() -> None:
    """Serve MCP over standard input and output until the client closes it."""
    build_server().run("stdio")
