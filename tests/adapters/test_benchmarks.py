"""Every shipped benchmark, on every engine (ADR 0010, ADR 0071).

This is where omsys checks its computed numbers: each benchmark under ``benchmarks/``
runs through the verification harness, as ``omsys verify`` runs it, and must pass on
every engine that can run it. A benchmark an engine cannot run must be refused, never
skipped, and ``REFUSED`` says which. Locally the tests are skipped when an engine's
environment is not installed; in CI they must run.
"""

import json
from importlib.resources import files
from pathlib import Path

import pytest
from engines import ENGINES, GMSH, ROOT, require

from omsys.adapters.gmsh import GMSH_MESHER
from omsys.model.validation import analysis_of, is_monolithic, validate_case_text
from omsys.pipeline.internal.benchmark_pages import benchmark_files
from omsys.pipeline.internal.credibility import coupled_key
from omsys.pipeline.internal.run import Component, PerBlock
from omsys.pipeline.internal.verification import load_benchmark, verify_benchmark

BENCHMARKS = ROOT / "benchmarks"
NAMES = [p.relative_to(BENCHMARKS).with_suffix("").as_posix() for p in benchmark_files(BENCHMARKS)]

ONE_PROCESS = "backend.unsupported_resources"  # MFEM runs on one process (ADR 0070)
STEADY_ONLY = "backend.unsupported_analysis"  # MFEM solves steady problems only
NO_SYMMETRY = "backend.unsupported_boundary_condition"  # on MFEM (ADR 0118)
NO_FLOW = NO_SOLIDS = NO_FORMS = NONLINEAR_SOLID = "backend.unsupported_physics"  # by the engine
SIMPLICES_ONLY = "mfem.unsupported_element"  # MFEM sees the cells once the mesh is there
NO_COUPLING = "backend.unsupported_coupling"
NOT_OF_TEMPERATURE = "backend.unsupported_property"  # MFEM solves linear problems (ADR 0110)
COUPLED = [name for name in NAMES if name.startswith("coupled/")]
MIXED = {
    # coupled benchmarks no engine solves alone, with the backend of each physics block
    "coupled/channel_on_slab": {"flow": "openfoam", "plate": "fenicsx"},
    "coupled/cooling_layers_bdf2": {"fluid_layer": "openfoam", "solid_layer": "fenicsx"},
    "coupled/cooling_layers_implicit_euler": {"fluid_layer": "openfoam", "solid_layer": "fenicsx"},
    "coupled/elastic_flag": {"flow": "openfoam", "flag": "fenicsx"},
    "coupled/heated_plate": {"flow": "openfoam", "heated_plate": "fenicsx"},
    "coupled/one_way_force": {"flow": "openfoam", "layer": "fenicsx"},
    "coupled/one_way_heat_flux": {"flow": "openfoam", "plate": "fenicsx"},
    "coupled/one_way_temperature": {"flow": "openfoam", "plate": "fenicsx"},
    "coupled/sheared_layers": {"flow": "openfoam", "layer": "fenicsx"},
}
SYSTEMS = [name for name in NAMES if name.startswith("dynamic_system/")]
NO_SYSTEMS = "backend.unsupported_kind"  # only FEniCSx, whose PETSc integrates in time
FLOWS = [name for name in NAMES if name.startswith(("incompressible_flow/", "thermal_flow/"))]
REFUSED = {
    # engine: benchmarks it refuses, with the code its manifest refuses them with.
    # Every other pair must pass.
    "fenicsx": {name: NO_FLOW for name in [*FLOWS, *MIXED]},
    "openfoam": {
        name: NO_SYSTEMS if name in SYSTEMS else NO_SOLIDS for name in NAMES if name not in FLOWS
    },
    "mfem": {
        **{name: NO_FLOW for name in FLOWS},
        **{name: NO_COUPLING for name in COUPLED},
        **{name: NO_FORMS for name in NAMES if name.startswith("weak_form/")},
        **{name: NO_SYSTEMS for name in SYSTEMS},
        "heat_transfer/adaptive_steps": STEADY_ONLY,
        "heat_transfer/continued_run": STEADY_ONLY,
        "heat_transfer/conductivity_of_temperature": NOT_OF_TEMPERATURE,
        "heat_transfer/conductivity_table": NOT_OF_TEMPERATURE,
        "heat_transfer/conductivity_two_ranks": NOT_OF_TEMPERATURE,
        "heat_transfer/heat_capacity_bdf2": STEADY_ONLY,
        "heat_transfer/heat_capacity_crank_nicolson": STEADY_ONLY,
        "heat_transfer/linear_two_ranks": ONE_PROCESS,
        "heat_transfer/manufactured_hexahedra": SIMPLICES_ONLY,
        "heat_transfer/manufactured_quadrilaterals": SIMPLICES_ONLY,
        "heat_transfer/manufactured_two_ranks": ONE_PROCESS,
        "heat_transfer/moving_boundary": STEADY_ONLY,
        "heat_transfer/time_order_bdf2": STEADY_ONLY,
        "heat_transfer/time_order_crank_nicolson": STEADY_ONLY,
        "heat_transfer/time_order_implicit_euler": STEADY_ONLY,
        "heat_transfer/two_slabs": STEADY_ONLY,
        "hyperelasticity/bent_strip": NONLINEAR_SOLID,
        "hyperelasticity/sheared_pad": NONLINEAR_SOLID,
        "hyperelasticity/squeezed_block": NONLINEAR_SOLID,
        "linear_elasticity/bent_block": SIMPLICES_ONLY,
        "linear_elasticity/cylinder_sector": NO_SYMMETRY,
        "linear_elasticity/continued_motion": STEADY_ONLY,
        "linear_elasticity/motion_bdf2": STEADY_ONLY,
        "linear_elasticity/motion_crank_nicolson": STEADY_ONLY,
        "linear_elasticity/motion_implicit_euler": STEADY_ONLY,
        "linear_elasticity/tension_two_ranks": ONE_PROCESS,
        "linear_elasticity/tilted_block": NO_SYMMETRY,
        "linear_elasticity/wave_in_a_bar": STEADY_ONLY,
        "plasticity/stretched_bar": NONLINEAR_SOLID,
        "plasticity/thick_sphere": NONLINEAR_SOLID,
    },
}


