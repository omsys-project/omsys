"""Tests for the backend contract ``omsys-backend/v1`` with a fake backend (ADR 0051)."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fake_backend import FakeBackend
from pydantic import BaseModel, ValidationError

from omsys.model.case_text import parse_case_text
from omsys.model.errors import Issue
from omsys.model.validation import validate_case, validate_case_text
from omsys.pipeline import interfaces
from omsys.pipeline.interfaces import (
    CONTRACT_STEPS,
    Backend,
    CharacterSupport,
    CheckReport,
    ConvergenceRecord,
    Diagnostics,
    Manifest,
    Mesh,
    Mesher,
    MeshOutcome,
    MeshRegion,
    Message,
    PhysicsSupport,
    Resources,
    ResultWriter,
    RunOutcome,
    SICase,
    SISystem,
    manifest_schema,
)
from omsys.pipeline.internal.coupling import parts
from omsys.pipeline.internal.steps import (
    Alternatives,
    BackendRun,
    cannot_run,
    capable_backends,
    check_capabilities,
    check_mesh,
    current_platform,
    execute,
    preflight,
)

CASES = Path(__file__).parents[1] / "model" / "cases"
VALID = sorted((CASES / "valid").iterdir())


def si_case(name: str = "unit_square.yaml", change: Callable[[Any], None] | None = None) -> SICase:
    data = parse_case_text((CASES / "valid" / name).read_text("utf-8"))
    if change is not None:
        change(data)
    return SICase.from_validation(validate_case(data))


def square_mesh(directory: Path) -> Mesh:
    return Mesh(
        path=directory / "mesh.msh",
        format="msh4",
        dimension=2,
        regions={
            "domain": MeshRegion(kind="domain", tag=1),
            "xmin": MeshRegion(kind="boundary", tag=2),
        },
        nodes=0,
        cells=0,
    )


def run_steps(backend: Backend, case: SICase, mesh: Mesh, directory: Path) -> BackendRun:
    """Run the backend steps in the order ``run_case`` runs them, without limits."""
    checked = preflight(backend, case)
    run = BackendRun(issues=list(checked.issues))
    if checked.ok:
        run.issues += check_mesh(checked.manifest, case, mesh)
    if run.ok_so_far:
        execute(backend, checked, case, mesh, directory, None, run)
    return run


def test_fake_backend_implements_the_contract() -> None:
    backend = FakeBackend()
    assert isinstance(backend, Backend)
    assert all(callable(getattr(backend, step)) for step in CONTRACT_STEPS)


def test_six_steps_in_order(tmp_path: Path) -> None:
    run = run_steps(FakeBackend(), si_case(), square_mesh(tmp_path), tmp_path / "native")
    assert run.ok, run.issues
    assert run.native is not None
    assert run.outcome is not None
    assert run.results is not None
    assert run.diagnostics is not None
    assert {p.name for p in (tmp_path / "native").iterdir()} == {
        "case.json",
        "mesh.json",
        "engine.log",
        "results.vtkhdf",
    }
    # translate wrote the SI case; it reads back as the same message.
    written = (tmp_path / "native" / "case.json").read_text("utf-8")
    assert SICase.from_json(written) == si_case()


def test_failed_run_is_reported_and_stops_before_collect(tmp_path: Path) -> None:
    run = run_steps(FakeBackend(fail=True), si_case(), square_mesh(tmp_path), tmp_path)
    assert not run.ok
    assert [i.code for i in run.issues] == ["backend.run_failed"]
    assert run.results is None
    assert run.diagnostics is not None  # diagnostics are kept for a failed run


def test_capability_check_stops_before_translate(tmp_path: Path) -> None:
    def convection(data: Any) -> None:
        data["physics"]["body"]["boundary_conditions"][0] = {
            "boundary": "xmin",
            "type": "convection",
            "coefficient": 10,
            "ambient": 300,
        }

    run = run_steps(FakeBackend(), si_case(change=convection), square_mesh(tmp_path), tmp_path)
    (issue,) = run.issues
    assert issue.code == "backend.unsupported_boundary_condition"
    assert issue.pointer == "/physics/body/boundary_conditions/0/type"
    assert issue.alternatives == ("temperature", "heat_flux")
    assert run.native is None
    assert list(tmp_path.iterdir()) == []


def manifest(**changes: Any) -> Manifest:
    return FakeBackend().manifest.model_copy(update=changes)


@pytest.mark.parametrize(
    ("changed", "case_change", "expected"),
    [
        ({"contract": "omsys-backend/v0"}, None, [("backend.contract_mismatch", "")]),
        ({"physics": {}}, None, [("backend.unsupported_physics", "/physics/body/type")]),
        (
            {
                "physics": {
                    "heat_transfer": PhysicsSupport(
                        boundary_conditions=["temperature"], analyses=["transient"]
                    )
                }
            },
            None,
            [("backend.unsupported_analysis", "/physics/body")],
        ),
        (
            {},
            lambda d: d.update(resources={"ranks": 4, "gpu": True}),
            [
                ("backend.unsupported_resources", "/resources/ranks"),
                ("backend.unsupported_resources", "/resources/gpu"),
            ],
        ),
        (
            {"parallel": True, "gpu": True},
            lambda d: d.update(resources={"ranks": 4, "gpu": True}),
            [],
        ),
        ({"platforms": ["win-64"]}, None, [("backend.unsupported_platform", "")]),
        (
            {"characters": CharacterSupport(linearity=["nonlinear"], types=["parabolic"])},
            None,
            [
                ("backend.unsupported_character", "/physics/body"),
                ("backend.unsupported_character", "/physics/body"),
            ],
        ),
    ],
)
def test_capability_check(
    monkeypatch: pytest.MonkeyPatch,
    changed: dict[str, Any],
    case_change: Callable[[Any], None] | None,
    expected: list[tuple[str, str]],
) -> None:
    monkeypatch.setattr("omsys.pipeline.internal.steps.current_platform", lambda: "linux-64")
    issues = check_capabilities(manifest(**changed), si_case(change=case_change))
    assert [(i.code, i.pointer) for i in issues] == expected


def test_an_optional_part_of_a_physics_must_be_in_the_manifest() -> None:
    case = si_case("elastic_thermal_expansion.yaml")
    solid = PhysicsSupport(boundary_conditions=["displacement"], analyses=["steady"])
    without = manifest(physics={"linear_elasticity": solid})
    (issue,) = [
        i for i in check_capabilities(without, case) if i.code != "backend.unsupported_platform"
    ]
    assert issue.code == "backend.unsupported_feature"
    assert issue.pointer == "/physics/plate/temperature"
    assert issue.found == "thermal_expansion"

    solid = solid.model_copy(update={"features": ["thermal_expansion"]})
    having = check_capabilities(manifest(physics={"linear_elasticity": solid}), case)
    assert "backend.unsupported_feature" not in {i.code for i in having}


def test_several_domains_must_be_in_the_manifest() -> None:
    def split(data: Any) -> None:
        (block,) = data["physics"].values()
        (material,) = data["materials"]
        del block["region"], block["material"]
        block["materials"] = {"domain": material, "other": material}
        data["regions"] = {"other": {"dim": "domain", "select": {"tags": [2]}}}

    case = si_case(change=split)
    support = PhysicsSupport(
        boundary_conditions=["temperature", "heat_flux", "convection"],
        analyses=["steady", "transient"],
    )

    def found(support: PhysicsSupport) -> list[tuple[str, str | None]]:
        issues = check_capabilities(manifest(physics={"heat_transfer": support}), case)
        return [(i.code, i.found) for i in issues if i.code != "backend.unsupported_platform"]

    assert found(support) == [("backend.unsupported_domains", "2")]
    assert found(support.model_copy(update={"several_domains": True})) == []


@pytest.mark.parametrize(
    ("conductivity", "form"),
    [
        ({"expression": "45 + x", "unit": "W/(m*K)"}, "position"),
        ({"expression": "45 + T", "temperature_unit": "degC"}, "temperature"),
        ({"table": [["0 degC", 45], ["100 degC", 40]]}, "temperature"),
    ],
)
def test_a_property_that_varies_must_be_in_the_manifest(conductivity: Any, form: str) -> None:
    def vary(data: Any) -> None:
        (material,) = data["materials"].values()
        material["conductivity"] = conductivity

    case = si_case(change=vary)
    (name,) = case.case.materials or {}
    assert case.property_form(str(getattr(name, "root", name)), "conductivity") == form
    body = PhysicsSupport(
        boundary_conditions=["temperature", "heat_flux", "convection"],
        analyses=["steady", "transient"],
    )
    both = CharacterSupport(linearity=["linear", "nonlinear"], types=["elliptic", "parabolic"])

    def found(support: PhysicsSupport) -> list[Issue]:
        given = manifest(physics={"heat_transfer": support}, characters=both)
        issues = check_capabilities(given, case)
        return [i for i in issues if i.code != "backend.unsupported_platform"]

    (issue,) = found(body)
    assert (issue.code, issue.found) == ("backend.unsupported_property", form)
    assert issue.pointer.endswith("/conductivity")
    assert found(body.model_copy(update={"properties": ["constant", form]})) == []
    linear = CharacterSupport(linearity=["linear"], types=["elliptic", "parabolic"])
    support = body.model_copy(update={"properties": ["constant", form]})
    codes = {
        i.code
        for i in check_capabilities(
            manifest(physics={"heat_transfer": support}, characters=linear), case
        )
    }
    assert ("backend.unsupported_character" in codes) == (form == "temperature")


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.name)
def test_si_case_round_trips_through_json(path: Path) -> None:
    result = validate_case_text(path.read_text("utf-8"), directory=path.parent)
    if result.kind == "dynamic_system":
        system = SISystem.from_validation(result)
        assert SISystem.from_json(system.to_json()) == system
        with pytest.raises(ValueError, match="field"):
            SICase.from_validation(result)
        return
    case = SICase.from_validation(result)
    assert SICase.from_json(case.to_json()) == case
    # The case inside is the SI form, written as a case file.
    assert case.model_dump(mode="json")["case"] == result.si


def test_si_case_keeps_expression_conversions() -> None:
    case = si_case("expression_forms.yaml")
    conversion = case.expressions["/physics/body/initial_temperature"]
    assert (conversion.dimension, conversion.scale, conversion.offset) == (
        "temperature",
        1.0,
        273.15,
    )


def test_si_case_hash_follows_the_si_values() -> None:
    def in_millimetres(data: Any) -> None:
        data["mesh"]["size"] = "50 mm"

    assert si_case().case_hash == si_case(change=in_millimetres).case_hash  # 50 mm = 0.05 m
    assert si_case().case_hash != si_case(change=lambda d: d["mesh"].update(size=0.1)).case_hash


def test_only_a_valid_case_becomes_an_si_case() -> None:
    result = validate_case_text((CASES / "invalid" / "missing_mesh.yaml").read_text("utf-8"))
    with pytest.raises(ValueError, match="has errors"):
        SICase.from_validation(result)


MESSAGES: list[Message] = [
    Resources(ranks=2, wall_time=60.0),
    MeshOutcome(
        mesh=None,
        issues=[Issue("reference.unknown_region", "/physics/body/region", "no region 'x'")],
    ),
    RunOutcome(exit_code=0, wall_time=1.5, log=Path("/tmp/x.log")),
    Diagnostics(
        converged=True,
        convergence=[ConvergenceRecord(iteration=0, residual=1e-3)],
        timings={"assemble": 0.1},
    ),
    FakeBackend().manifest,
]


@pytest.mark.parametrize("message", MESSAGES, ids=lambda m: type(m).__name__)
def test_messages_round_trip_through_json(message: Message) -> None:
    assert type(message).from_json(message.to_json()) == message


def test_messages_are_frozen_and_strict() -> None:
    resources = Resources()
    with pytest.raises(ValidationError):
        resources.ranks = 2
    with pytest.raises(ValidationError):
        Resources(ranks="2")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Resources.from_json('{"ranks": 1, "threads": 4}')
    with pytest.raises(ValidationError):
        Resources(ranks=0)


def test_every_message_class_is_a_frozen_message() -> None:
    classes = [
        value
        for value in vars(interfaces).values()
        if isinstance(value, type)
        and issubclass(value, BaseModel)
        and value.__module__ == interfaces.__name__
    ]
    assert len(classes) > 15
    for cls in classes:
        assert issubclass(cls, Message)
        assert cls.model_config.get("frozen") is True
        assert cls.model_config.get("extra") == "forbid"


def test_mesher_and_writer_are_protocols() -> None:
    assert not isinstance(FakeBackend(), Mesher)
    assert not isinstance(FakeBackend(), ResultWriter)


def test_every_backend_code_is_produced_by_a_test() -> None:
    # Each code below is asserted in a test above; this keeps the list complete.
    from omsys.model.errors import registered_codes

    tested = {
        "backend.contract_mismatch",
        "backend.unsupported_mesh_format",
        "backend.unsupported_physics",
        "backend.unsupported_boundary_condition",
        "backend.unsupported_analysis",
        "backend.unsupported_feature",
        "backend.unsupported_domains",
        "backend.unsupported_property",
        "backend.unsupported_resources",
        "backend.unsupported_platform",
        "backend.unsupported_character",
        "backend.cannot_run",
        "backend.unsupported_coupling",
        "backend.run_failed",
        "backend.unsupported_kind",  # in tests/test_dynamic_system.py
        # Produced by a backend; asserted in tests/adapters.
        "backend.boundary_not_in_mesh",
        "backend.field_not_on_mesh",
        "backend.net_boundary_flow",
        "backend.outside_table",
        "backend.stress_smoothed",
        "backend.non_finite_value",
        "backend.not_well_posed",
        "backend.start_conflict",
        "backend.step_too_short",
        "backend.checkpoint_mismatch",
        "backend.unsupported_time_stepping",
        "backend.symmetry_not_flat",
        "backend.conflicting_supports",
        "backend.precice_missing",
        "backend.setting_not_used",
        "backend.solver_failed",
        "backend.timed_out",
        "run.directory_not_empty",
        "run.environment_unavailable",
        "run.interrupted",
        "run.unexpected_error",
        "run.missing_result",
        "run.unknown_field",
        "run.dry_run_unsupported",
        "run.not_counted",
        "run.no_backend_accepts",
        "run.retried",
        "run.report_failed",
        "run.backend_for_each_block",
        "run.no_coupled_retry",
        "run.cannot_continue",  # in tests/test_continue.py
        "run.coupling_not_converged",
        "run.other_block_stopped",
        "run.record_unreadable",
        "runner.timeout",
        "runner.no_response",
        "runner.step_raised",
        "limits.ranks_exceeded",
        "limits.wall_time_exceeded",
        "limits.disk_exceeded",
        "limits.too_many_jobs",
        "config.invalid_toml",
        "config.invalid_value",
        "config.unknown_key",
    }
    import omsys.pipeline.internal.limits
    import omsys.pipeline.internal.run
    import omsys.pipeline.internal.selection  # noqa: F401  (register their codes)

    pipeline_areas = ("backend.", "run.", "runner.", "limits.", "config.")
    assert {c.code for c in registered_codes() if c.code.startswith(pipeline_areas)} == tested


def test_mesh_format_is_checked_before_translate(tmp_path: Path) -> None:
    mesh = square_mesh(tmp_path).model_copy(update={"format": "xdmf"})
    run = run_steps(FakeBackend(), si_case(), mesh, tmp_path / "native")
    assert [(i.code, i.pointer, i.alternatives) for i in run.issues] == [
        ("backend.unsupported_mesh_format", "/mesh", ("msh4",))
    ]
    assert run.native is None


def test_capable_backends_and_the_refusal_naming_them() -> None:
    case = si_case(change=lambda d: d.update(resources={"ranks": 2}))
    manifests = {"serial": manifest(), "parallel": manifest(parallel=True)}
    assert capable_backends(manifests, case) == ["parallel"]
    issue = cannot_run("serial", ["parallel"])
    assert (issue.code, issue.alternatives, issue.fix) == (
        "backend.cannot_run",
        ("parallel",),
        "choose the backend `parallel`",
    )
    nobody = cannot_run("serial", [])
    assert nobody.alternatives == () and "no other installed backend" in nobody.message
    deadlines: list[float | None] = []

    def others(deadline: float | None) -> dict[str, Manifest]:
        deadlines.append(deadline)
        return manifests

    checked = preflight(
        FakeBackend(), case, alternatives=Alternatives("serial", others), deadline=12.5
    )
    assert deadlines == [12.5]
    assert checked.issues[-1].found == "serial"
    assert [i.code for i in checked.issues] == [
        "backend.unsupported_resources",
        "backend.cannot_run",
    ]

    def unexpected(deadline: float | None) -> dict[str, Manifest]:
        raise AssertionError("other backends are asked only when the backend refuses")

    assert preflight(FakeBackend(), si_case(), alternatives=Alternatives("fake", unexpected)).ok


def test_heat_only_backend_rejects_elasticity() -> None:
    issues = check_capabilities(manifest(), si_case("elastic_plate.yaml"))
    assert [(i.code, i.pointer, i.alternatives) for i in issues] == [
        ("backend.unsupported_physics", "/physics/plate/type", ("heat_transfer",))
    ]


def _without_plane(data: Any) -> None:
    # A .geo file: the dimension is known only once meshed, so validation cannot check it.
    data["geometry"] = {"file": "plate.geo"}
    del data["physics"]["plate"]["plane"]


@pytest.mark.parametrize(
    ("change", "dimension", "expected"),
    [
        (_without_plane, 2, [("model.plane_required", "/physics/plate")]),
        (lambda d: d.update(geometry={"file": "plate.geo"}), 2, []),
        (
            lambda d: d.update(geometry={"file": "plate.geo"}),
            3,
            [("model.plane_not_allowed", "/physics/plate/plane")],
        ),
    ],
)
def test_case_is_checked_against_the_mesh_dimension(
    tmp_path: Path, change: Callable[[Any], None], dimension: int, expected: list[tuple[str, str]]
) -> None:
    mesh = square_mesh(tmp_path).model_copy(update={"dimension": dimension})
    issues = check_mesh(manifest(), si_case("elastic_plate.yaml", change), mesh)
    assert [(i.code, i.pointer) for i in issues] == expected


def test_issues_in_messages_are_written_as_in_the_output_schema() -> None:
    issue = Issue(
        "reference.unknown_region",
        "/physics/body/region",
        "no region 'x'",
        alternatives=("domain",),
    )
    report = CheckReport(issues=[issue])
    assert json.loads(report.to_json()) == {"issues": [issue.to_dict()]}
    assert CheckReport.from_json(report.to_json()) == report
    assert not report.ok


def test_backend_codes_need_not_be_registered_in_omsys() -> None:
    text = json.dumps(
        {"issues": [{"code": "mybackend.odd", "severity": "error", "pointer": "", "message": "m"}]}
    )
    report = CheckReport.from_json(text)
    assert [(i.code, i.severity) for i in report.issues] == [("mybackend.odd", "error")]
    assert not report.ok


def test_manifest_json_schema_is_valid() -> None:
    from jsonschema import Draft202012Validator

    schema = manifest_schema()
    assert schema["$id"] == interfaces.MANIFEST_SCHEMA_ID
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(json.loads(FakeBackend().manifest.to_json()))
    without_platforms = json.loads(FakeBackend().manifest.to_json()) | {"platforms": []}
    assert not Draft202012Validator(schema).is_valid(without_platforms)


def test_catalog_characters_are_ones_a_manifest_can_list() -> None:
    from typing import get_args

    from omsys.model.catalog import CATALOG_KEY, catalog_entries

    for entry in catalog_entries().values():
        for character in entry[CATALOG_KEY]["character"].values():
            assert character["linearity"] in get_args(interfaces.Linearity)
            assert character["type"] in get_args(interfaces.EquationType)


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("linux", "x86_64", "linux-64"),
        ("linux", "aarch64", "linux-aarch64"),
        ("linux", "arm64", "linux-aarch64"),
        ("darwin", "arm64", "osx-arm64"),
        ("darwin", "x86_64", "osx-64"),
        ("win32", "AMD64", "win-64"),
    ],
)
def test_current_platform(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str, expected: str
) -> None:
    monkeypatch.setattr("sys.platform", system)
    monkeypatch.setattr("platform.machine", lambda: machine)
    monkeypatch.setattr("omsys.pipeline.internal.steps._translated", lambda: False)
    assert current_platform() == expected


def test_non_finite_residual_round_trips_as_none() -> None:
    diagnostics = Diagnostics(convergence=[ConvergenceRecord(iteration=3, residual=None)])
    assert Diagnostics.from_json(diagnostics.to_json()) == diagnostics


def test_a_backend_that_cannot_couple_refuses_a_coupled_case() -> None:
    for case in parts(si_case("coupled_plates.yaml")).values():
        issues = check_capabilities(manifest(), case)
        assert ("backend.unsupported_coupling", "/coupling/contact") in [
            (i.code, i.pointer) for i in issues
        ]
