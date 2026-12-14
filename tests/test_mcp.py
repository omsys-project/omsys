"""Tests for the MCP server: every tool, in-process, with the fake backend (ADR 0061)."""

import json
from pathlib import Path
from typing import Any

import anyio
import pytest
from jsonschema import Draft202012Validator
from mcp import Client

from omsys.cli import commands, components
from omsys.cli.commands import output_schema
from omsys.cli.mcp import TOOL_NAMES, build_server
from omsys.pipeline.internal.run import Component
from test_cli import CASE, FAKES


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    installed = {"fake": Component("fake_backend:FakeBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:FakeMesher", FAKES))
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "case.yaml").write_text(CASE, encoding="utf-8")
    return tmp_path


def session(calls: list[tuple[str, dict[str, Any]]]) -> tuple[list[Any], list[dict[str, Any]]]:
    """Run one in-process MCP session: list the tools, then make ``calls``."""

    async def go() -> tuple[list[Any], list[dict[str, Any]]]:
        async with Client(build_server()) as client:
            tools = (await client.list_tools()).tools
            documents = []
            for name, arguments in calls:
                result = await client.call_tool(name, arguments)
                assert not result.is_error, result
                document = result.structured_content
                assert document is not None
                text = json.loads(result.content[0].text)  # the same document, as text
                assert text == document
                documents.append(document)
            return tools, documents

    return anyio.run(go)


def test_every_command_is_a_tool() -> None:
    tools, _ = session([])
    assert sorted(t.name for t in tools) == sorted(TOOL_NAMES)
    by_name = {t.name: t for t in tools}
    assert by_name["check"].input_schema["required"] == ["case"]
    assert by_name["run"].annotations.read_only_hint is False
    assert by_name["schema"].annotations.read_only_hint is True


def test_every_tool_returns_the_cli_document(fakes: Path) -> None:
    case = str(fakes / "case.yaml")
    calls = [
        ("errors", {}),
        ("schema", {"name": "run"}),
        ("catalog", {}),
        ("catalog", {"name": "heat_transfer"}),
        ("backends", {}),
        ("check", {"case": case, "backend": "fake"}),
        ("run", {"case": case, "output": str(fakes / "run")}),
        ("report", {"directory": str(fakes / "run")}),
    ]
    _, documents = session(calls)
    validator = Draft202012Validator(output_schema())
    for (name, _), document in zip(calls, documents, strict=True):
        validator.validate(document)
        assert document["command"] == name
        assert document["ok"] is True, document["issues"]
    assert documents[1]["result"]["schema"] == commands.SCHEMAS["run"]()
    assert documents[6]["result"]["status"] == "succeeded"
    assert documents[6]["result"]["directory"] == str(fakes / "run")
    assert (fakes / "run" / "run.json").is_file()


def test_failures_are_documents_with_codes(fakes: Path) -> None:
    calls = [
        ("check", {"case": str(fakes / "missing.yaml")}),
        ("run", {"case": str(fakes / "case.yaml"), "backend": "nope"}),
        ("catalog", {"name": "heat"}),
        ("schema", {"name": "mesh"}),
        ("report", {"directory": str(fakes)}),
        ("verify", {"benchmark": str(fakes / "missing.yaml")}),
    ]
    _, documents = session(calls)
    codes = [[i["code"] for i in d["issues"]] for d in documents]
    assert codes == [
        ["cli.file_not_found"],
        ["cli.unknown_backend"],
        ["cli.unknown_physics"],
        ["cli.unknown_schema"],
        ["run.record_unreadable"],
        ["cli.file_not_found"],
    ]
    for document in documents:
        Draft202012Validator(output_schema()).validate(document)
        assert document["ok"] is False
