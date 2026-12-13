"""Smoke tests for the package skeleton."""

import pytest

import omsys
from omsys.cli import main


def test_version_is_a_string() -> None:
    assert isinstance(omsys.__version__, str)


def test_cli_version_exits_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.startswith("omsys ")


def test_cli_without_arguments_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "usage: omsys" in capsys.readouterr().out
