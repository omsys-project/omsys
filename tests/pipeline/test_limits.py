"""Tests for user-level limits: over-limit runs are rejected with coded errors (ADR 0053)."""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from test_run_record import CASE, ENVIRONMENT, run

import omsys.pipeline.internal.run as run_module
from omsys.pipeline.interfaces import Resources
from omsys.pipeline.internal.limits import (
    DEFAULT_WALL_TIME,
    ConfigError,
    Limits,
    TooManyJobs,
    check_resources,
    config_path,
    job_slot,
    load_limits,
    parse_limits,
)
from omsys.pipeline.internal.run import Component

LIMITS = Limits(ranks=2, wall_time=600.0, disk=None, jobs=1)


def write_config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def test_config_file_is_read(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        """
        [limits]
        ranks = 8
        wall_time = "2 h"
        disk = "1.5 GiB"
        jobs = 3
        """,
    )
    assert load_limits(path) == Limits(ranks=8, wall_time=7200.0, disk=1610612736, jobs=3)


def test_defaults_without_a_config_file(tmp_path: Path) -> None:
    limits = load_limits(tmp_path / "missing.toml")
    assert limits == Limits.defaults()
    assert limits.wall_time == DEFAULT_WALL_TIME
    assert limits.jobs == 1
    assert limits.disk is None


def test_plain_numbers_are_seconds_and_bytes() -> None:
    assert parse_limits({"wall_time": 90, "disk": 1000}) == Limits.defaults().__class__(
        ranks=Limits.defaults().ranks, wall_time=90.0, disk=1000, jobs=1
    )


@pytest.mark.parametrize(
    ("text", "size"),
    [("1 kB", 1000), ("1 KiB", 1024), ("2 MiB", 2 * 1024**2), ("1.5 GB", 1_500_000_000)],
)
def test_sizes_take_si_and_iec_units(text: str, size: int) -> None:
    assert parse_limits({"disk": text}).disk == size


@pytest.mark.parametrize("text", ["1 kiB", "1 KB", "1 kb", "-1 MB"])
def test_other_size_spellings_are_refused(text: str) -> None:
    with pytest.raises(ConfigError):
        parse_limits({"disk": text})


def test_config_path_follows_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMSYS_CONFIG", "/x/omsys.toml")
    assert config_path() == Path("/x/omsys.toml")
    monkeypatch.delenv("OMSYS_CONFIG")
    monkeypatch.setenv("XDG_CONFIG_HOME", "/cfg")
    assert config_path() == Path("/cfg/omsys/config.toml")


def test_every_invalid_setting_is_reported() -> None:
    with pytest.raises(ConfigError) as failed:
        parse_limits({"ranks": 0, "wall_time": "3 kg", "disk": "lots", "jobs": True, "rank": 4})
    assert [(i.code, i.pointer) for i in failed.value.issues] == [
        ("config.unknown_key", "/limits/rank"),
        ("config.invalid_value", "/limits/ranks"),
        ("config.invalid_value", "/limits/jobs"),
        ("config.invalid_value", "/limits/wall_time"),
        ("config.invalid_value", "/limits/disk"),
    ]


@pytest.mark.parametrize("value", [-5, "0 s", "-1 h", ".inf"])
def test_wall_time_must_be_positive(value: object) -> None:
    with pytest.raises(ConfigError):
        parse_limits({"wall_time": float("inf") if value == ".inf" else value})


