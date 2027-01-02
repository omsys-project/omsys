"""What every engine must do besides solving correctly (ADR 0010, ADR 0069, ADR 0070).

Refusals, reported failures, wall time and files VTK opens, on each backend through
the isolated runner. Whether the numbers are right is for the benchmarks, in
``tests/adapters/test_benchmarks.py`` (ADR 0071).
"""

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest
from engines import (
    CONVECTION,
    ENGINES,
    FLUX,
    GMSH,
    GMSH_MESHER,
    HERE,
    PULL,
    ROOT,
    VALID,
    backend,
    case_from,
    elastic,
    mesh_of,
    open_with_vtk,
    require,
    run_on,
    solve,
    square,
)
from jsonschema import Draft202012Validator

from omsys.model.errors import Issue
from omsys.model.expressions import MAX_HEIGHT
from omsys.pipeline.interfaces import MeshRegion, Resources
from omsys.pipeline.internal.run import Component, dry_run_case
from omsys.pipeline.internal.runner import RemoteBackend, StepFailed, SubprocessRunner

SQUARE = ROOT / "benchmarks" / "heat_transfer" / "manufactured_square.yaml"

pytestmark = pytest.mark.parametrize("engine", ["fenicsx", "mfem"])  # the solids


# --- heat conduction -----------------------------------------------------------------------


