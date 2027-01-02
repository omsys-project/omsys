"""Whatever ends omsys, its engines end too, with slow fake engines (ADR 0097)."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_cli import CASE
from test_jobs import HERE, engine, gone, until

OMSYS = (sys.executable, str(HERE / "stopping_worker.py"))


@pytest.fixture
def environment(tmp_path: Path) -> dict[str, str]:
    (tmp_path / "case.yaml").write_text(CASE, encoding="utf-8")
    return {
        **os.environ,
        "OMSYS_CONFIG": str(tmp_path / "config.toml"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }


@pytest.mark.parametrize(
    ("number", "status"), [(signal.SIGTERM, 130), (signal.SIGINT, 130), (signal.SIGKILL, -9)]
)
def test_an_engine_ends_with_the_command(
    number: signal.Signals, status: int, environment: dict[str, str], tmp_path: Path
) -> None:
    command = [*OMSYS, "run", "case.yaml", "--json"]
    with subprocess.Popen(
        command, cwd=tmp_path, env=environment, stdout=subprocess.PIPE
    ) as process:
        pid = engine(str(tmp_path / "runs"))
        process.send_signal(number)
        said, _ = process.communicate(timeout=30)
    assert process.returncode == status
    until(lambda: gone(pid), 15)
    if number != signal.SIGKILL:  # it could write nothing more
        assert [i["code"] for i in json.loads(said)["issues"]] == ["run.interrupted"]
        record = json.loads((tmp_path / "runs" / "case-1" / "run.json").read_text("utf-8"))
        assert [i["code"] for i in record["issues"]] == ["run.interrupted"]


@pytest.mark.parametrize("how", ["closed", "terminated", "killed"])
def test_an_engine_ends_with_the_mcp_server(
    how: str, environment: dict[str, str], tmp_path: Path
) -> None:
    hello = {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    }
    run = {"name": "run", "arguments": {"case": str(tmp_path / "case.yaml")}}
    run["arguments"]["output"] = str(tmp_path / "out")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": hello},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": run},
    ]
    with subprocess.Popen(
        [*OMSYS, "mcp"],
        cwd=tmp_path,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        assert process.stdin is not None and process.stdout is not None
        for message in messages:
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
            if message.get("id") == 1:
                assert json.loads(process.stdout.readline())["id"] == 1
        pid = engine(str(tmp_path / "out"))
        began = time.monotonic()
        if how == "closed":
            process.stdin.close()
        else:
            process.send_signal(signal.SIGTERM if how == "terminated" else signal.SIGKILL)
        process.wait(timeout=30)
        assert time.monotonic() - began < 20
    until(lambda: gone(pid), 15)
    if how != "killed":
        record = json.loads((tmp_path / "out" / "run.json").read_text("utf-8"))
        assert [i["code"] for i in record["issues"]] == ["run.interrupted"]
