"""The worked transcripts in docs/agents follow the tools as they are now.

The transcripts are recorded from real engine runs by ``pixi run agent-transcripts``,
which these tests cannot repeat. They check each recorded call against the tool's input
schema and each recorded document against the output schema, so a change to either
shows here and the transcripts are recorded again.
"""

import json
import re
from pathlib import Path
from typing import Any

import anyio
import pytest
from jsonschema import Draft202012Validator
from mcp import Client

from omsys.cli.commands import output_schema
from omsys.cli.mcp import build_server

ROOT = Path(__file__).resolve().parent.parent
TRANSCRIPTS = sorted((ROOT / "docs" / "agents" / "transcripts").glob("*.md"))
STEP = re.compile(r"Call:\n\n```json\n(.*?)\n```\n\nReturns:\n\n```json\n(.*?)\n```", re.S)


def input_schemas() -> dict[str, dict[str, Any]]:
    async def go() -> dict[str, dict[str, Any]]:
        async with Client(build_server()) as client:
            return {t.name: t.input_schema for t in (await client.list_tools()).tools}

    return anyio.run(go)


def test_there_are_transcripts() -> None:
    assert {p.name for p in TRANSCRIPTS} >= {"plate.md", "le1.md"}


@pytest.mark.parametrize("page", TRANSCRIPTS, ids=lambda p: p.stem)
def test_every_call_and_document_follows_the_schemas(page: Path) -> None:
    text = page.read_text("utf-8")
    assert "by `pixi run agent-transcripts`" in text  # recorded, never written by hand
    steps = STEP.findall(text)
    assert steps
    tools = input_schemas()
    output = Draft202012Validator(output_schema())
    for call_text, document_text in steps:
        call = json.loads(call_text)
        document = json.loads(document_text)
        tool = call["tool"]
        Draft202012Validator(tools[tool]).validate(call["arguments"])
        output.validate(document)
        assert document["command"] == tool.replace("_", "-")