def test_boundary_value_is_checked_only_on_its_boundary(engine: str, tmp_path: Path) -> None:
    # 400 - 500 x is 400 K on xmin and negative across most of the square.
    physics = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: {expression: "400 - 500*x"}}
      - {boundary: xmax, type: convection, coefficient: 10 W/(m^2*K),
         ambient: {expression: "300 - 400*(1 - x)"}}"""
    run = solve(case_from(square(physics)), tmp_path, engine)
    assert run.issues == []


BELOW_ZERO = {
    "temperature": """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: {expression: "100 - 200*y"}}""",
    "ambient": """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: xmax, type: convection, coefficient: 10 W/(m^2*K),
         ambient: {expression: "100 - 200*y"}}""",
}


@pytest.mark.parametrize(
    ("physics", "pointer"),
    [(BELOW_ZERO["temperature"], "0/value"), (BELOW_ZERO["ambient"], "1/ambient")],
    ids=["temperature", "ambient"],
)
def test_temperature_below_absolute_zero_is_reported(
    engine: str, physics: str, pointer: str, tmp_path: Path
) -> None:
    run = solve(case_from(square(physics)), tmp_path, engine)
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("units.below_absolute_zero", f"/physics/body/boundary_conditions/{pointer}")
    ]
    assert run.results is None


@pytest.mark.parametrize("formula", ["300 + sqrt(y - 0.5)", "300 + 1/y"], ids=["sqrt", "division"])
def test_a_boundary_value_that_is_not_finite_is_reported(
    engine: str, formula: str, tmp_path: Path
) -> None:
    # PETSc calls the solve of a NaN system converged; the run used to succeed.
    physics = f"""    boundary_conditions:
      - {{boundary: xmin, type: temperature, value: {{expression: "{formula}"}}}}"""
    run = solve(case_from(square(physics)), tmp_path, engine)
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("backend.non_finite_value", "/physics/body/boundary_conditions/0/value")
    ]
    assert run.results is None


def test_a_source_that_is_not_finite_gives_no_result(engine: str, tmp_path: Path) -> None:
    physics = (
        FLUX
        + """
    source: {expression: "sqrt(x - 0.5)"}"""
    )
    run = solve(case_from(square(physics)), tmp_path, engine)
    assert [i.code for i in run.issues] == ["backend.non_finite_value"]
    assert run.results is None


@pytest.mark.parametrize("formula", ["1/0", "(-1)^0.5", "abs((-1)^0.5)", "10^400"])
@pytest.mark.parametrize("where", ["source", "temperature"])
def test_a_constant_that_is_not_a_real_number_is_reported(
    engine: str, where: str, formula: str, tmp_path: Path
) -> None:
    # UFL folds constants, taking a root of -1 as complex; the engine used to exit with status 1.
    value = f'{{expression: "{formula}"}}'
    source, fixed = (value, "300 K") if where == "source" else ("0", value)
    physics = f"""    source: {source}
    boundary_conditions:
      - {{boundary: xmin, type: temperature, value: {fixed}}}"""
    run = solve(case_from(square(physics)), tmp_path, engine)
    pointer = "source" if where == "source" else "boundary_conditions/0/value"
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("backend.non_finite_value", f"/physics/body/{pointer}")
    ]
    assert run.results is None


def test_the_tallest_expression_accepted_is_solved(engine: str, tmp_path: Path) -> None:
    terms = "+".join(["x"] * (MAX_HEIGHT + 1))
    physics = (
        FLUX
        + f"""
    source: {{expression: "{terms}"}}"""
    )
    run = solve(case_from(square(physics)), tmp_path, engine)
    assert run.ok, run.issues


def test_stopping_the_run_stops_the_solver(engine: str, tmp_path: Path) -> None:
    # The disk limit and an interrupt stop the worker; the solver has a session of its own.
    case = case_from(square(FLUX))
    log = tmp_path / "native" / "engine.log"

    def watch() -> Issue | None:
        return Issue("limits.disk_exceeded", "", "stop") if log.exists() else None

    require(engine)
    factory, environment = ENGINES[engine]
    remote = RemoteBackend(factory, SubprocessRunner(environment, tmp_path / "s", watch=watch))
    native = remote.translate(case, mesh_of(case, tmp_path), tmp_path / "native")
    with pytest.raises(StepFailed):
        remote.run(native, Resources())
    left = subprocess.run(
        ["pgrep", "-f", f"omsys.adapters.{engine}.solver {native.directory}"],
        capture_output=True,
        check=False,
    )
    assert left.stdout == b""


def test_a_condition_whose_boundary_is_not_in_the_mesh_is_refused(
    engine: str, tmp_path: Path
) -> None:
    case = case_from(square(FLUX))
    mesh = mesh_of(case, tmp_path)
    regions = dict(mesh.regions) | {"xmax": MeshRegion(kind="boundary", tag=99)}
    remote = backend(engine, tmp_path)
    native = remote.translate(
        case, mesh.model_copy(update={"regions": regions}), tmp_path / "native"
    )
    outcome = remote.run(native, Resources())
    assert not outcome.succeeded
    assert [(i.code, i.pointer) for i in remote.diagnostics(native, outcome).issues] == [
        ("backend.boundary_not_in_mesh", "/physics/body/boundary_conditions/1/boundary")
    ]


def test_two_names_of_one_boundary_do_not_hide_a_conflict(engine: str, tmp_path: Path) -> None:
    # Only the mesh shows that `left` and `xmin` are one edge (ADR 0074).
    physics = """    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: left, type: temperature, value: 400 K}"""
    regions = "regions: {left: {dim: boundary, select: {plane: {point: [0, 0], normal: [1, 0]}}}}"
    run = solve(case_from(square(physics, extra=regions)), tmp_path, engine)
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("model.conflicting_conditions", "/physics/body/boundary_conditions/1")
    ]
    assert run.results is None


def test_an_iterative_solve_reports_its_convergence(engine: str, tmp_path: Path) -> None:
    extra = "solver: {linear: {method: iterative, relative_tolerance: 1e-12}}"
    run = solve(case_from(square(CONVECTION, extra=extra)), tmp_path, engine)
    assert run.issues == []
    assert run.diagnostics is not None and run.diagnostics.converged
    assert run.diagnostics.convergence[0].iteration > 0


@pytest.mark.parametrize("method", ["direct", "iterative"])
def test_diagnostics_name_each_system_with_its_unknowns_and_true_residual(
    engine: str, method: str, tmp_path: Path
) -> None:
    """Every solve is recorded the same way on every engine (ADR 0076)."""
    extra = f"solver: {{linear: {{method: {method}, relative_tolerance: 1e-12}}}}"
    (tmp_path / "heat").mkdir()
    (tmp_path / "plate").mkdir()
    heat = run_on(engine, tmp_path / "heat", square(CONVECTION, extra=extra))
    plate = run_on(engine, tmp_path / "plate", (VALID / "elastic_plate.yaml").read_text("utf-8"))
    for result, systems in [
        (heat, ["temperature"]),
        (plate, ["displacement", "stress", "von_mises_stress"]),
    ]:
        assert result.ok, result.issues
        diagnostics = result.record["diagnostics"]
        assert diagnostics["converged"] is True
        assert [r["system"] for r in diagnostics["convergence"]] == systems
        assert sorted(diagnostics["dofs"]) == sorted(systems)
        nodes = result.record["mesh"]["nodes"]
        assert diagnostics["dofs"][systems[0]] in (nodes, 2 * nodes, 3 * nodes)
        for record in diagnostics["convergence"]:
            assert record["iteration"] >= 1
            # A converged solve leaves a small residual: PETSc's 0 for a direct solve is gone.
            assert record["residual"] is not None and 0 < record["residual"] < 1e-8
        assert any(m["text"].startswith("ran on 1 ") for m in diagnostics["messages"])
    assert plate.record["diagnostics"]["dofs"]["stress"] == 9 * plate.record["mesh"]["nodes"]


def test_checks_after_the_solve_pass_with_a_reaction_for_each_fixed_condition(
    engine: str, tmp_path: Path
) -> None:
    """Both checks pass on a correct result, every fixed condition reports what it
    supplies, and the balance names every load (ADR 0077)."""
    (tmp_path / "heat").mkdir()
    (tmp_path / "plate").mkdir()
    heat = run_on(engine, tmp_path / "heat", square(CONVECTION))
    plate = run_on(engine, tmp_path / "plate", (VALID / "elastic_plate.yaml").read_text("utf-8"))
    for result, physics, fixed, terms in [
        (heat, "body", [0], ["convection", "fixed"]),
        (plate, "plate", [0, 1], ["body_force", "support", "support", "traction", "pressure"]),
    ]:
        assert result.ok, result.issues
        record = result.record
        assert "post_solve" in record["checks"]
        assert [(c["check"], c["physics"], c["status"]) for c in record["post_solve"]] == [
            ("convergence", None, "passed"),
            ("balance", physics, "passed"),
        ]
        conditions = [f"/physics/{physics}/boundary_conditions/{i}" for i in fixed]
        reactions = record["diagnostics"]["reactions"]
        assert sorted(r["condition"] for r in reactions) == conditions
        assert all(r["time"] is None for r in reactions)
        assert [t["term"] for t in record["post_solve"][1]["terms"]] == terms


def test_a_dry_run_counts_what_the_run_solves(engine: str, tmp_path: Path) -> None:
    """The unknowns a dry run counts are those the run records, system by system, on the
    same mesh: in 2D and 3D, on one rank and, where the engine runs in parallel, two
    (ADR 0078)."""
    cases = {
        "heat": square(CONVECTION),
        "plate": (VALID / "elastic_plate.yaml").read_text("utf-8"),
        "cube": (VALID / "elastic_cube.yaml").read_text("utf-8"),
    }
    if engine == "fenicsx":
        cases["ranks"] = square(CONVECTION, extra="resources: {ranks: 2}")
    factory, environment = ENGINES[engine]
    for name, text in cases.items():
        (tmp_path / name).mkdir()
        ran = run_on(engine, tmp_path / name, text)
        assert ran.ok, ran.issues
        counted = dry_run_case(
            tmp_path / name / "case.yaml",
            mesher=Component(GMSH_MESHER, GMSH),
            backend=Component(factory, environment),
        )
        assert counted.status == "counted", counted.issues
        assert counted.dofs == ran.record["diagnostics"]["dofs"], name
        assert counted.mesh is not None
        for key in ("dimension", "nodes", "cells"):
            assert counted.mesh[key] == ran.record["mesh"][key], name


def test_settings_the_case_leaves_out_are_chosen_from_its_character(
    engine: str, tmp_path: Path
) -> None:
    """The engine applies omsys's choices and records who chose each setting (ADR 0080)."""
    (tmp_path / "steady").mkdir()
    steady = run_on(engine, tmp_path / "steady", square(CONVECTION))
    assert steady.ok, steady.issues
    record = steady.record
    assert record["choices"]["chosen_by"] == "character"
    linear = record["backend"]["settings"]["linear_solver"]
    assert (linear["method"], linear["chosen_by"]) == ("direct", "character")
    if engine != "fenicsx":
        return  # MFEM runs no transient case
    (tmp_path / "transient").mkdir()
    text = (VALID / "transient_plate.yaml").read_text("utf-8")
    transient = run_on(engine, tmp_path / "transient", text.replace("scheme: bdf2", ""))
    assert transient.ok, transient.issues
    time = transient.record["backend"]["settings"]["time"]
    assert (time["scheme"], time["chosen_by"]) == ("implicit_euler", "character")
    # A scheme the case names is the case's.
    (tmp_path / "named").mkdir()
    named = run_on(engine, tmp_path / "named", text)
    assert named.record["backend"]["settings"]["time"]["chosen_by"] == "case"


