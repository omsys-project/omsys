"""Tests for the published case-file schema omsys/v0.1 (ADR 0046).

Every file in ``cases/valid`` must validate. Every file in ``cases/invalid`` breaks
exactly one rule and says which in comment lines at the top:

    # expect: <keyword> "<JSON pointer>"
    # reason: <text found in the message of the underlying error>   (optional)

The test checks that validation fails with exactly that one error, so an example
cannot pass by failing for some other reason.
"""

import json
import shlex
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError

from omsys.model.case_text import parse_case_text
from omsys.model.schema import CURRENT_SCHEMA_VERSION, PROBLEM_KINDS, load_schema, schema_filename

CASES = Path(__file__).parent / "cases"
VALID = sorted((CASES / "valid").iterdir())
INVALID = sorted((CASES / "invalid").iterdir())


def load_case(path: Path) -> Any:
    return parse_case_text(path.read_text("utf-8"))


def pointer(error: ValidationError) -> str:
    return "".join(f"/{part}" for part in error.absolute_path)


def descendants(error: ValidationError) -> Iterator[ValidationError]:
    yield error
    for sub in error.context or ():
        yield from descendants(sub)


@pytest.fixture(scope="module")
def validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


@pytest.mark.parametrize("kind", PROBLEM_KINDS)
def test_schema_is_valid_draft_2020_12(kind: str) -> None:
    Draft202012Validator.check_schema(load_schema(kind=kind))


def test_schema_identity() -> None:
    schema = load_schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/" + schema_filename(CURRENT_SCHEMA_VERSION))
    assert schema["properties"]["schema"]["const"] == CURRENT_SCHEMA_VERSION


def test_every_object_rejects_unknown_keys() -> None:
    def objects(node: Any, path: str) -> Iterator[tuple[str, dict[str, Any]]]:
        if isinstance(node, dict):
            if node.get("type") == "object":
                yield path, node
            for key, value in node.items():
                yield from objects(value, f"{path}/{key}")
        elif isinstance(node, list):
            for i, value in enumerate(node):
                yield from objects(value, f"{path}/{i}")

    for path, node in objects(load_schema(), ""):
        assert "additionalProperties" in node, f"{path} does not set additionalProperties"


def test_unknown_schema_version() -> None:
    with pytest.raises(ValueError, match="unknown schema version"):
        load_schema("omsys/v9.9")


def test_there_are_examples() -> None:
    assert len(VALID) >= 5
    assert len(INVALID) >= 15


@pytest.mark.parametrize("path", VALID, ids=lambda p: p.name)
def test_valid_example(path: Path) -> None:
    case = load_case(path)
    validator = Draft202012Validator(load_schema(kind=case["problem"]["kind"]))
    errors = [f"{pointer(e)}: {e.message}" for e in validator.iter_errors(case)]
    assert errors == []


def test_json_case_file_is_accepted(validator: Draft202012Validator) -> None:
    path = CASES / "valid" / "minimal.json"
    validator.validate(json.loads(path.read_text("utf-8")))


@pytest.mark.parametrize("path", INVALID, ids=lambda p: p.name)
def test_invalid_example(path: Path, validator: Draft202012Validator) -> None:
    header = {}
    for line in path.read_text("utf-8").splitlines():
        if not line.startswith("# "):
            break
        key, _, value = line[2:].partition(": ")
        header[key] = value
    keyword, expected_pointer = shlex.split(header["expect"])

    errors = list(validator.iter_errors(load_case(path)))
    assert len(errors) == 1, [f"{pointer(e)}: {e.message}" for e in errors]
    (error,) = errors
    assert (error.validator, pointer(error)) == (keyword, expected_pointer), error.message
    if "reason" in header:
        messages = [e.message for e in descendants(error)]
        assert any(header["reason"] in m for m in messages), messages
