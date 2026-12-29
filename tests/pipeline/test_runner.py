"""Tests for the isolated runner: the fake backend out of process (ADR 0052)."""

import os
from pathlib import Path

import pytest
from test_interfaces import run_steps, si_case, square_mesh

import omsys.pipeline.internal.runner as runner_module
from omsys.model.errors import Issue
from omsys.pipeline.interfaces import Backend, Manifest, Resources
from omsys.pipeline.internal.runner import (
    STEP_ARGUMENTS,
    STEP_RESULTS,
    Environment,
    RemoteBackend,
    StepFailed,
    StepRequest,
    SubprocessRunner,
    decode_arguments,
    encode_arguments,
)

HERE = Path(__file__).parent
ENVIRONMENT = Environment("test", variables={"PYTHONPATH": str(HERE)})


def remote(name: str, workdir: Path, **kwargs: float) -> tuple[RemoteBackend, SubprocessRunner]:
    runner = SubprocessRunner(ENVIRONMENT, workdir / "steps")
    return RemoteBackend(f"fake_backend:{name}", runner, **kwargs), runner


def test_steps_cover_the_contract() -> None:
    assert STEP_ARGUMENTS.keys() == STEP_RESULTS.keys()


def test_fake_backend_runs_out_of_process(tmp_path: Path) -> None:
    backend, runner = remote("FakeBackend", tmp_path)
    assert isinstance(backend, Backend)
    run = run_steps(backend, si_case(), square_mesh(tmp_path), tmp_path / "native")
    assert run.ok, run.issues
    assert [r.step for r in runner.records] == [
        "capabilities",
        "validate",
        "translate",
        "run",
        "diagnostics",
        "collect",
    ]
    assert all(r.exit_code == 0 for r in runner.records)
    # Each step has its own directory holding the request, response and log.
    for record in runner.records:
        assert {p.name for p in record.directory.iterdir()} == {
            "request.json",
            "response.json",
            "log.txt",
        }
    # The worker ran in other processes: the files the fake engine wrote are here.
    assert (tmp_path / "native" / "engine.log").exists()
    assert run.results is not None
    assert run.results.files[0].path == tmp_path / "native" / "results.vtkhdf"


def test_worker_is_another_process(tmp_path: Path) -> None:
    runner = SubprocessRunner(ENVIRONMENT, tmp_path)
    manifest = runner.run_step("fake_backend:FakeBackend", "capabilities", {})
    assert isinstance(manifest, Manifest)
    with pytest.raises(StepFailed) as failed:
        runner.run_step("fake_backend:process_id", "capabilities", {})
    # It ran in the worker, which has no `capabilities` on what the factory made.
    assert failed.value.issue.code == "runner.step_raised"
    assert failed.value.issue.found == "AttributeError"


def test_engine_failure_is_a_result_not_a_runner_error(tmp_path: Path) -> None:
    backend, _ = remote("FailingBackend", tmp_path)
    run = run_steps(backend, si_case(), square_mesh(tmp_path), tmp_path / "native")
    assert [i.code for i in run.issues] == ["backend.run_failed"]


def test_logs_are_captured(tmp_path: Path) -> None:
    backend, runner = remote("NoisyBackend", tmp_path)
    backend.capabilities()
    log = runner.records[0].log.read_text("utf-8")
    assert "fake stdout line" in log
    assert "fake stderr line" in log


def test_exception_in_a_step(tmp_path: Path) -> None:
    backend, _ = remote("RaisingBackend", tmp_path)
    with pytest.raises(StepFailed) as failed:
        backend.validate(si_case())
    issue = failed.value.issue
    assert issue.code == "runner.step_raised"
    assert issue.found == "RuntimeError"
    assert "fake failure in validate" in issue.message
    assert failed.value.record.exit_code == 0


def test_process_ending_without_a_response(tmp_path: Path) -> None:
    backend, _ = remote("ExitingBackend", tmp_path)
    with pytest.raises(StepFailed) as failed:
        backend.capabilities()
    assert failed.value.issue.code == "runner.no_response"
    assert failed.value.issue.found == "3"