def coverage() -> dict[str, dict[str, dict[str, list[str]]]]:
    """Return the benchmarks that must pass, by physics, analysis and backend.

    Coupled ones are under ``coupled``, with both blocks' physics and backends as the key.
    """
    made: dict[str, dict[str, dict[str, list[str]]]] = {}
    for name in NAMES:
        data, _ = load_benchmark(BENCHMARKS / f"{name}.yaml")
        assert data is not None, name
        path = BENCHMARKS / f"{name}.case.yaml"
        case = validate_case_text(path.read_text("utf-8"), directory=path.parent).data
        assert case is not None, name
        if "system" in case:  # a dynamic system, which has no physics (ADR 0130)
            physics, analysis = {"system": "dynamic_system"}, "transient"
        else:
            physics = {block: entry["type"] for block, entry in case["physics"].items()}
            analysis = analysis_of(case)
        engines = [dict.fromkeys(physics, e) for e in sorted(ENGINES) if name not in REFUSED[e]]
        for by_block in [*engines, *([MIXED[name]] if name in MIXED else [])]:
            pairs = [(physics[block], engine) for block, engine in by_block.items()]
            kind, key = (
                ("coupled", coupled_key(pairs, is_monolithic(case))) if len(pairs) > 1 else pairs[0]
            )
            analyses = made.setdefault(kind, {}).setdefault(analysis, {})
            analyses.setdefault(key, []).append(name)
    return made


def test_the_shipped_coverage_is_what_these_tests_run() -> None:
    shipped = files("omsys.pipeline.internal").joinpath("coverage.json").read_text("utf-8")
    assert json.loads(shipped) == coverage(), "run `pixi run reference-docs`"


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
    alone = name.startswith("coupled/joined_")  # solved as one system
    if name in COUPLED and not alone and name not in REFUSED.get(engine, {}):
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
            place = tmp_path / "runs" / level["directory"]
            one = place / "run.json"  # a command's level holds its runs in folders
            for file in [one] if one.exists() else sorted(place.glob("*/run.json")):
                record = json.loads(file.read_text())
                statuses.append(record["status"])
                if record["status"] != "succeeded":
                    assert code in [i["code"] for i in record["issues"]], record["issues"]
        assert set(statuses) - {"succeeded"}
        return
    assert done.passed, [i.message for i in done.issues]
