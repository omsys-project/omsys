"""Tests for validation with stable error codes and JSON pointers (ADR 0050).

Each case in ``cases/invalid`` (fails the schema) and ``cases/rejected`` (passes
the schema, fails a later check) lists every issue it must produce:

    # issue: <code> "<JSON pointer>"
    # line: <line>        (optional, for errors found while reading the file)
"""

import shlex
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

from omsys.model.case_text import parse_case_text
from omsys.model.errors import ErrorCode, Issue, register, registered_codes
from omsys.model.validation import ValidationResult, validate_case, validate_case_text

CASES = Path(__file__).parent / "cases"
VALID = sorted((CASES / "valid").iterdir())
FAILING = sorted((CASES / "invalid").iterdir()) + sorted((CASES / "rejected").iterdir())
WARNING = sorted((CASES / "warnings").iterdir())
"""Valid cases that produce warnings: each lists them as ``# issue:`` lines."""

MODEL_AREAS = {
    "file",
    "schema",
    "model",
    "reference",
    "material",
    "units",
    "coupling",
    "expression",
    "parameter",
    "weak_form",
    "system",
}
"""Areas of the codes the model layer registers; outer layers test their own codes."""

FALLBACK_CODES = {"schema.no_matching_form"}
"""Codes for problems the specific checks do not recognise. No example may produce them:
each would mean an error without a specific code."""


def header(path: Path) -> tuple[Counter[tuple[str, str]], int | None]:
    expected: Counter[tuple[str, str]] = Counter()
    line = None
    for text in path.read_text("utf-8").splitlines():
        if not text.startswith("# "):
            break
        key, _, value = text[2:].partition(": ")
        if key == "issue":
            code, pointer = shlex.split(value)
            expected[(code, pointer)] += 1
        elif key == "line":
            line = int(value)
    return expected, line


def resolve(data: Any, pointer: str) -> Any:
    node = data
    for part in pointer.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


def run(path: Path, strict: bool = False) -> ValidationResult:
    return validate_case_text(path.read_text("utf-8"), strict=strict, directory=path.parent)


