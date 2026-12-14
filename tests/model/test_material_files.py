"""Materials read from files by ``$ref`` (ADR 0023, ADR 0064)."""

import hashlib
import json
from pathlib import Path

from omsys.model.validation import ValidationResult, validate_case_text
from omsys.pipeline.interfaces import SICase

CASES = Path(__file__).parent / "cases"
VALID = CASES / "valid"
MATERIALS = CASES / "materials"


def validate(path: Path) -> ValidationResult:
    return validate_case_text(path.read_text("utf-8"), directory=path.parent)


def with_material(material: str) -> str:
    text = (VALID / "unit_square.yaml").read_text("utf-8")
    inline = "materials:\n  steel:\n    conductivity: 45 W/(m*K)\n"
    assert inline in text
    return text.replace(inline, f"materials:\n  steel: {material}\n")


def test_a_material_file_gives_the_inline_case() -> None:
    from_file, inline = validate(VALID / "material_file.yaml"), validate(VALID / "unit_square.yaml")
    assert from_file.ok and inline.ok
    assert from_file.si == inline.si
    hashes = [SICase.from_validation(r).case_hash for r in (from_file, inline)]
    assert hashes[0] == hashes[1]
    assert "$ref" not in json.dumps(from_file.si)


def test_the_files_read_are_listed_with_their_digests() -> None:
    (read,) = validate(VALID / "material_file.yaml").material_files
    assert (read.name, read.pointer, read.file) == (
        "steel",
        "/materials/steel/$ref",
        "../materials/steel.yaml",
    )
    assert read.sha256 == hashlib.sha256((MATERIALS / "steel.yaml").read_bytes()).hexdigest()


def test_a_json_material_file() -> None:
    result = validate_case_text(with_material("{ $ref: steel.json }"), directory=MATERIALS)
    assert result.ok, result.issues
    assert result.data["materials"]["steel"] == {"conductivity": "45 W/(m*K)"}


def test_an_absolute_path() -> None:
    path = (MATERIALS / "steel.yaml").resolve()
    result = validate_case_text(with_material(f"{{ $ref: {path} }}"))
    assert result.ok, result.issues


def test_text_without_a_folder_cannot_find_a_relative_file() -> None:
    (issue,) = validate_case_text(with_material("{ $ref: steel.yaml }")).issues
    assert (issue.code, issue.pointer) == ("material.file_not_found", "/materials/steel/$ref")
    assert "no folder" in issue.message


def test_a_two_file_loop_is_refused(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text("$ref: b.yaml\n", encoding="utf-8")
    (tmp_path / "b.yaml").write_text("$ref: a.yaml\n", encoding="utf-8")
    (issue,) = validate_case_text(with_material("{ $ref: a.yaml }"), directory=tmp_path).issues
    assert (issue.code, issue.pointer) == ("material.invalid_file", "/materials/steel/$ref")
    assert "refers to another file" in issue.message


def test_a_folder_is_not_a_file(tmp_path: Path) -> None:
    (tmp_path / "steel.yaml").mkdir()
    (issue,) = validate_case_text(with_material("{ $ref: steel.yaml }"), directory=tmp_path).issues
    assert issue.code == "material.file_not_found"


def test_a_property_issue_names_the_file_and_the_property() -> None:
    (issue,) = validate(CASES / "rejected" / "material_file_wrong_dimension.yaml").issues
    assert issue.pointer == "/materials/steel/$ref"
    assert "at /conductivity in the material file ../materials/wrong_dimension.yaml" in (
        issue.message
    )


def test_a_placeholder_cannot_name_the_file() -> None:
    text = with_material('{ $ref: "${file}" }').replace(
        "schema: omsys/v0.1\n", "schema: omsys/v0.1\nparameters: {file: steel.yaml}\n"
    )
    codes = {i.code for i in validate_case_text(text, directory=MATERIALS).issues}
    assert "parameter.misplaced" in codes


def test_a_placeholder_in_the_case_still_sets_other_values() -> None:
    text = with_material("{ $ref: steel.yaml }").replace(
        "schema: omsys/v0.1\n", "schema: omsys/v0.1\nparameters: {h: 0.05}\n"
    )
    text = text.replace("  size: 0.05\n", '  size: "${h}"\n')
    result = validate_case_text(text, directory=MATERIALS)
    assert result.ok, result.issues


def test_a_file_may_hold_properties_the_case_does_not_use() -> None:
    text = with_material("{ $ref: steel_full.yaml }")
    result = validate_case_text(text, directory=MATERIALS, strict=True)
    assert [i.code for i in result.issues if i.code != "units.bare_number"] == []
    assert result.ok