def test_invalid_toml(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as failed:
        load_limits(write_config(tmp_path, "[limits\nranks = 1\n"))
    assert failed.value.issues[0].code == "config.invalid_toml"


def test_limits_must_be_a_table() -> None:
    with pytest.raises(ConfigError):
        parse_limits(3)


def test_resources_within_limits_get_the_wall_time() -> None:
    resources, issues = check_resources(Resources(ranks=2), LIMITS)
    assert issues == []
    assert resources.wall_time == 600.0
    resources, issues = check_resources(Resources(), LIMITS, requested_wall_time=60.0)
    assert (resources.wall_time, issues) == (60.0, [])


def test_over_limit_resources() -> None:
    resources, issues = check_resources(Resources(ranks=4), LIMITS, requested_wall_time=3600.0)
    assert [(i.code, i.pointer) for i in issues] == [
        ("limits.ranks_exceeded", "/resources/ranks"),
        ("limits.wall_time_exceeded", ""),
    ]
    assert resources.wall_time == 600.0


def test_over_limit_run_is_rejected_before_anything_runs(tmp_path: Path) -> None:
    text = CASE + "resources: {ranks: 4}\n"
    result = run(tmp_path, text=text, limits=LIMITS, jobs_directory=tmp_path / "jobs")
    assert result.record["status"] == "refused"
    assert "limits.ranks_exceeded" in [i.code for i in result.issues]
    assert not (result.directory / "mesh").exists()
    assert not (result.directory / "native").exists()


def test_run_within_limits(tmp_path: Path) -> None:
    result = run(tmp_path, limits=LIMITS, jobs_directory=tmp_path / "jobs")
    assert result.ok, result.issues
    assert list((tmp_path / "jobs").glob("job-*.lock")) == []  # the slot was released


def test_disk_limit_stops_the_run(tmp_path: Path) -> None:
    limits = Limits(ranks=1, wall_time=600.0, disk=10, jobs=1)
    result = run(tmp_path, limits=limits, jobs_directory=tmp_path / "jobs")
    assert result.record["status"] == "failed"
    assert [i.code for i in result.issues] == ["limits.disk_exceeded"]
    assert not (result.directory / "native").exists()  # stopped at the first step


def test_disk_limit_stops_the_engine_while_it_runs(tmp_path: Path) -> None:
    limits = Limits(ranks=1, wall_time=600.0, disk=1_000_000, jobs=1)
    start = time.monotonic()
    result = run(tmp_path, "FillingBackend", limits=limits, jobs_directory=tmp_path / "jobs")
    assert time.monotonic() - start < 30  # not the engine's 60 s
    assert [i.code for i in result.issues] == ["limits.disk_exceeded"]
    assert result.record["status"] == "failed"
    stopped = [s for s in result.record["steps"] if s["step"] == "backend.run"]
    assert [s["exit_code"] for s in stopped] == [None]


def test_wall_time_bounds_meshing_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_module, "RUN_GRACE", 0.5)
    limits = Limits(ranks=1, wall_time=1.0, disk=None, jobs=1)
    start = time.monotonic()
    result = run(
        tmp_path,
        limits=limits,
        jobs_directory=tmp_path / "jobs",
        mesher=Component("fake_backend:SlowMesher", ENVIRONMENT),
    )
    assert time.monotonic() - start < 30  # not the mesher's 60 s
    assert [i.code for i in result.issues] == ["runner.timeout"]
    assert result.record["status"] == "failed"


def test_job_slots(tmp_path: Path) -> None:
    limits = Limits(ranks=1, wall_time=1.0, disk=None, jobs=2)
    with job_slot(limits, tmp_path), job_slot(limits, tmp_path):
        with pytest.raises(TooManyJobs) as failed, job_slot(limits, tmp_path):
            pass
        assert failed.value.issue.code == "limits.too_many_jobs"
        assert failed.value.issue.found == "3"
    with job_slot(limits, tmp_path):
        pass  # slots are free again


def test_too_many_jobs_run_is_rejected(tmp_path: Path) -> None:
    with job_slot(LIMITS, tmp_path / "jobs"):
        result = run(tmp_path, limits=LIMITS, jobs_directory=tmp_path / "jobs")
    assert [i.code for i in result.issues] == ["limits.too_many_jobs"]
    assert result.record["status"] == "refused"
    assert not (result.directory / "mesh").exists()


def test_slot_of_a_dead_job_is_freed(tmp_path: Path) -> None:
    # A job in another process that is killed holding its slot.
    script = textwrap.dedent(
        f"""
        import os, sys
        from pathlib import Path
        from omsys.pipeline.internal.limits import Limits, job_slot
        with job_slot(Limits(ranks=1, wall_time=1.0, disk=None, jobs=1), Path({str(tmp_path)!r})):
            os._exit(0)
        """
    )
    subprocess.run([sys.executable, "-c", script], check=True, env=os.environ.copy())
    assert len(list(tmp_path.glob("job-*.lock"))) == 1  # left behind
    with job_slot(Limits(ranks=1, wall_time=1.0, disk=None, jobs=1), tmp_path):
        pass
