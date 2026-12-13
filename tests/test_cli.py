"""Tests for the command-line interface and its JSON output (ADR 0044, ADR 0050)."""

import json
from importlib.resources import files
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.cli import main
from omsys.model.errors import registered_codes


def output_schema() -> dict[str, Any]:
    text = files("omsys.cli").joinpath("schemas", "output-v1.schema.json").read_text("utf-8")
    schema: dict[str, Any] = json.loads(text)
    return schema


def test_output_schema_is_valid() -> None:
    Draft202012Validator.check_schema(output_schema())


def test_errors_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["errors", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    assert document["command"] == "errors"
    assert document["ok"] is True
    assert document["issues"] == []
    assert [c["code"] for c in document["result"]["codes"]] == [c.code for c in registered_codes()]


def test_errors_text(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["errors"]) == 0
    out = capsys.readouterr().out
    for code in registered_codes():
        assert code.code in out


def test_output_schema_rejects_a_bad_issue() -> None:
    document = {
        "output": "omsys-output/v1",
        "omsys": "0",
        "command": "check",
        "ok": False,
        "result": None,
        "issues": [{"code": "Not A Code", "severity": "error", "pointer": "", "message": "x"}],
    }
    assert not Draft202012Validator(output_schema()).is_valid(document)


def test_every_issue_fits_the_output_schema() -> None:
    from pathlib import Path

    from omsys.cli import output_document
    from omsys.model.validation import validate_case_text

    validator = Draft202012Validator(output_schema())
    cases = Path(__file__).parent / "model" / "cases"
    paths = sorted((cases / "invalid").iterdir()) + sorted((cases / "rejected").iterdir())
    for path in paths:
        result = validate_case_text(path.read_text("utf-8"), strict=True)
        document = output_document("check", None, result.issues)
        validator.validate(document)
        assert document["ok"] is False


def test_errors_lists_the_codes_of_every_layer(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["errors"]) == 0
    out = capsys.readouterr().out
    assert "schema.unknown_key" in out
    assert "backend.unsupported_physics" in out


def test_errors_reference_page_is_up_to_date() -> None:
    from pathlib import Path

    from omsys.model.errors import render_errors_markdown

    page = Path(__file__).resolve().parents[1] / "docs" / "reference" / "errors.md"
    assert page.read_text("utf-8") == render_errors_markdown(), "run `pixi run reference-docs`"
