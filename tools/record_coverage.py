"""Write which benchmarks must pass on each backend, for a run's credibility summary.

The tests know it: ``REFUSED`` and ``MIXED`` in ``tests/adapters/test_benchmarks.py``.
``pixi run reference-docs`` runs this; a test fails when the file is out of date.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "adapters"))

from test_benchmarks import coverage  # noqa: E402

TARGET = ROOT / "src" / "omsys" / "pipeline" / "internal" / "coverage.json"

if __name__ == "__main__":
    TARGET.write_text(json.dumps(coverage(), indent=2) + "\n", "utf-8")
    print(f"wrote {TARGET}")
