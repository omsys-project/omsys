"""End-to-end tests check computed numbers only through benchmark files (ADR 0071).

The harness in ``omsys.pipeline.internal.fields`` is the one place that measures a
result against a reference, and only benchmarks reach it from the tests that run real
engines. A test there that read result arrays itself would be a check with no
benchmark file, no problem statement and no page, so this test refuses one.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
END_TO_END = [ROOT / "tests" / "adapters", ROOT / "tests" / "acceptance"]

READERS = {"h5py", "meshio", "numpy", "vtk", "vtkmodules", "omsys.pipeline.internal.fields"}
"""Modules that read or measure result values."""
VTK_SCRIPT = "tests/adapters/read_with_vtk.py"
"""Opens result files with VTK's reader and reports their layout only: no values."""
VALUES = re.compile(r"\bPointData\b|\b(l2_error|nodal_error)\b|GetRange|\bGetValue\b")
"""Code that reads result arrays or measures them, outside an import."""


def _imports(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names |= {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
    return names


def _problems(path: Path, root: Path = ROOT) -> list[str]:
    text = path.read_text("utf-8")
    tree = ast.parse(text)
    name = path.relative_to(root).as_posix()
    problems = []
    for module in _imports(tree):
        root = next((r for r in READERS if module == r or module.startswith(r + ".")), None)
        if root is not None and not (name == VTK_SCRIPT and root in ("vtk", "vtkmodules")):
            problems.append(f"{name} imports {module}")
    code = "\n".join(  # without comments and docstrings
        line.split("#")[0] for line in ast.unparse(tree).splitlines()
    )
    problems += [f"{name} uses {m.group(0)}" for m in VALUES.finditer(code)]
    return problems


def test_end_to_end_tests_measure_only_through_benchmarks() -> None:
    found = [p for folder in END_TO_END for f in sorted(folder.rglob("*.py")) for p in _problems(f)]
    assert found == [], (
        "check computed numbers with a benchmark file in benchmarks/ (ADR 0071): "
        + "; ".join(found)
    )


def test_a_test_reading_results_is_caught(tmp_path: Path) -> None:
    folder = tmp_path / "adapters"
    folder.mkdir()
    cases = {
        "a.py": "import h5py\n",
        "b.py": "from omsys.pipeline.internal import fields\n",
        "c.py": "x = step.get('range')\ny = grid.GetPointData().GetArray(0).GetRange()\n",
        "d.py": "import numpy as np  # an array of results\n",
    }
    for file, text in cases.items():
        (folder / file).write_text(text, encoding="utf-8")
    found = [p for f in sorted(folder.glob("*.py")) for p in _problems(f, tmp_path)]
    assert len(found) == 4, found
    assert any("GetRange" in p for p in found)