def test_missing_backend_module(tmp_path: Path) -> None:
    runner = SubprocessRunner(ENVIRONMENT, tmp_path)
    with pytest.raises(StepFailed) as failed:
        runner.run_step("no_such_module:Backend", "capabilities", {})
    assert failed.value.issue.found == "ModuleNotFoundError"


def test_missing_environment(tmp_path: Path) -> None:
    runner = SubprocessRunner(Environment("gone", python=["false"]), tmp_path)
    with pytest.raises(StepFailed) as failed:
        runner.run_step("fake_backend:FakeBackend", "capabilities", {})
    assert failed.value.issue.code == "runner.no_response"


def test_wall_time_limit_stops_the_run(tmp_path: Path) -> None:
    backend, _ = remote("SlowBackend", tmp_path)
    backend.grace = 0.5
    native = backend.translate(si_case(), square_mesh(tmp_path), tmp_path / "native")
    with pytest.raises(StepFailed) as failed:
        backend.run(native, Resources(wall_time=1.0))
    assert failed.value.issue.code == "runner.timeout"
    assert failed.value.record.exit_code is None
    assert failed.value.record.seconds < 30


def test_stopping_a_step_lets_the_backend_stop_its_engine(tmp_path: Path) -> None:
    # The engine is in a session of its own, which killing the worker's group leaves running.
    pid = tmp_path / "native" / "engine.pid"

    def watch() -> Issue | None:
        return Issue("limits.disk_exceeded", "", "stop") if pid.is_file() else None

    runner = SubprocessRunner(ENVIRONMENT, tmp_path / "steps", watch=watch)
    backend = RemoteBackend("fake_backend:EngineBackend", runner)
    native = backend.translate(si_case(), square_mesh(tmp_path), tmp_path / "native")
    with pytest.raises(StepFailed) as failed:
        backend.run(native, Resources())
    assert failed.value.issue.code == "limits.disk_exceeded"
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text("utf-8")), 0)


def test_a_worker_that_does_not_end_is_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner_module, "STOP_GRACE", 0.5)
    backend, _ = remote("StubbornBackend", tmp_path, grace=0.0)
    native = backend.translate(si_case(), square_mesh(tmp_path), tmp_path / "native")
    with pytest.raises(StepFailed) as failed:
        backend.run(native, Resources(wall_time=3.0))
    assert failed.value.issue.code == "runner.timeout"
    assert failed.value.record.seconds < 30


def test_arguments_round_trip(tmp_path: Path) -> None:
    arguments = {"case": si_case(), "mesh": square_mesh(tmp_path), "directory": tmp_path}
    request = StepRequest(
        backend="m:f", step="translate", arguments=encode_arguments("translate", arguments)
    )
    again = StepRequest.from_json(request.to_json())
    assert decode_arguments("translate", again.arguments) == arguments


def test_wrong_arguments_are_refused() -> None:
    with pytest.raises(TypeError, match="takes"):
        encode_arguments("validate", {})


def test_bad_backend_reference_is_refused() -> None:
    with pytest.raises(ValueError, match="pattern"):
        StepRequest(backend="not a reference; rm -rf /", step="capabilities", arguments={})


def test_environment_variables_reach_the_worker(tmp_path: Path) -> None:
    # Without PYTHONPATH the worker cannot import the fake backend.
    bare = Environment("bare", variables={"PYTHONPATH": os.devnull})
    with pytest.raises(StepFailed):
        SubprocessRunner(bare, tmp_path).run_step("fake_backend:FakeBackend", "capabilities", {})


def test_a_result_that_is_not_a_message_is_refused(tmp_path: Path) -> None:
    backend, _ = remote("WrongResultBackend", tmp_path)
    with pytest.raises(StepFailed) as failed:
        backend.capabilities()
    assert failed.value.issue.found == "TypeError"
    assert "returned dict" in failed.value.issue.message
