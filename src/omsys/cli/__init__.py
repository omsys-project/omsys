"""Layer 4: the command-line interface.

Every command prints text for people by default and, with ``--json``, one JSON
document following the published output schema ``omsys-output/v1`` (ADR 0050).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

import omsys.adapters.fenicsx
import omsys.adapters.gmsh
import omsys.pipeline.interfaces
import omsys.pipeline.internal.limits
import omsys.pipeline.internal.run  # noqa: F401  (register their error codes)
from omsys import __version__
from omsys.model.errors import Issue, registered_codes

OUTPUT_FORMAT = "omsys-output/v1"


def output_document(command: str, result: Any, issues: Sequence[Issue] = ()) -> dict[str, Any]:
    """Wrap a command's result in the ``omsys-output/v1`` envelope."""
    return {
        "output": OUTPUT_FORMAT,
        "omsys": __version__,
        "command": command,
        "ok": not any(issue.severity == "error" for issue in issues),
        "result": result,
        "issues": [issue.to_dict() for issue in issues],
    }


def _errors(args: argparse.Namespace) -> int:
    codes = registered_codes()
    if args.json:
        result = {
            "codes": [
                {"code": c.code, "severity": c.severity, "summary": c.summary, "fix": c.fix}
                for c in codes
            ]
        }
        print(json.dumps(output_document("errors", result), indent=2))
        return 0
    width = max(len(c.code) for c in codes)
    for c in codes:
        print(f"{c.code:<{width}}  {c.severity:<7}  {c.summary}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level ``omsys`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="omsys",
        description="Orchestrator for engineering simulation.",
    )
    parser.add_argument("--version", action="version", version=f"omsys {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    errors = commands.add_parser(
        "errors", help="list every error code omsys can report, with how to fix it"
    )
    errors.add_argument("--json", action="store_true", help="print omsys-output/v1 JSON")
    errors.set_defaults(handler=_errors)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``omsys`` command and return its exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help(sys.stdout)
        return 0
    code: int = handler(args)
    return code