def test_solver_failure_is_reported(engine: str, tmp_path: Path) -> None:
    extra = (
        "solver: {linear: {method: iterative, preconditioner: none, max_iterations: 1, "
        "relative_tolerance: 1e-12}}"
    )
    run = solve(case_from(square(FLUX, extra=extra)), tmp_path, engine)
    assert [(i.code, i.pointer) for i in run.issues] == [
        ("backend.solver_failed", "/solver/linear")
    ]
    assert run.results is None


def test_wall_time_stops_the_solver(engine: str, tmp_path: Path) -> None:
    case = case_from(square(FLUX))
    remote = backend(engine, tmp_path)
    native = remote.translate(case, mesh_of(case, tmp_path), tmp_path / "native")
    outcome = remote.run(native, Resources(wall_time=0.2))
    assert not outcome.succeeded
    assert (native.directory / "timed_out").is_file()
    diagnostics = remote.diagnostics(native, outcome)
    assert [i.code for i in diagnostics.issues] == ["backend.timed_out"]
    left = subprocess.run(
        ["pgrep", "-f", f"omsys.adapters.{engine}.solver {native.directory}"],
        capture_output=True,
        check=False,
    )
    assert left.stdout == b""


# --- linear elasticity ---------------------------------------------------------------------


def test_elastic_plate_without_support_is_refused(engine: str, tmp_path: Path) -> None:
    conditions = "      - {boundary: xmax, type: traction, value: {x: 50 MPa}}"
    run = solve(case_from(elastic(conditions)), tmp_path, engine)
    assert [(i.code, i.pointer, i.found) for i in run.issues] == [
        ("backend.not_well_posed", "/physics/body/boundary_conditions", "x, y")
    ]
    assert run.results is None


