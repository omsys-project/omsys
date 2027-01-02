"""Tests for the classes generated from the schema (ADR 0005).

That the generated module is up to date is checked by ``pixi run codegen-check``
(also a CI step). These tests check that the classes agree with the schema on the
example case files.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from omsys.model.case_text import parse_case_text
from omsys.model.generated.omsys_v0_1 import CaseFile

CASES = Path(__file__).parent / "cases"
VALID = [  # the cases of the kind `field`; others have a schema of their own
    p for p in sorted((CASES / "valid").iterdir()) if "dynamic_system" not in p.read_text("utf-8")
]
INVALID = sorted((CASES / "invalid").iterdir())

KNOWN_GAPS = {
    # JSON Schema `uniqueItems` has no counterpart in the generated classes.
    "region_duplicate_tags.yaml",
    # Optional keys without a default accept null in the classes and mean "not given".
    "geometry_null.yaml",
    "physics_source_blank.yaml",
    # `minProperties` (at least one displacement component) is not checked by the classes.
    "elastic_displacement_without_component.yaml",
    # Either `region` and `material` or `materials` (`if`/`then`) is not in the classes.
    "physics_without_material.yaml",
}
"""Invalid examples the generated classes accept. The JSON Schema rejects them, and
case files are validated against the schema, so these are gaps in the classes only.
The test fails if this set changes, so a new gap is never silent."""


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.name)
def test_valid_example_parses_and_round_trips(path: Path) -> None:
    data = parse_case_text(path.read_text("utf-8"))
    case = CaseFile.model_validate(data)
    assert case.model_dump(mode="json", by_alias=True, exclude_unset=True) == data


def test_invalid_examples_are_rejected_except_known_gaps() -> None:
    accepted = set()
    for path in INVALID:
        try:
            CaseFile.model_validate(parse_case_text(path.read_text("utf-8")))
        except ValidationError:
            continue
        accepted.add(path.name)
    assert accepted == KNOWN_GAPS


def test_known_gaps_are_existing_examples() -> None:
    assert {p.name for p in INVALID} >= KNOWN_GAPS


def test_bare_strings_are_not_coerced_to_numbers_or_booleans() -> None:
    base = parse_case_text((CASES / "valid" / "unit_square.yaml").read_text("utf-8"))
    with pytest.raises(ValidationError):
        CaseFile.model_validate({**base, "resources": {"gpu": "yes"}})
    with pytest.raises(ValidationError):
        CaseFile.model_validate({**base, "resources": {"ranks": "2"}})
    mesh = {**base["mesh"], "size": "0.05"}
    with pytest.raises(ValidationError):
        CaseFile.model_validate({**base, "mesh": mesh})


def test_python_construction_matches_yaml() -> None:
    from_yaml = CaseFile.model_validate(
        parse_case_text((CASES / "valid" / "minimal.json").read_text("utf-8"))
    )
    built = CaseFile.model_validate(
        {
            "schema": "omsys/v0.1",
            "problem": {"kind": "field"},
            "geometry": {"shape": "rectangle", "min": [0, 0], "max": [2, 1]},
            "mesh": {"generator": "gmsh", "size": "0.1 m"},
            "materials": {"steel": {"conductivity": 45}},
            "physics": {"body": {"type": "heat_transfer", "region": "domain", "material": "steel"}},
        }
    )
    assert built == from_yaml
