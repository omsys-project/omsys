"""End-to-end tests check computed numbers only through benchmark files (ADR 0071).

The harness in ``omsys.pipeline.internal.fields`` is the one place that measures a
result against a reference, and only benchmarks reach it from the tests that run real
engines. A test there that read result arrays itself would be a check with no
benchmark file, no problem statement and no page, so this test refuses one.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
END_TO_END = [ROOT / "tests" / "adapters", ROOT / "tests" / "acceptance"]

FORBIDDEN = {
    r"\bh5py\b": "reads result files directly",
    r"\bPointData\b": "reads result arrays directly",
    r"pipeline\.internal\.fields": "measures results outside a benchmark",
    r"\b(l2_error|nodal_error)\b": "measures results outside a benchmark",
    r"""\[["']range["']\]""": "checks the values VTK reads",
}
ALLOWED = {
    # file, relative to tests/: why it may
    "adapters/read_with_vtk.py": "reports what VTK's reader sees, for tests of the file layout",
}


def test_end_to_end_tests_measure_only_through_benchmarks() -> None:
    found = []
    for folder in END_TO_END:
        for path in sorted(folder.rglob("*.py")):
            if path.relative_to(ROOT / "tests").as_posix() in ALLOWED:
                continue
            text = path.read_text("utf-8")
            for pattern, why in FORBIDDEN.items():
                for match in re.finditer(pattern, text):
                    line = text.count("\n", 0, match.start()) + 1
                    found.append(f"{path.relative_to(ROOT)}:{line} {why}")
    assert found == [], (
        "check computed numbers with a benchmark file in benchmarks/ (ADR 0071): "
        + "; ".join(found)
    )


def test_the_allowed_files_exist() -> None:
    for name in ALLOWED:
        assert (ROOT / "tests" / name).is_file(), name