def test_cube_from_a_file_free_along_z_is_refused_once_meshed(engine: str, tmp_path: Path) -> None:
    text = elastic(PULL, plane="").replace(
        "geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}", "geometry: {file: cube.geo}"
    )
    run = solve(case_from(text, base=HERE), tmp_path, engine)
    assert [(i.code, i.pointer, i.found) for i in run.issues] == [
        ("backend.not_well_posed", "/physics/body/boundary_conditions", "z")
    ]
    assert run.results is None
    # A dry run refuses it too: the supports are checked on the mesh (ADR 0082).
    (tmp_path / "dry").mkdir()
    case = tmp_path / "dry" / "case.yaml"
    case.write_text(text, encoding="utf-8")
    shutil.copy(HERE / "cube.geo", tmp_path / "dry")
    factory, environment = ENGINES[engine]
    counted = dry_run_case(
        case, mesher=Component(GMSH_MESHER, GMSH), backend=Component(factory, environment)
    )
    assert counted.status == "refused" and counted.dofs is None
    assert [(i.code, i.found) for i in counted.issues] == [("backend.not_well_posed", "z")]


BOX = "geometry: {shape: box, min: [0, 0, 0], max: [1, 1, 1]}"
HINGED = """      - {boundary: xmin, type: displacement, x: 0 m}
      - {boundary: zmin, type: displacement, y: 0 m}
      - {boundary: ymin, type: displacement, z: 0 m}"""


