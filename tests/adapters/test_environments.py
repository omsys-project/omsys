"""Tests for finding the Python of an adapter's environment."""

import pytest

from omsys.adapters.environments import environment_python


@pytest.mark.parametrize(
    ("given", "command"),
    [
        ("pixi run -e mfem python", ["pixi", "run", "-e", "mfem", "python"]),
        ("'/opt/my engines/bin/python'", ["/opt/my engines/bin/python"]),
    ],
)
def test_the_variable_names_a_command_split_as_a_shell_does(
    given: str, command: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMSYS_TEST_PYTHON", given)
    assert environment_python("test", "OMSYS_TEST_PYTHON") == command
