"""Tests for reading case-file text with YAML 1.2 number rules."""

import math

import pytest

from omsys.model.case_text import CaseTextError, parse_case_text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("210e9", 210e9),  # YAML 1.1 (plain PyYAML) reads this as a string
        ("2.1e11", 2.1e11),
        ("-1E-3", -1e-3),
        ("5.", 5.0),
        (".5", 0.5),
        ("1.5", 1.5),
        ("7", 7),
        ("0100", 100),  # YAML 1.1 reads this as octal: 64
        ("+7", 7),
        ("0o17", 15),
        ("0x10", 16),
    ],
)
def test_numbers(text: str, expected: float) -> None:
    value = parse_case_text(f"v: {text}")["v"]
    assert value == expected
    assert type(value) is type(expected)


def test_special_floats() -> None:
    data = parse_case_text("a: .inf\nb: -.inf\nc: .nan")
    assert data["a"] == math.inf
    assert data["b"] == -math.inf
    assert math.isnan(data["c"])


@pytest.mark.parametrize(
    "text", ["'1e5'", "2 mm", "1e5 Pa", "e5", "1:30", "1_000", "0b11", "2024-01-02", "2024-13-45"]
)
def test_strings_stay_strings(text: str) -> None:
    assert isinstance(parse_case_text(f"v: {text}")["v"], str)


@pytest.mark.parametrize("digits", [400, 5000])
def test_an_integer_too_large_for_a_float_is_refused(digits: int) -> None:
    with pytest.raises(CaseTextError) as failed:
        parse_case_text("v: 1" + "0" * digits)
    assert failed.value.code == "file.non_finite_number"
    assert len(failed.value.problem) < 100


def test_a_number_tag_on_text_is_refused() -> None:
    with pytest.raises(CaseTextError) as failed:
        parse_case_text("v: !!int abc")
    assert failed.value.code == "file.invalid_yaml"


def test_json_text() -> None:
    assert parse_case_text('{"a": [1, 2e3], "b": "x"}') == {"a": [1, 2000.0], "b": "x"}


def test_does_not_change_pyyaml_safe_loader() -> None:
    import yaml

    parse_case_text("v: 1e3")
    assert yaml.safe_load("v: 1e3") == {"v": "1e3"}


def test_refuses_python_tags() -> None:
    import yaml

    with pytest.raises(yaml.constructor.ConstructorError):
        parse_case_text("v: !!python/object/apply:os.system ['true']")
