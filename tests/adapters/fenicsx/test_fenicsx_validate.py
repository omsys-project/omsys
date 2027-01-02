"""The FEniCSx backend's own checks; they need no engine (ADR 0057)."""

from pathlib import Path

import pytest

from omsys.adapters.fenicsx.backend import FenicsxBackend, build_problem
from omsys.model.case_text import parse_case_text
from omsys.model.validation import validate_case
from omsys.pipeline.interfaces import Mesh, MeshRegion, SICase, SolverChoices

BASE = """
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 0.25}
materials: {steel: {conductivity: 45, density: 7850, specific_heat: 460}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
    initial_temperature: {expression: "20 + x", unit: degC}
    boundary_conditions:
"""


def case(conditions: str, solver: str = "") -> SICase:
    result = validate_case(parse_case_text(BASE + conditions + "\n" + solver))
    assert result.ok, result.issues
    return SICase.from_validation(result)


def codes(si: SICase) -> list[tuple[str, str]]:
    return [(i.code, i.pointer) for i in FenicsxBackend().validate(si).issues]


TEMPERATURE = "      - {boundary: xmin, type: temperature, value: 300 K}"
FLUX = "      - {boundary: xmin, type: heat_flux, value: 10 W/m^2}"


def test_a_well_posed_case_has_no_issues() -> None:
    assert codes(case(TEMPERATURE)) == []


def test_steady_run_with_heat_flux_only_is_rejected() -> None:
    assert codes(case(FLUX)) == [("backend.not_well_posed", "/physics/body/boundary_conditions")]
    assert codes(case(FLUX, "solver: {time: {end: 1 s, step: 1 s}}")) == []


def coupled_part(scheme: str, file: str = "strong_slabs", block: str = "a") -> SICase:
    from omsys.pipeline.internal.coupling import parts

    path = Path(__file__).parents[3] / "benchmarks" / "coupled" / f"{file}.case.yaml"
    data = parse_case_text(path.read_text("utf-8"))
    data["solver"]["time"]["scheme"] = scheme
    result = validate_case(data, directory=path.parent)
    assert result.ok, result.issues
    return parts(SICase.from_validation(result))[block]