@pytest.mark.parametrize("method", ["direct", "iterative"])
@pytest.mark.parametrize("order", [1, 2])
def test_a_cube_free_to_rotate_is_refused(
    engine: str, method: str, order: int, tmp_path: Path
) -> None:
    # Every axis is held, so the check for sliding passes; the cube still turns about x.
    text = elastic(HINGED, plane="", size=f"0.5, order: {order}").replace(
        "geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}", BOX
    )
    text += f"solver: {{linear: {{method: {method}}}}}\n"
    run = solve(case_from(text), tmp_path, engine)
    assert [(i.code, i.pointer, i.found) for i in run.issues] == [
        ("backend.not_well_posed", "/physics/body/boundary_conditions", "rotation about x")
    ]
    assert run.results is None


# --- whole runs ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["elastic_plate.yaml", "elastic_cube.yaml"])
def test_elasticity_results_open_with_vtk(engine: str, name: str, tmp_path: Path) -> None:
    result = run_on(engine, tmp_path, (VALID / name).read_text("utf-8"))
    assert result.ok, result.issues
    record = result.record
    seen = {}
    for file in record["results"]:
        (field,) = file["fields"]
        (step,) = open_with_vtk(result.directory / file["file"])["steps"]
        assert step["arrays"] == [field["name"]]
        assert step["points"] == record["mesh"]["nodes"]
        seen[field["name"]] = (step["components"][0], field["unit"])
    # Vectors have three components and the stress nine, in 2D as in 3D (ADR 0066).
    assert seen == {"displacement": (3, "m"), "stress": (9, "Pa"), "von_mises_stress": (1, "Pa")}
    if engine == "mfem":
        settings = record["backend"]["settings"]["linear_solver"]
        assert settings["implementation"] == "SciPy's SuperLU on the matrix MFEM assembles"


def test_shipped_benchmark_passes_through_the_cli(
    engine: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from omsys.cli import main
    from omsys.cli.commands import output_schema

    require(engine, "gmsh")  # every engine passes the shipped benchmark (ADR 0010)

    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    output = str(tmp_path / "runs")
    code = main(["verify", str(SQUARE), "--backend", engine, "-o", output, "--json"])
    document = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    assert code == 0 and document["ok"] is True
    assert document["issues"] == []
    result = document["result"]
    assert result["status"] == "passed"
    assert [level["status"] for level in result["levels"]] == ["succeeded"] * 3
    cells = [level["cells"] for level in result["levels"]]
    assert cells == sorted(cells)
    (rule,) = result["rules"]
    assert rule["status"] == "passed"
    assert len(rule["rates"]) == 2
    assert all(abs(rate - 2) <= 0.1 for rate in rule["rates"]), rule
    errors = rule["errors"]
    for i, rate in enumerate(rule["rates"]):  # the reported rate follows from the errors
        h = math.log(cells[i + 1] / cells[i]) / 2
        assert rate == pytest.approx(math.log(errors[i] / errors[i + 1]) / h)
