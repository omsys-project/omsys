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
from omsys.pipeline.internal.run import Component, PerBlock
from omsys.pipeline.internal.verification import verify_benchmark

BENCHMARKS = ROOT / "benchmarks"
NAMES = [p.relative_to(BENCHMARKS).with_suffix("").as_posix() for p in benchmark_files(BENCHMARKS)]

ONE_PROCESS = "backend.unsupported_resources"  # MFEM runs on one process (ADR 0070)
STEADY_ONLY = "backend.unsupported_analysis"  # MFEM solves steady problems only
NO_FLOW = NO_SOLIDS = "backend.unsupported_physics"  # one solves solids, the other flow
SIMPLICES_ONLY = "mfem.unsupported_element"  # MFEM sees the cells once the mesh is there
NO_COUPLING = "backend.unsupported_coupling"
COUPLED = [name for name in NAMES if name.startswith("coupled/")]
MIXED = {
    # coupled benchmarks no engine solves alone, with the backend of each physics block
    "coupled/channel_on_slab": {"flow": "openfoam", "plate": "fenicsx"},
    "coupled/cooling_layers_bdf2": {"fluid_layer": "openfoam", "solid_layer": "fenicsx"},
    "coupled/cooling_layers_implicit_euler": {"fluid_layer": "openfoam", "solid_layer": "fenicsx"},
    "coupled/heated_plate": {"flow": "openfoam", "heated_plate": "fenicsx"},
    "coupled/one_way_heat_flux": {"flow": "openfoam", "plate": "fenicsx"},
    "coupled/one_way_temperature": {"flow": "openfoam", "plate": "fenicsx"},
}
FLOWS = [name for name in NAMES if name.startswith(("incompressible_flow/", "thermal_flow/"))]
REFUSED = {
    # engine: benchmarks it refuses, with the code its manifest refuses them with.
    # Every other pair must pass.
    "fenicsx": {name: NO_FLOW for name in [*FLOWS, *MIXED]},
    "openfoam": {name: NO_SOLIDS for name in NAMES if name not in FLOWS},
    "mfem": {
        **{name: NO_FLOW for name in FLOWS},
        **{name: NO_COUPLING for name in COUPLED},
        "heat_transfer/linear_two_ranks": ONE_PROCESS,
        "heat_transfer/manufactured_hexahedra": SIMPLICES_ONLY,
        "heat_transfer/manufactured_quadrilaterals": SIMPLICES_ONLY,
        "heat_transfer/manufactured_two_ranks": ONE_PROCESS,
        "heat_transfer/moving_boundary": STEADY_ONLY,
        "heat_transfer/time_order_bdf2": STEADY_ONLY,
        "heat_transfer/time_order_crank_nicolson": STEADY_ONLY,
        "heat_transfer/time_order_implicit_euler": STEADY_ONLY,
        "linear_elasticity/bent_block": SIMPLICES_ONLY,
        "linear_elasticity/tension_two_ranks": ONE_PROCESS,
    },
}


def test_the_refusals_name_shipped_benchmarks_and_engines() -> None:
    assert set(REFUSED) <= set(ENGINES)
    for names in REFUSED.values():
        assert set(names) <= set(NAMES)
    alone = [name for name in NAMES if any(name not in REFUSED[e] for e in ENGINES)]
    assert set(MIXED) == set(NAMES) - set(alone)  # every benchmark passes somewhere


@pytest.mark.parametrize("name", MIXED)
def test_benchmark_on_two_engines(name: str, tmp_path: Path) -> None:
    require("gmsh", "precice", "openfoam_precice", *MIXED[name].values())
    done = verify_benchmark(
        BENCHMARKS / f"{name}.yaml",
        tmp_path / "runs",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=PerBlock({block: Component(*ENGINES[e]) for block, e in MIXED[name].items()}),
    )
    assert done.passed, [i.message for i in done.issues]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("engine", sorted(ENGINES))
def test_benchmark(engine: str, name: str, tmp_path: Path) -> None:
    require(engine, "gmsh")
    if name in COUPLED and name not in REFUSED.get(engine, {}):
        require("precice")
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
        # Each level is refused with that code, by the manifest or once the mesh is there,
        # or runs and succeeds; one at least is refused.
        statuses = []
        for level in done.result["levels"]:
            record = json.loads((tmp_path / "runs" / level["directory"] / "run.json").read_text())
            statuses.append(record["status"])
            if record["status"] != "succeeded":
                assert code in [i["code"] for i in record["issues"]], record["issues"]
        assert set(statuses) != {"succeeded"}
        return
    assert done.passed, [i.message for i in done.issues]
