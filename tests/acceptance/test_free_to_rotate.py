"""An elastic body free to rotate is refused before it is solved (ADR 0082).

On each engine, as a user and an agent meet it: through the ``omsys`` command line and
through a scripted MCP session.

Locally skipped when the ``gmsh``, ``fenicsx`` or ``mfem`` environment is not
installed; in CI they must run.
"""

from pathlib import Path
from typing import Any

import pytest
from engines import elastic, require
from sessions import Call, command_line, mcp_session

ENGINES = ["fenicsx", "mfem"]
HELD_ALONG_THEMSELVES = """      - {boundary: ymin, type: displacement, x: 0 m}
      - {boundary: xmin, type: displacement, y: 0 m}
      - {boundary: xmax, type: traction, value: {y: 1 MPa}}"""


@pytest.fixture(autouse=True)
def installed() -> None:
    require("gmsh", *ENGINES)


@pytest.fixture
def case(tmp_path: Path) -> Path:
    """A plate whose two edges are each held along themselves: it turns about their corner."""
    path = tmp_path / "plate.yaml"
    path.write_text(elastic(HELD_ALONG_THEMSELVES), encoding="utf-8")
    return path


def assert_refused(document: dict[str, Any], run: Path) -> None:
    assert document["ok"] is False
    (issue,) = document["issues"]
    assert issue["code"] == "backend.not_well_posed"
    assert issue["pointer"] == "/physics/body/boundary_conditions"
    assert issue["found"] == "rotation about z"
    assert "through (0, 0) m" in issue["message"]
    assert document["result"]["status"] == "refused"
    assert (run / "mesh" / "mesh.msh").is_file()
    assert not (run / "native").exists()  # nothing was given to the engine


@pytest.mark.parametrize("engine", ENGINES)
def test_through_the_command_line(engine: str, tmp_path: Path, case: Path) -> None:
    run = tmp_path / "run"
    document = command_line(tmp_path, "run", str(case), "--backend", engine, "--output", str(run))
    assert_refused(document, run)


def test_through_a_scripted_mcp_session(tmp_path: Path, case: Path) -> None:
    async def script(call: Call) -> None:
        for engine in ENGINES:
            run = tmp_path / engine
            arguments = {"case": str(case), "backend": engine, "output": str(run)}
            assert_refused(await call("run", arguments), run)

    mcp_session(tmp_path, script)
