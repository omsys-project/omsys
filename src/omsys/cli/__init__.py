"""Layer 4: the command-line interface."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from omsys import __version__


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level ``omsys`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="omsys",
        description="Orchestrator for engineering simulation.",
    )
    parser.add_argument("--version", action="version", version=f"omsys {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``omsys`` command and return its exit code."""
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0
