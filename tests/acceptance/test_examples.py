"""The cases that ship with omsys run as they are, and pass their checks (ADR 0100).

Locally skipped when the ``gmsh`` or ``fenicsx`` environment is not installed;
in CI they must run.
"""

from pathlib import Path

import pytest
from engines import require
from sessions import command_line

from omsys.cli.examples import EXAMPLES


@pytest.mark.parametrize("name", EXAMPLES)
def test_example_runs(name: str, tmp_path: Path) -> None:
    require("gmsh", "fenicsx")
    written = command_line(tmp_path, "examples", name, "--output", "case")
    assert written["ok"] is True, written["issues"]
    case = tmp_path / "case" / f"{name}.yaml"
    document = command_line(
        tmp_path, "run", str(case), "--backend", "fenicsx", "--output", str(tmp_path / "run")
    )
    assert document["ok"] is True and document["issues"] == [], document["issues"]
    assert {c["status"] for c in document["result"]["checks"]} == {"passed"}
