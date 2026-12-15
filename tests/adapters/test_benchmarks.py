"""Every shipped benchmark, on every engine (ADR 0010, ADR 0071).

This is where omsys checks its computed numbers: each benchmark under ``benchmarks/``
runs through the verification harness, as ``omsys verify`` runs it, and must pass on
every engine that can run it. A benchmark an engine cannot run must be refused, never
skipped, and ``REFUSED`` says which. Locally the tests are skipped when an engine's
environment is not installed; in CI they must run.
"""

import json
from pathlib import Path

import pytest
from engines import ENGINES, GMSH, ROOT, require

from omsys.adapters.gmsh import GMSH_MESHER
from omsys.pipeline.internal.benchmark_pages import benchmark_files
from omsys.pipeline.internal.comparison import compare_benchmark
from omsys.pipeline.internal.run import Component
from omsys.pipeline.internal.verification import verify_benchmark

BENCHMARKS = ROOT / "benchmarks"
NAMES = [p.relative_to(BENCHMARKS).with_suffix("").as_posix() for p in benchmark_files(BENCHMARKS)]

ONE_PROCESS = "backend.unsupported_resources"  # MFEM runs on one process (ADR 0070)
STEADY_ONLY = "backend.unsupported_analysis"  # MFEM solves steady problems only
REFUSED = {
    # engine: benchmarks it refuses, with the code its manifest refuses them with.
    # Every other pair must pass.
    "mfem": {
        "heat_transfer/linear_two_ranks": ONE_PROCESS,
        "heat_transfer/manufactured_two_ranks": ONE_PROCESS,
        "heat_transfer/moving_boundary": STEADY_ONLY,
        "heat_transfer/time_order_bdf2": STEADY_ONLY,
        "heat_transfer/time_order_crank_nicolson": STEADY_ONLY,
        "heat_transfer/time_order_implicit_euler": STEADY_ONLY,
        "linear_elasticity/tension_two_ranks": ONE_PROCESS,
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
    code = REFUSED.get(engine, {}).get(name)
    if code is not None:
        # Each level is refused by the manifest with that code, or runs and succeeds;
        # one at least is refused.
        statuses = []
        for level in done.result["levels"]:
            record = json.loads((tmp_path / "runs" / level["directory"] / "run.json").read_text())
            statuses.append(record["status"])
            if record["status"] == "refused":
                assert code in [i["code"] for i in record["issues"]], record["issues"]
            else:
                assert record["status"] == "succeeded", record["issues"]
        assert "refused" in statuses
        return
    assert done.passed, [i.message for i in done.issues]


def test_both_engines_are_compared_on_nafems_le1(tmp_path: Path) -> None:
    # The comparison's shape only: each engine's numbers are judged by the benchmark's
    # own rules above, and their spread is reported, never judged (ADR 0073).
    require(*ENGINES, "gmsh")
    done = compare_benchmark(
        BENCHMARKS / "linear_elasticity" / "nafems_le1.yaml",
        tmp_path / "runs",
        mesher=Component(GMSH_MESHER, GMSH),
        backends={name: Component(*ENGINES[name]) for name in sorted(ENGINES)},
    )
    assert done.passed, done.issues
    assert done.result is not None
    assert [b["name"] for b in done.result["backends"]] == sorted(ENGINES)
    assert all(b["engine"] for b in done.result["backends"])
    (rule,) = done.result["rules"]
    assert set(rule["by_backend"]) == set(ENGINES)
    assert None not in [v for values in rule["by_backend"].values() for v in values]
    assert rule["spread"][0] is not None
    report = (tmp_path / "runs" / "comparison.md").read_text("utf-8")
    assert all(f"`{name}`" in report for name in ENGINES)
