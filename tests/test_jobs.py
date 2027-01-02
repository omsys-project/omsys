"""Tests for asynchronous jobs: the CLI and MCP commands with slow fake engines (ADR 0087)."""

import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.cli import commands, components, jobs, main
from omsys.cli.commands import output_schema
from omsys.pipeline.internal.run import Component
from test_cli import CASE, FAKES, call, codes, write_rule_benchmarks
from test_mcp import session

HERE = Path(__file__).parent
WORKER = (sys.executable, str(HERE / "job_worker.py"))

Use = Callable[[str], None]


@pytest.fixture
def use(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Use]:
    """Start jobs on the fake backend whose class is given; stop those left at the end."""
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:FakeMesher", FAKES))
    monkeypatch.setattr(jobs, "WORKER", WORKER)
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "case.yaml").write_text(CASE, encoding="utf-8")

    def choose(backend: str) -> None:
        installed = {"fake": Component(f"fake_backend:{backend}", FAKES)}
        monkeypatch.setattr(components, "backends", lambda: dict(installed))
        monkeypatch.setenv("OMSYS_TEST_BACKEND", backend)

    choose("FakeBackend")
    yield choose
    for job in jobs.listed():
        if job["state"] == "running":
            jobs.cancel(job["job"])


def until(found: Callable[[], Any], seconds: float = 30) -> Any:
    """Return the first true value of ``found``."""
    end = time.monotonic() + seconds
    while not (value := found()):
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.05)
    return value


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def engine(directory: str) -> int:
    """Return the process id of the engine ``EngineBackend`` started for a job."""
    found = until(lambda: [p for p in Path(directory).glob("**/engine.pid") if p.read_text()])
    return int(found[0].read_text("utf-8"))


def test_a_long_job_is_started_followed_and_cancelled_over_the_cli(
    use: Use, capsys: pytest.CaptureFixture[str]
) -> None:
    use("EngineBackend")
    began = time.monotonic()
    code, document = call(capsys, "start", "run", "case.yaml")
    assert code == 0, document["issues"]
    started = document["result"]
    assert (started["state"], started["outcome"]) == ("running", None)
    assert started["directory"] == str(Path("runs/case-1").absolute())
    name, pid = started["job"], engine(started["directory"])

    _, document = call(capsys, "status", name, "--wait", "0.2 s")
    job = document["result"]["job"]
    assert (job["state"], job["step"], job["ended"]) == ("running", "backend.run", None)
    _, document = call(capsys, "status")
    assert [j["job"] for j in document["result"]["jobs"]] == [name]
    assert time.monotonic() - began < 60  # the engine alone takes that long

    _, document = call(capsys, "logs", name)
    assert "job" in [f["file"] for f in document["result"]["files"]]

    code, document = call(capsys, "cancel", name)
    assert code == 0 and document["issues"] == []
    job = document["result"]["job"]
    assert job["state"] == "cancelled" and job["ended"] is not None
    assert codes(job["outcome"]) == ["run.interrupted"]
    assert gone(pid)
    record = json.loads((Path(started["directory"]) / "run.json").read_text("utf-8"))
    assert record["status"] == "failed"

    code, document = call(capsys, "cancel", name)
    assert code == 0 and codes(document) == ["job.already_ended"]


def test_a_long_job_is_started_followed_and_cancelled_over_mcp(use: Use, tmp_path: Path) -> None:
    use("EngineBackend")
    validator = Draft202012Validator(output_schema())

    def ask(tool: str, **arguments: Any) -> dict[str, Any]:
        _, (document,) = session([(tool, arguments)])
        validator.validate(document)
        assert document["command"] == tool and document["ok"], document["issues"]
        result: dict[str, Any] = document["result"]
        return result

    # Each call is a server of its own, so the job outlives the one that started it.
    started = ask("start", file=str(tmp_path / "case.yaml"), output=str(tmp_path / "out"))
    name, pid = started["job"], engine(started["directory"])
    job = ask("status", job=name, wait="0.2 s")["job"]
    assert (job["state"], job["step"]) == ("running", "backend.run")
    assert ask("logs", job=name, file="job", lines=5)["state"] == "running"
    assert ask("cancel", job=name)["job"]["state"] == "cancelled"
    assert gone(pid)
    assert ask("status")["jobs"][0]["state"] == "cancelled"


def test_a_finished_job_has_the_document_of_its_command(
    use: Use, capsys: pytest.CaptureFixture[str]
) -> None:
    _, document = call(capsys, "start", "run", "case.yaml", "-o", "out", "--backend", "fake")
    _, document = call(capsys, "status", document["result"]["job"], "--wait", "1 min")
    job = document["result"]["job"]
    assert (job["state"], job["step"]) == ("finished", None)
    assert job["outcome"]["command"] == "run" and job["outcome"]["ok"] is True
    assert job["outcome"]["result"]["directory"] == str(Path("out").absolute())

    _, document = call(capsys, "logs", job["job"], "--lines", "1")
    result = document["result"]
    assert result["state"] == "finished" and len(result["lines"]) <= 1

    assert main(["status", job["job"]]) == 0
    assert f"{job['job']}: finished" in capsys.readouterr().out
    assert main(["status"]) == 0
    assert f"{job['job']}  finished  run" in capsys.readouterr().out
    assert main(["logs", job["job"]]) == 0


