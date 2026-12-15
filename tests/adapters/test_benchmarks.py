"""Every shipped benchmark, on every engine (ADR 0010, ADR 0071).

This is where omsys checks its computed numbers: each benchmark under ``benchmarks/``
runs through the verification harness, as ``omsys verify`` runs it, and must pass on
every engine that can run it. A benchmark an engine cannot run must be refused, never
skipped, and ``REFUSED`` says which. Locally the tests are skipped when an engine's
environment is not installed; in CI they must run.
"""

from pathlib import Path

import pytest
from engines import ENGINES, GMSH, ROOT, require

from omsys.adapters.gmsh import GMSH_MESHER
from omsys.pipeline.internal.benchmark_pages import benchmark_files
from omsys.pipeline.internal.run import Component
from omsys.pipeline.internal.verification import verify_benchmark

BENCHMARKS = ROOT / "benchmarks"
NAMES = [p.relative_to(BENCHMARKS).with_suffix("").as_posix() for p in benchmark_files(BENCHMARKS)]

REFUSED = {
    # engine: benchmarks it refuses, with why. Every other pair must pass.
    "mfem": {
        "heat_transfer/linear_two_ranks": "runs on one process (ADR 0070)",
        "heat_transfer/moving_boundary": "solves steady problems only",
        "heat_transfer/time_order_bdf2": "solves steady problems only",
        "heat_transfer/time_order_crank_nicolson": "solves steady problems only",
        "heat_transfer/time_order_implicit_euler": "solves steady problems only",
        "linear_elasticity/tension_two_ranks": "runs on one process (ADR 0070)",
    },
}


def test_the_refusals_name_shipped_benchmarks_and_engines() -> None:
    assert set(REFUSED) <= set(ENGINES)
    for names in REFUSED.values():
        assert set(names) <= set(NAMES)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("engine", sorted(ENGINES))
def test_benchmark(engine: str, name: str, tmp_path: Path) -> None:
    require(engine, "gmsh")
    factory, environment = ENGINES[engine]
    done = verify_benchmark(
        BENCHMARKS / f"{name}.yaml",
        tmp_path / "runs",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(factory, environment),
    )
    assert done.result is not None, done.issues
    if name in REFUSED.get(engine, {}):
        # Refused by the manifest before anything runs, at one level at least.
        assert "refused" in [level["status"] for level in done.result["levels"]]
        assert "verify.level_failed" in [i.code for i in done.issues]
        return
    assert done.passed, [i.message for i in done.issues]
