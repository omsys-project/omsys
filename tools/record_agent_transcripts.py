"""Record the worked transcripts under docs/agents/transcripts from real MCP sessions.

Each transcript is a scripted session with ``omsys mcp`` over standard input and output,
on the installed engines: every call and the whole document it returned, as it came
back. The script fixes only the calls and the words between them; every number in a
transcript is from a run (AGENTS.md, ADR 0038). Paths are shown from ``/work``, the
session's folder, and ``/omsys``, the checkout.

Run with ``pixi run agent-transcripts``, which needs the ``gmsh``, ``fenicsx`` and
``mfem`` environments, after a change to what the tools return. The tests check that
every recorded call and document still follows the published schemas; they cannot
rerun the engines.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
from mcp import Client, StdioServerParameters

from omsys import __version__

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "docs" / "agents" / "transcripts"
LE1 = ROOT / "benchmarks" / "linear_elasticity" / "nafems_le1.yaml"

PLATE_DRAFT = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [20 cm, 10 cm]}
mesh: {generator: gmsh, size: 5 mm}
materials:
  aluminium: {conductivity: 237 W/(m*K)}
physics:
  plate:
    type: heat_transfer
    region: domain
    material: aluminium
    source: 2e5 W/m^3
    boundary_conditions:
      - {boundary: left, type: temperature, value: 20 degC}
      - {boundary: xmax, type: convection, coefficient: 25 W/(m^2*K), ambient: 20 degC}
"""
"""The agent's first draft: it names the left edge `left`, which the geometry calls
`xmin`."""


class Transcript:
    """One page: an introduction, then each step's words, call and document."""

    def __init__(self, title: str, introduction: str, folder: Path) -> None:
        """Start a page with its title and introduction; ``folder`` is the session's."""
        self.title = title
        self.lines = [f"# {title}", "", introduction, ""]
        self.folder = folder

    def shown(self, text: str) -> str:
        """Return ``text`` with the session's folder and the checkout as on the page."""
        return (
            text.replace(str(self.folder.resolve()), "/work")
            .replace(str(self.folder), "/work")
            .replace(str(ROOT), "/omsys")
        )

    def say(self, text: str) -> None:
        """Add the words before a step."""
        self.lines += [text, ""]

    def file(self, name: str, text: str) -> None:
        """Add a file the agent wrote."""
        self.lines += [f"`{name}`:", "", "```yaml", text.rstrip("\n"), "```", ""]

    def step(self, tool: str, arguments: dict[str, Any], document: dict[str, Any]) -> None:
        """Add a call and the whole document it returned."""
        call = {"tool": tool, "arguments": arguments}
        self.lines += [
            "Call:",
            "",
            "```json",
            self.shown(json.dumps(call, indent=2, ensure_ascii=False)),
            "```",
            "",
            "Returns:",
            "",
            "```json",
            self.shown(json.dumps(document, indent=2, ensure_ascii=False)),
            "```",
            "",
        ]

    def text(self, engines: str) -> str:
        """Return the page, saying when and with which engines it was recorded."""
        recorded = (
            f"Recorded on {datetime.now(UTC).date().isoformat()} with omsys {__version__} "
            f"({engines}) by `pixi run agent-transcripts`; every number is from those "
            "runs. Paths are shown from `/work`, the session's folder."
        )
        return "\n".join([*self.lines[:4], recorded, "", *self.lines[4:]]).rstrip() + "\n"


Call = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


def session(folder: Path, script: Callable[[Call], Awaitable[None]]) -> None:
    """Run ``script`` in one session with ``omsys mcp``, started from ``folder``."""
    config = folder / "config.toml"
    config.write_text("[limits]\nranks = 4\n", encoding="utf-8")
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "omsys.cli", "mcp"],
        cwd=str(folder),
        env={
            **os.environ,
            "OMSYS_CONFIG": str(config),
            "XDG_STATE_HOME": str(folder / "state"),
        },
    )

    async def go() -> None:
        async with Client(server, read_timeout_seconds=900) as client:

            async def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
                result = await client.call_tool(tool, arguments)
                if result.is_error or result.structured_content is None:
                    raise RuntimeError(f"{tool} returned no document: {result}")
                return result.structured_content

            await script(call)

    anyio.run(go)


def engines_of(document: dict[str, Any]) -> str:
    """Return the engines the ``backends`` document lists, for the page's header."""
    listed = [
        f"{b['name']}: {b['manifest']['engine']}"
        for b in document["result"]["backends"]
        if b.get("manifest")
    ]
    return "; ".join(listed)