@pytest.mark.parametrize("solid", [("strong_slabs", "a"), ("elastic_flag", "flag")])
@pytest.mark.parametrize("scheme", ["implicit_euler", "bdf2", "crank_nicolson"])
def test_a_coupled_block_needs_precice_and_a_scheme_it_can_couple(
    scheme: str, solid: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = [("backend.unsupported_coupling", "/solver/time/scheme")]
    expected = refused if scheme == "crank_nicolson" else []
    monkeypatch.setattr("importlib.util.find_spec", lambda name: name)
    assert codes(coupled_part(scheme, *solid)) == expected
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    assert codes(coupled_part(scheme, *solid)) == [
        *expected,
        ("backend.precice_missing", "/coupling/contact"),
    ]


def test_unknown_backend_option_is_rejected() -> None:
    solver = "solver: {backend_options: {fenicsx: {petsc: {}, petsc_options: {ksp_type: cg}}}}"
    assert codes(case(TEMPERATURE, solver)) == [
        ("fenicsx.unknown_option", "/solver/backend_options/fenicsx/petsc")
    ]


def test_nonlinear_settings_are_reported_as_unused() -> None:
    report = FenicsxBackend().validate(
        case(TEMPERATURE, "solver: {nonlinear: {max_iterations: 5}}")
    )
    assert [(i.code, i.severity) for i in report.issues] == [
        ("backend.setting_not_used", "warning")
    ]
    assert report.ok


def test_problem_holds_si_values_trees_and_solver_choice(tmp_path: Path) -> None:
    solver = (
        "solver:\n  time: {end: 1 min, step: 1 s, scheme: crank_nicolson}\n"
        "  backend_options: {fenicsx: {petsc_options: {ksp_type: gmres}}}"
    )
    si = case(TEMPERATURE, solver)
    mesh = Mesh(
        path=tmp_path / "m.msh",
        format="msh4",
        dimension=2,
        regions={
            "domain": MeshRegion(kind="domain", tag=1),
            "xmin": MeshRegion(kind="boundary", tag=2),
        },
        nodes=4,
        cells=2,
    )
    problem = build_problem(si, mesh)
    assert problem.conditions[0].value == 300.0
    assert problem.conditions[0].tag == 2
    assert problem.conditions[0].pointer == "/physics/body/boundary_conditions/0"
    assert problem.physics == "/physics/body"
    assert problem.time is not None and problem.time.end == 60.0
    assert problem.time.scheme == "crank_nicolson"
    initial = problem.blocks[0].initial_temperature
    assert not isinstance(initial, float) and initial is not None
    assert (initial.scale, initial.offset) == (1.0, 273.15)
    assert problem.linear.method == "direct" and problem.linear.chosen_by == "default"
    assert problem.petsc_options == {"ksp_type": "gmres"}


def test_petsc_options_that_write_files_or_load_code_are_refused() -> None:
    options = (
        '{ksp_type: gmres, pc_hypre_boomeramg_strong_threshold: 0.5, ksp_view: ":/tmp/x", '
        'pc_type: python, options_file: x, ksp_rtol: "1e-8 -ksp_view"}'
    )
    solver = f"solver: {{backend_options: {{fenicsx: {{petsc_options: {options}}}}}}}"
    found = codes(case(TEMPERATURE, solver))
    base = "/solver/backend_options/fenicsx/petsc_options"
    assert sorted(found) == [
        ("fenicsx.option_not_allowed", f"{base}/{name}")
        for name in ("ksp_rtol", "ksp_view", "options_file", "pc_type")
    ]


ELASTIC = """
schema: omsys/v0.1
problem: {{kind: field}}
geometry: {geometry}
mesh: {{generator: gmsh, size: 0.5}}
materials: {{steel: {{youngs_modulus: 200 GPa, poisson_ratio: 0.25}}}}
physics:
  body:
    type: linear_elasticity
    region: domain
    material: steel
    {plane}
    boundary_conditions:
      - {{boundary: xmin, type: displacement, x: 0 m, y: 0 m}}
"""


def test_an_elastic_body_free_along_an_axis_is_rejected_before_meshing() -> None:
    def found(geometry: str, plane: str) -> list[str | None]:
        result = validate_case(parse_case_text(ELASTIC.format(geometry=geometry, plane=plane)))
        assert result.ok, result.issues
        issues = FenicsxBackend().validate(SICase.from_validation(result)).issues
        assert {i.code for i in issues} <= {"backend.not_well_posed"}
        return [i.found for i in issues]

    assert found("{shape: box, min: [0, 0, 0], max: [1, 1, 1]}", "") == ["z"]
    assert found("{shape: rectangle, min: [0, 0], max: [1, 1]}", "plane: stress") == []


def test_omsys_choices_fill_what_the_case_leaves_out(tmp_path: Path) -> None:
    """ADR 0080: a choice applies only where the case says nothing, and says who chose it."""
    mesh = Mesh(
        path=tmp_path / "m.msh",
        format="msh4",
        dimension=2,
        regions={
            "domain": MeshRegion(kind="domain", tag=1),
            "xmin": MeshRegion(kind="boundary", tag=2),
        },
        nodes=4,
        cells=2,
    )
    retry = SolverChoices(
        linear_method="iterative", time_scheme="implicit_euler", chosen_by="retry", reason="r"
    )
    transient = "solver: {time: {end: 1 min, step: 1 s}}"
    left_out = case(TEMPERATURE, transient).model_copy(update={"choices": retry})
    problem = build_problem(left_out, mesh)
    assert (problem.linear.method, problem.linear.chosen_by) == ("iterative", "retry")
    assert problem.linear.preconditioner == "amg"  # the backend's own
    assert problem.time is not None
    assert (problem.time.scheme, problem.time.chosen_by) == ("implicit_euler", "retry")
    given = "solver: {time: {end: 1 min, step: 1 s, scheme: bdf2}, linear: {method: direct}}"
    problem = build_problem(case(TEMPERATURE, given).model_copy(update={"choices": retry}), mesh)
    assert (problem.linear.method, problem.linear.chosen_by) == ("direct", "case")
    assert problem.time is not None
    assert (problem.time.scheme, problem.time.chosen_by) == ("bdf2", "case")