@pytest.mark.parametrize("path", FAILING, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_failing_case_reports_exactly_its_issues(path: Path) -> None:
    expected, line = header(path)
    assert expected, f"{path.name} lists no expected issues"
    result = run(path)
    found = Counter((issue.code, issue.pointer) for issue in result.issues)
    assert found == expected
    assert not result.ok
    assert result.si is None
    if line is not None:
        assert [issue.line for issue in result.issues] == [line]


@pytest.mark.parametrize("path", FAILING, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_pointer_resolves_in_the_file(path: Path) -> None:
    result = run(path)
    try:
        written = parse_case_text(path.read_text("utf-8"))  # the case as written
    except yaml.YAMLError:
        written = None
    for issue in result.issues:
        assert issue.pointer == "" or issue.pointer.startswith("/")
        if isinstance(written, dict):
            try:
                resolve(written, issue.pointer)
            except (KeyError, IndexError, TypeError):
                # An unknown or misnamed key points at the key itself; its parent must exist.
                assert issue.code in {"schema.unknown_key", "schema.invalid_name"}, issue
                parent = issue.pointer.rsplit("/", 1)[0]
                resolve(written, parent)


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.name)
def test_valid_case_has_no_issues(path: Path) -> None:
    result = run(path)
    assert result.issues == []
    assert result.ok
    assert result.si is not None


def test_every_registered_code_is_produced_by_a_test_case() -> None:
    produced: set[str] = set()
    for path in FAILING:
        produced |= {issue.code for issue in run(path).issues}
    for path in VALID + WARNING:
        produced |= {issue.code for issue in run(path, strict=True).issues}
    assert not produced & FALLBACK_CODES
    model_codes = {c.code for c in registered_codes() if c.code.split(".")[0] in MODEL_AREAS}
    model_codes.add("mesh.empty_shape")  # the one code of the mesh area found before meshing
    assert model_codes - FALLBACK_CODES == produced


def test_issues_carry_fixes_and_alternatives() -> None:
    (issue,) = run(CASES / "rejected" / "unknown_boundary.yaml").issues
    assert issue.alternatives[0] == "xmin"
    assert issue.fix == "did you mean `xmin`?"
    (issue,) = run(CASES / "invalid" / "unknown_top_level_key.yaml").issues
    assert issue.found == "not_a_section"
    (issue,) = run(CASES / "invalid" / "geometry_unknown_shape.yaml").issues
    assert issue.alternatives == ("rectangle", "disk", "box", "cylinder")
    (issue,) = run(CASES / "rejected" / "material_property_typo.yaml").issues
    assert (issue.expected, issue.fix) == ("conductivity", "rename `conductivty` to `conductivity`")
    (issue,) = run(CASES / "invalid" / "wrong_schema_version.yaml").issues
    assert issue.alternatives == ("omsys/v0.1",)


def test_strict_mode_adds_warnings_only() -> None:
    result = run(CASES / "valid" / "unit_square.yaml", strict=True)
    assert result.ok
    assert result.issues
    assert {(i.code, i.severity) for i in result.issues} == {("units.bare_number", "warning")}


def test_region_names_from_files_are_not_checked_here() -> None:
    # Physical groups in a .geo or mesh file are only known once Gmsh reads it.
    case = parse_case_text((CASES / "valid" / "unit_square.yaml").read_text("utf-8"))
    case["geometry"] = {"file": "part.geo"}
    case["physics"]["body"]["boundary_conditions"][0]["boundary"] = "inlet"
    assert validate_case(case).issues == []
    # Names the file cannot change are still checked: `domain` is not a built-in name
    # here, but `regions` defines `inlet` as a domain region.
    case["regions"] = {"inlet": {"dim": "domain", "select": {"physical_group": "inlet"}}}
    codes = [i.code for i in validate_case(case).issues]
    assert codes == ["reference.wrong_region_kind"]


def test_issues_are_sorted_errors_first() -> None:
    result = run(CASES / "rejected" / "several_problems.yaml")
    pointers = [i.pointer for i in result.issues]
    assert pointers == sorted(pointers)


def test_unregistered_code_is_refused() -> None:
    with pytest.raises(KeyError):
        Issue("schema.not_a_code", "", "x")


def test_unregistered_code_with_its_severity_is_accepted() -> None:
    # A backend's own codes are registered in its environment, not in omsys's process.
    issue = Issue("thirdparty.some_problem", "", "x", severity="warning")
    assert issue.severity == "warning"
    with pytest.raises(ValueError, match=r"area\.name"):
        Issue("NotDotted", "", "x", severity="error")
    with pytest.raises(ValueError, match="severity"):
        Issue("thirdparty.some_problem", "", "x", severity="fatal")  # type: ignore[arg-type]


def test_register_checks_codes() -> None:
    with pytest.raises(ValueError, match=r"area\.name"):
        register(ErrorCode("NotDotted", "error", "x", "y"))
    existing = registered_codes()[0]
    with pytest.raises(ValueError, match="already registered"):
        register(ErrorCode(existing.code, "warning", "other", "other"))
    register(existing)  # registering the same code again is allowed


def test_issue_to_dict_leaves_out_empty_fields() -> None:
    issue = Issue("schema.missing_key", "/mesh", "missing key 'size'", expected="size")
    assert issue.to_dict() == {
        "code": "schema.missing_key",
        "severity": "error",
        "pointer": "/mesh",
        "message": "missing key 'size'",
        "expected": "size",
    }


@pytest.mark.parametrize(
    ("name", "expected", "alternatives"),
    [
        ("bc_without_type", "type", ("temperature", "heat_flux", "convection")),
        ("geometry_without_shape", "shape", ("rectangle", "disk", "box", "cylinder")),
        ("source_value_without_unit", "unit", ()),
        ("expression_without_formula", "expression or value", ("expression", "value")),
    ],
)
def test_missing_key_names_the_key_that_decides_the_form(
    name: str, expected: str, alternatives: tuple[str, ...]
) -> None:
    (issue,) = run(CASES / "invalid" / f"{name}.yaml").issues
    assert (issue.code, issue.expected, issue.alternatives) == (
        "schema.missing_key",
        expected,
        alternatives,
    )


def test_alias_expansion_is_refused_before_it_happens() -> None:
    # Nine levels of nine aliases would expand to 9^9 items.
    levels = ['a: &a ["x","x","x","x","x","x","x","x","x"]']
    for i in range(1, 9):
        prev, cur = chr(ord("a") + i - 1), chr(ord("a") + i)
        levels.append(f"{cur}: &{cur} [" + ",".join([f"*{prev}"] * 9) + "]")
    text = "\n".join(levels) + "\nschema: omsys/v0.1\n"
    (issue,) = validate_case_text(text).issues
    assert issue.code == "file.alias_not_allowed"


@pytest.mark.parametrize("path", WARNING, ids=lambda p: p.name)
def test_warning_case_reports_exactly_its_warnings(path: Path) -> None:
    expected, _ = header(path)
    result = run(path)
    assert Counter((i.code, i.pointer) for i in result.issues) == expected
    assert all(i.severity == "warning" for i in result.issues)
    assert result.ok
    assert result.si is not None


def test_conditions_that_fix_one_quantity_twice_are_refused() -> None:
    text = """
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 0.5}
materials: {steel: {youngs_modulus: 200 GPa, poisson_ratio: 0.3}}
physics:
  plate:
    type: linear_elasticity
    region: domain
    material: steel
    plane: stress
    boundary_conditions:
      - {boundary: xmin, type: displacement, x: 0 m}
      - {boundary: xmin, type: displacement, y: 0 m}
      - {boundary: xmin, type: traction, value: {y: 1 MPa}}
      - {boundary: xmax, type: displacement, x: 0 m}
"""
    assert validate_case_text(text).ok  # x, then y, and a load: nothing is fixed twice
    twice = text.replace("xmin, type: displacement, y: 0 m", "xmin, type: displacement, x: 1 mm")
    (issue,) = validate_case_text(twice).issues
    assert (issue.code, issue.pointer, issue.found) == (
        "model.conflicting_conditions",
        "/physics/plate/boundary_conditions/1",
        "xmin",
    )


def test_a_face_may_be_covered_by_a_region_of_another_name() -> None:
    """Only the mesh tells what a named region covers, so validation does not guess."""
    data = parse_case_text((CASES / "valid" / "lid_driven_cavity.yaml").read_text("utf-8"))
    data["regions"] = {
        "lid": {"dim": "boundary", "select": {"plane": {"point": [0, 1], "normal": [0, 1]}}}
    }
    data["physics"]["cavity"]["boundary_conditions"][3]["boundary"] = "lid"
    assert validate_case(data).issues == []


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        # A boundary has one condition on the flow, whatever its type, and one on the heat.
        ("{boundary: ymin, type: slip}", [("model.conflicting_conditions", "ymin")]),
        (
            "{boundary: ymin, type: temperature, value: 300 K}",
            [("model.conflicting_conditions", "ymin")],
        ),
        ("{boundary: ymax, type: temperature, value: 300 K}", []),
    ],
)
def test_a_thermal_flow_has_one_condition_of_each_kind_on_a_boundary(
    extra: str, expected: list[tuple[str, str]]
) -> None:
    data = parse_case_text((CASES / "valid" / "heated_channel.yaml").read_text("utf-8"))
    data["physics"]["flow"]["boundary_conditions"] += parse_case_text(f"c: [{extra}]")["c"]
    assert [(i.code, i.found) for i in validate_case(data).issues] == expected


def test_a_condition_on_the_heat_does_not_close_a_flow() -> None:
    data = parse_case_text((CASES / "valid" / "heated_channel.yaml").read_text("utf-8"))
    conditions = data["physics"]["flow"]["boundary_conditions"]
    conditions[:] = [c for c in conditions if (c["boundary"], c["type"]) != ("ymin", "velocity")]
    (issue,) = validate_case(data).issues
    assert issue.code == "model.boundary_without_condition"
    assert "ymin" in issue.message


def test_a_thermal_flow_is_transient() -> None:
    data = parse_case_text((CASES / "valid" / "heated_channel.yaml").read_text("utf-8"))
    del data["solver"]
    assert [i.code for i in validate_case(data).issues] == ["model.unsupported_analysis"]