def test_a_failed_run_is_a_finished_job(use: Use, capsys: pytest.CaptureFixture[str]) -> None:
    use("FailingBackend")
    _, document = call(capsys, "start", "run", "case.yaml")
    name = document["result"]["job"]
    code, document = call(capsys, "status", name, "--wait", "1 min")
    job = document["result"]["job"]
    assert code == 0 and job["state"] == "finished"  # the question was answered
    assert job["outcome"]["ok"] is False and job["outcome"]["issues"]
    capsys.readouterr()
    assert main(["status", name]) == 0
    assert f"error: {job['outcome']['issues'][0]['code']}" in capsys.readouterr().out


def test_a_verification_is_a_job_with_one_slot(
    use: Use, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    use("FieldBackend")
    write_rule_benchmarks(tmp_path)
    _, document = call(capsys, "start", "verify", "temporal.yaml", "-o", "out")
    _, document = call(capsys, "status", document["result"]["job"], "--wait", "1 min")
    outcome = document["result"]["job"]["outcome"]
    assert outcome["command"] == "verify" and outcome["ok"], outcome["issues"]


def test_a_job_over_the_limit_is_refused_and_leaves_nothing(
    use: Use, capsys: pytest.CaptureFixture[str]
) -> None:
    use("SlowBackend")
    call(capsys, "start", "run", "case.yaml")
    code, document = call(capsys, "start", "run", "case.yaml")
    assert code == 1 and codes(document) == ["limits.too_many_jobs"]
    assert len(jobs.listed()) == 1
    assert [p.name for p in Path("runs").iterdir()] == ["case-1"]
    code, document = call(capsys, "run", "case.yaml")  # a run waits its turn with the jobs
    assert code == 1 and codes(document) == ["limits.too_many_jobs"]


def test_a_killed_job_is_lost(use: Use, capsys: pytest.CaptureFixture[str]) -> None:
    use("SlowBackend")
    _, document = call(capsys, "start", "run", "case.yaml")
    name = document["result"]["job"]
    ready = json.loads((jobs.jobs_dir() / name / "ready.json").read_text("utf-8"))
    os.kill(ready["process"], signal.SIGKILL)
    code, document = call(capsys, "status", name, "--wait", "30 s")
    job = document["result"]["job"]
    assert code == 0
    assert (job["state"], job["outcome"], job["seconds"]) == ("lost", None, None)
    assert main(["status", name]) == 0


def test_a_job_outlives_the_command_that_started_it(use: Use) -> None:
    use("SlowBackend")
    script = (
        f"import sys; sys.path.insert(0, {str(HERE)!r}); import job_worker;"
        "from omsys.cli import jobs, main;"
        f"jobs.WORKER = {WORKER!r}; sys.exit(main(['start', 'run', 'case.yaml', '--json']))"
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    name = json.loads(done.stdout)["result"]["job"]
    assert jobs.status(name)["state"] == "running"


def test_a_job_asked_to_stop_that_does_not_says_so(
    use: Use, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    use("SlowBackend")
    _, document = call(capsys, "start", "run", "case.yaml")
    monkeypatch.setattr(jobs, "CANCEL_TIMEOUT", 0.0)
    code, document = call(capsys, "cancel", document["result"]["job"])
    assert code == 0 and codes(document) == ["job.still_stopping"]


def test_a_process_that_does_not_start_is_reported(
    use: Use, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "WORKER", (sys.executable, "-c", "raise SystemExit('broken')"))
    code, document = call(capsys, "start", "run", "case.yaml")
    assert code == 1 and codes(document) == ["job.not_started"]
    assert "broken" in document["issues"][0]["message"]
    assert jobs.listed() == [] and not Path("runs/case-1").exists()


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (["start", "check", "case.yaml"], "job.unknown_command"),
        (["start", "verify", "case.yaml", "--retry-alternatives"], "job.invalid_request"),
        (["start", "run", "case.yaml", "--levels", "3"], "job.invalid_request"),
        (["start", "run", "missing.yaml"], "cli.file_not_found"),
        (["start", "run", "case.yaml", "--backend", "nope"], "cli.unknown_backend"),
        (["start", "run", "case.yaml", "--wall-time", "5 m"], "cli.invalid_wall_time"),
        (["start", "run", "case.yaml", "-o", "full"], "run.directory_not_empty"),
        (["status", "nope"], "job.unknown"),
        (["status", "../nope"], "job.unknown"),
        (["status", "--wait", "1 s"], "job.invalid_request"),
        (["status", "nope", "--wait", "soon"], "job.invalid_request"),
        (["status", "nope", "--wait", "2 h"], "job.invalid_request"),
        (["logs", "nope"], "job.unknown"),
        (["logs", "nope", "--lines", "0"], "job.invalid_request"),
        (["cancel", "nope"], "job.unknown"),
    ],
)
def test_requests_that_cannot_be_met_are_refused(
    use: Use, capsys: pytest.CaptureFixture[str], tmp_path: Path, argv: list[str], code: str
) -> None:
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "file").touch()
    status, document = call(capsys, *argv)
    assert status == 1 and codes(document) == [code]
    assert document["result"] is None
    assert jobs.listed() == []