def plate(folder: Path) -> tuple[Transcript, str]:
    """Record an agent writing a case, fixing what `check` reports and reading the answer."""
    page = Transcript(
        "Transcript: from a question to a checked answer",
        "The question: an aluminium plate, 20 cm by 10 cm, generates 2·10⁵ W/m³. Its left "
        "edge is held at 20 °C and its right edge loses heat to air at 20 °C with a film "
        "coefficient of 25 W/(m² K); the other edges are insulated. What is the hottest "
        "temperature in the plate, and where? The agent below writes the case, fixes it "
        "from what `check` reports, lets omsys choose the engine, and reads the answer "
        "from the run only once the run's checks have passed.",
        folder,
    )
    case = folder / "plate.yaml"
    engines = ""

    async def script(call: Call) -> None:
        nonlocal engines
        listed = await call("backends", {})
        engines = engines_of(listed)
        page.say(
            "The agent writes its first draft from the case schema and the catalog entry "
            "of `heat_transfer`. It calls the left edge `left`; the rectangle names its "
            "edges itself."
        )
        case.write_text(PLATE_DRAFT, encoding="utf-8")
        page.file("plate.yaml", PLATE_DRAFT)
        page.say("It checks the draft before anything else.")
        arguments: dict[str, Any] = {"case": str(case)}
        page.step("check", arguments, await call("check", arguments))
        page.say(
            "The issue says where (`pointer`), what was found and which names exist "
            "(`alternatives`). The agent replaces `left` with `xmin`, the edge at the "
            "smallest x, and checks again, now asking which backend would run it."
        )
        fixed = PLATE_DRAFT.replace("boundary: left", "boundary: xmin")
        case.write_text(fixed, encoding="utf-8")
        arguments = {"case": str(case), "backend": "auto"}
        page.step("check", arguments, await call("check", arguments))
        page.say("A dry run says how large the problem is, without solving it.")
        page.step("dry_run", arguments, await call("dry_run", arguments))
        page.say("It runs the case, again with the backend chosen by omsys's rules.")
        run = folder / "runs" / "plate"
        arguments = {"case": str(case), "backend": "auto", "output": str(run)}
        page.step("run", arguments, await call("run", arguments))
        page.say(
            "Before reading any number, the agent asks for the checks after the solve: "
            "whether the solver converged and whether the energy balance closes."
        )
        arguments = {"run": str(run), "kind": "checks"}
        page.step("query", arguments, await call("query", arguments))
        page.say(
            "They passed, so the run can answer the question: the largest temperature "
            "and where it is."
        )
        arguments = {"run": str(run), "kind": "stats", "field": "temperature"}
        page.step("query", arguments, await call("query", arguments))
        page.say(
            "The agent reports the maximum and its location from this document, with "
            "the run directory, and says that the numbers are omsys's, not its own."
        )

    session(folder, script)
    return page, engines


def le1(folder: Path) -> tuple[Transcript, str]:
    """Record an agent asking an engine that cannot run the case, then letting omsys choose."""
    page = Transcript(
        "Transcript: a refusal, a choice and a verification",
        "The NAFEMS LE1 benchmark, an elliptic membrane under outward pressure, asked "
        "for on 4 processes. The agent first names MFEM, which runs one process only; "
        "omsys refuses before meshing and names the backend that can. The agent then "
        "has omsys choose, reads the stress at the benchmark's point D, and verifies "
        "the benchmark against its published value.",
        folder,
    )
    shutil.copy(LE1.with_suffix(".geo"), folder)
    text = LE1.with_suffix(".case.yaml").read_text("utf-8") + "resources: {ranks: 4}\n"
    case = folder / "le1.yaml"
    case.write_text(text, encoding="utf-8")
    engines = ""

    async def script(call: Call) -> None:
        nonlocal engines
        engines = engines_of(await call("backends", {}))
        page.file("le1.yaml", text)
        page.say("The agent asks MFEM to check the case.")
        arguments: dict[str, Any] = {"case": str(case), "backend": "mfem"}
        page.step("check", arguments, await call("check", arguments))
        page.say(
            "The refusal names the backends that can run the case. Rather than pick one "
            "itself, the agent lets omsys choose, and runs."
        )
        run = folder / "runs" / "le1"
        arguments = {"case": str(case), "backend": "auto", "output": str(run)}
        page.step("run", arguments, await call("run", arguments))
        page.say("It reads the checks first.")
        arguments = {"run": str(run), "kind": "checks"}
        page.step("query", arguments, await call("query", arguments))
        page.say(
            "Then the stress at point D, (2 m, 0), where the benchmark publishes the "
            "hoop stress, sigma_yy."
        )
        arguments = {"run": str(run), "kind": "probe", "field": "stress", "point": [2, 0]}
        page.step("query", arguments, await call("query", arguments))
        page.say(
            "A probe is the agent's question; the benchmark is the reference. `verify` "
            "runs the shipped benchmark and judges it by its own rule."
        )
        arguments = {
            "benchmark": str(LE1),
            "backend": "auto",
            "output": str(folder / "runs" / "le1-verify"),
        }
        page.step("verify", arguments, await call("verify", arguments))

    session(folder, script)
    return page, engines


def main() -> None:
    """Record every transcript and write its page."""
    PAGES.mkdir(parents=True, exist_ok=True)
    for name, record in [("plate", plate), ("le1", le1)]:
        with tempfile.TemporaryDirectory(prefix="omsys-transcript-") as folder:
            page, engines = record(Path(folder))
            (PAGES / f"{name}.md").write_text(page.text(engines), encoding="utf-8")
        print(f"wrote {PAGES / f'{name}.md'}")


if __name__ == "__main__":
    main()
