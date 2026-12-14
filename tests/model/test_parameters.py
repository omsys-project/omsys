"""Parameters and ``${name}`` placeholders (ADR 0063)."""

import json
from pathlib import Path

from omsys.model.validation import ValidationResult, validate_case_text
from omsys.pipeline.interfaces import SICase

VALID = Path(__file__).parent / "cases" / "valid"
REJECTED = Path(__file__).parent / "cases" / "rejected"


def validate(path: Path) -> ValidationResult:
    return validate_case_text(path.read_text("utf-8"))


def test_a_parameterised_case_equals_its_literal_twin() -> None:
    literal = validate(VALID / "transient_plate.yaml")
    parameterised = validate(VALID / "parameters.yaml")
    assert literal.issues == [] and parameterised.issues == []
    assert parameterised.si == literal.si
    assert "parameters" not in parameterised.si and "parameters" not in parameterised.data
    assert [c.pointer for c in parameterised.conversions] == [
        c.pointer for c in literal.conversions
    ]
    hashes = [
        SICase.from_validation(r, source_directory=VALID).case_hash
        for r in (literal, parameterised)
    ]
    assert hashes[0] == hashes[1]  # the hash is of the case solved, not of its text


def test_no_placeholder_reaches_the_resolved_case() -> None:
    result = validate(VALID / "parameters.yaml")
    assert "${" not in json.dumps(result.data)
    assert "${" not in json.dumps(result.si)
    assert not any("${" in str(c.original) for c in result.conversions)
    assert result.parameters["dt"] == "5 s"  # as written, for the record
    assert result.data["mesh"]["size"] == "5 mm"  # the parameter's value, with its type
    assert result.data["solver"]["time"]["end"] == 600


def test_an_undefined_name_lists_the_defined_ones() -> None:
    issues = validate(REJECTED / "parameter_undefined.yaml").issues
    undefined = next(i for i in issues if i.code == "parameter.undefined")
    assert undefined.found == "h"
    assert undefined.alternatives == ("size",)


def test_an_error_at_a_substituted_value_names_the_parameter() -> None:
    (issue,) = validate(REJECTED / "parameter_wrong_dimension.yaml").issues
    assert issue.code == "units.wrong_dimension"
    assert "(from parameter 't')" in issue.message


def test_an_unquoted_placeholder_in_flow_style_says_to_quote_it() -> None:
    (issue,) = validate(REJECTED / "parameter_unquoted_in_flow.yaml").issues
    assert issue.code == "parameter.misplaced"
    assert issue.fix == 'quote it: "${name}"'


def test_a_parameter_used_twice_is_used() -> None:
    result = validate(VALID / "parameters.yaml")
    assert result.data["geometry"]["max"] == ["10 cm", "10 cm"]
    assert not any(i.code == "parameter.unused" for i in result.issues)