def test_a_mesh_study_can_be_a_job(use: Use, capsys: pytest.CaptureFixture[str]) -> None:
    _, document = call(
        capsys, "start", "study", "case.yaml", "--quantity", "max temperature", "--levels", "4"
    )
    assert document["ok"], document["issues"]
    _, document = call(capsys, "status", document["result"]["job"], "--wait", "1 min")
    outcome = document["result"]["job"]["outcome"]
    assert outcome["command"] == "study"
    assert len(outcome["result"]["levels"]) == 4
    assert codes(outcome) == ["study.not_refined"]  # the fake mesher makes one mesh


def test_a_sweep_can_be_a_job(use: Use, capsys: pytest.CaptureFixture[str]) -> None:
    text = Path("case.yaml").read_text("utf-8")
    Path("swept.yaml").write_text(f"{text}parameters: {{size: 1}}\n", "utf-8")
    argv = ("start", "sweep", "swept.yaml", "--vary", "size=1, 2", "--quantity", "max temperature")
    _, document = call(capsys, *argv)
    assert document["ok"], document["issues"]
    _, document = call(capsys, "status", document["result"]["job"], "--wait", "1 min")
    outcome = document["result"]["job"]["outcome"]
    assert outcome["command"] == "sweep"
    assert codes(outcome) == ["sweep.unused_parameter"]
    _, document = call(capsys, *argv, "--levels", "3")
    assert codes(document) == ["job.invalid_request"]


def test_an_uncertainty_run_can_be_a_job(use: Use, capsys: pytest.CaptureFixture[str]) -> None:
    text = Path("case.yaml").read_text("utf-8")
    Path("uncertain.yaml").write_text(f"{text}parameters: {{size: 1}}\n", "utf-8")
    spread = ("--vary", "size=uniform(1, 2)", "--quantity", "max temperature")
    asked = ("uncertain.yaml", *spread, "--samples", "10", "--seed", "4")
    _, document = call(capsys, "start", "uncertainty", *asked)
    assert document["ok"], document["issues"]
    _, document = call(capsys, "status", document["result"]["job"], "--wait", "1 min")
    outcome = document["result"]["job"]["outcome"]
    assert outcome["command"] == "uncertainty"
    assert codes(outcome) == ["sweep.unused_parameter"]
    _, document = call(capsys, "start", "sweep", *asked)
    assert codes(document) == ["job.invalid_request"]


def test_an_optimisation_can_be_a_job(use: Use, capsys: pytest.CaptureFixture[str]) -> None:
    text = Path("case.yaml").read_text("utf-8")
    Path("sized.yaml").write_text(f"{text}parameters: {{size: 1}}\n", "utf-8")
    asked = ("sized.yaml", "--vary", "size=1, 2", "--minimise", "max temperature", "--runs", "9")
    limit = ("--subject-to", "max temperature <= 400 K", "--tolerance", "0.1")
    _, document = call(capsys, "start", "optimise", *asked, *limit)
    assert document["ok"], document["issues"]
    _, document = call(capsys, "status", document["result"]["job"], "--wait", "1 min")
    outcome = document["result"]["job"]["outcome"]
    assert outcome["command"] == "optimise"
    assert codes(outcome) == ["sweep.unused_parameter"]
    _, document = call(capsys, "start", "uncertainty", *asked)
    assert codes(document) == ["job.invalid_request"]


def test_an_unknown_log_names_the_others(use: Use, capsys: pytest.CaptureFixture[str]) -> None:
    _, document = call(capsys, "start", "run", "case.yaml")
    name = document["result"]["job"]
    call(capsys, "status", name, "--wait", "1 min")
    code, document = call(capsys, "logs", name, "--file", "nope")
    assert code == 1 and codes(document) == ["job.unknown_log"]
    assert "job" in document["issues"][0]["alternatives"]


def test_every_job_command_is_known(use: Use) -> None:
    schema = output_schema()
    assert schema["$defs"]["job_status"]["properties"]["command"]["enum"] == list(
        commands.JOB_COMMANDS
    )
    assert re.fullmatch(jobs._ID, "case-1a2b3c4d")
