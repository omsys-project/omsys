"""Tests for a whole run and its record, run.json (ADR 0014, ADR 0058)."""

import hashlib
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

import omsys.adapters.gmsh  # noqa: F401  (registers the mesh.* codes, as the CLI does)
from omsys.pipeline.internal.limits import Limits
from omsys.pipeline.internal.report import render_report
from omsys.pipeline.internal.run import (
    Component,
    RunDirectoryNotEmpty,
    RunResult,
    run_case,
    run_record_schema,
)
from omsys.pipeline.internal.runner import Environment

HERE = Path(__file__).parent
ENVIRONMENT = Environment("test", variables={"PYTHONPATH": str(HERE)})
MESHER = Component("fake_backend:FakeMesher", ENVIRONMENT)

CASE = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [10 cm, 10 cm]}
mesh: {generator: gmsh, size: 1 cm}
materials: {steel: {conductivity: 45 W/(m*K)}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
    source: {expression: "1e3*x", unit: W/m^3}
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 20 degC}
"""


def run(
    tmp_path: Path,
    backend: str = "FakeBackend",
    text: str = CASE,
    name: str = "run",
    **kwargs: Any,
) -> RunResult:
    case = tmp_path / "case.yaml"
    case.write_text(text, encoding="utf-8")
    kwargs.setdefault("mesher", MESHER)
    return run_case(
        case,
        tmp_path / name,
        backend=Component(f"fake_backend:{backend}", ENVIRONMENT),
        **kwargs,
    )


def written(result: RunResult) -> dict[str, Any]:
    record: dict[str, Any] = json.loads((result.directory / "run.json").read_text("utf-8"))
    Draft202012Validator(run_record_schema()).validate(record)
    assert record == result.record
    report = render_report(record)  # every outcome has its report
    assert (result.directory / "report.md").read_text("utf-8") == report.markdown
    assert (result.directory / "report.html").read_text("utf-8") == report.html
    return record


def test_schema_is_a_valid_json_schema() -> None:
    Draft202012Validator.check_schema(run_record_schema())
    text = files("omsys.pipeline").joinpath("schemas", "run-v1.schema.json").read_text("utf-8")
    assert json.loads(text)["$id"].endswith("/run-v1.schema.json")


def test_successful_run(tmp_path: Path) -> None:
    result = run(tmp_path)
    assert result.ok, result.issues
    record = written(result)
    assert record["record"] == "omsys-run/v1"
    assert record["status"] == "succeeded"
    assert record["analysis"] == "steady"
    assert record["character"] == {
        "body": {
            "physics": "heat_transfer",
            "type": "elliptic",
            "linearity": "linear",
            "symmetric": True,
            "definiteness": "positive_definite",
            "notes": record["character"]["body"]["notes"],
        }
    }
    assert record["case"]["file"] == "case/case.yaml"
    assert (result.directory / "case" / "case.yaml").read_text("utf-8") == CASE
    assert record["case"]["schema"] == "omsys/v0.1"
    assert len(record["case"]["hash"]) == 64
    values = {v["pointer"]: v for v in record["case"]["values"]}
    temperature = values["/physics/body/boundary_conditions/0/value"]
    assert (temperature["as_written"], temperature["si"]) == ("20 degC", pytest.approx(293.15))
    source = values["/physics/body/source"]
    assert source["si"] is None and source["as_written"]["expression"] == "1e3*x"
    assert record["mesh"]["mesher"]["name"] == "fake_mesher"
    assert record["mesh"]["file"] == "mesh/mesh.msh"
    assert record["backend"]["settings"] == {"solver": "none", "chosen_by": "default"}
    assert record["backend"]["native"] == ["native/case.json", "native/mesh.json"]
    assert [e["name"] for e in record["environments"]] == ["omsys", "test"]
    for environment in record["environments"]:
        assert (result.directory / environment["file"]).is_file()
    assert record["results"] == [
        {
            "file": "results/results.vtkhdf",
            "format": "vtkhdf",
            "fields": [
                {
                    "name": "temperature",
                    "physics": "heat_transfer",
                    "location": "point",
                    "dimension": "temperature",
                    "unit": "K",
                }
            ],
        }
    ]
    assert (result.directory / "results" / "results.vtkhdf").is_file()
    steps = [s["step"] for s in record["steps"]]
    assert steps == [
        "backend.capabilities",
        "backend.validate",
        "backend.translate",
        "backend.run",
        "backend.diagnostics",
        "backend.collect",
        "mesher.capabilities",
        "mesher.mesh",
    ]
    for step in record["steps"]:
        assert (result.directory / step["log"]).is_file()


def test_same_case_gives_the_same_record(tmp_path: Path) -> None:
    first, second = run(tmp_path, name="a"), run(tmp_path, name="b")
    one, two = written(first), written(second)
    assert one.pop("volatile") != two.pop("volatile")
    assert one == two


def test_record_holds_no_absolute_paths(tmp_path: Path) -> None:
    for result in (run(tmp_path, name="ok"), run(tmp_path, "FailingBackend", name="failed")):
        stable = dict(written(result))
        stable.pop("volatile")
        assert str(tmp_path) not in json.dumps(stable)
        assert str(Path.home()) not in json.dumps(stable)


def test_invalid_case_is_recorded(tmp_path: Path) -> None:
    result = run(tmp_path, text=CASE.replace("conductivity: 45 W/(m*K)", "conductivity: 45 W"))
    record = written(result)
    assert record["status"] == "invalid"
    assert [i["code"] for i in record["issues"]] == ["units.wrong_dimension"]
    assert record["case"]["hash"] is None and record["analysis"] is None
    assert record["mesh"] is None and record["steps"] == []


def test_unreadable_case_is_recorded(tmp_path: Path) -> None:
    record = written(run(tmp_path, text="schema: [unclosed"))
    assert record["status"] == "invalid"
    assert record["case"]["schema"] is None
    assert [i["code"] for i in record["issues"]] == ["file.invalid_yaml"]


def test_run_over_the_limits_is_refused(tmp_path: Path) -> None:
    text = CASE + "resources: {ranks: 8}\n"
    record = written(
        run(
            tmp_path,
            text=text,
            limits=Limits(ranks=2, wall_time=600.0, disk=None, jobs=1),
            jobs_directory=tmp_path / "jobs",
        )
    )
    assert record["status"] == "refused"
    assert {i["code"] for i in record["issues"]} == {
        "limits.ranks_exceeded",
        "backend.unsupported_resources",
    }
    assert record["backend"]["native"] == []


def test_failed_run_is_recorded_with_relative_paths(tmp_path: Path) -> None:
    record = written(run(tmp_path, "FailingBackend"))
    assert record["status"] == "failed"
    (issue,) = record["issues"]
    assert issue["code"] == "backend.run_failed"
    assert issue["fix"] == "read the log native/engine.log"
    assert record["results"] == []
    assert record["diagnostics"]["converged"] is False


def test_unknown_result_field_fails_the_run(tmp_path: Path) -> None:
    record = written(run(tmp_path, "UnknownFieldBackend"))
    assert record["status"] == "failed"
    assert [(i["code"], i["found"]) for i in record["issues"]] == [("run.unknown_field", "u")]


def test_missing_result_file_fails_the_run(tmp_path: Path) -> None:
    record = written(run(tmp_path, "MissingResultBackend"))
    assert record["status"] == "failed"
    assert [i["code"] for i in record["issues"]] == ["run.missing_result"]


def test_step_failure_is_recorded(tmp_path: Path) -> None:
    record = written(run(tmp_path, "ExitingBackend"))
    assert record["status"] == "failed"
    assert [i["code"] for i in record["issues"]] == ["runner.no_response"]


def test_environment_that_cannot_start_is_recorded(tmp_path: Path) -> None:
    case = tmp_path / "case.yaml"
    case.write_text(CASE, encoding="utf-8")
    result = run_case(
        case,
        tmp_path / "run",
        mesher=MESHER,
        backend=Component("fake_backend:FakeBackend", Environment("gone", python=("false",))),
    )
    record = written(result)
    assert record["status"] == "failed"
    assert [i["code"] for i in record["issues"]] == ["run.environment_unavailable"]


def test_input_files_are_hashed(tmp_path: Path) -> None:
    (tmp_path / "part.geo").write_text("// geometry\n", encoding="utf-8")
    text = CASE.replace(
        "geometry: {shape: rectangle, min: [0, 0], max: [10 cm, 10 cm]}",
        "geometry: {file: part.geo}",
    )
    record = written(run(tmp_path, text=text))
    (entry,) = record["case"]["inputs"]
    assert (entry["pointer"], entry["file"]) == ("/geometry/file", "part.geo")
    assert len(entry["sha256"]) == 64


def test_run_never_reuses_a_directory(tmp_path: Path) -> None:
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "old.txt").write_text("x", encoding="utf-8")
    with pytest.raises(RunDirectoryNotEmpty) as refused:
        run(tmp_path)
    assert refused.value.issue.code == "run.directory_not_empty"
    assert sorted(p.name for p in (tmp_path / "run").iterdir()) == ["old.txt"]


@pytest.mark.parametrize(
    ("change", "path"),
    [
        (lambda r: r.update(extra=1), "extra key"),
        (lambda r: r["results"].append({"file": "/abs", "format": "vtkhdf", "fields": []}), "path"),
        (lambda r: r.update(status="done"), "status"),
    ],
)
def test_schema_rejects_malformed_records(tmp_path: Path, change: Any, path: str) -> None:
    record = written(run(tmp_path))
    change(record)
    assert list(Draft202012Validator(run_record_schema()).iter_errors(record)), path


def test_refused_run_is_never_meshed(tmp_path: Path) -> None:
    record = written(run(tmp_path, text=CASE + "resources: {ranks: 8}\n"))
    assert record["status"] == "refused"
    assert [i["code"] for i in record["issues"]] == ["backend.unsupported_resources"]
    assert record["mesh"] is None
    assert "mesher.mesh" not in [s["step"] for s in record["steps"]]
    assert not (tmp_path / "run" / "mesh").exists()


def test_error_after_collect_fails_the_run(tmp_path: Path) -> None:
    limits = Limits(ranks=2, wall_time=600.0, disk=1_000_000, jobs=1)
    result = run(tmp_path, "BigResultBackend", limits=limits, jobs_directory=tmp_path / "jobs")
    record = written(result)
    assert record["status"] == "failed"
    assert not result.ok
    assert "limits.disk_exceeded" in [i["code"] for i in record["issues"]]


def test_warning_does_not_fail_the_run(tmp_path: Path) -> None:
    text = CASE + "solver: {backend_options: {fake: {anything: 1}}}\n"
    record = written(run(tmp_path, text=text))
    assert record["status"] == "succeeded"
    # The fake backend reports no solves, so its two checks after the solve warn too.
    assert [(i["code"], i["severity"]) for i in record["issues"]] == [
        ("model.not_portable", "warning"),
        ("check.not_checked", "warning"),
        ("check.not_checked", "warning"),
    ]


def test_unexpected_error_is_recorded(tmp_path: Path) -> None:
    record = written(run(tmp_path, "OutsideBackend"))
    assert record["status"] == "failed"
    assert [i["code"] for i in record["issues"]] == ["run.unexpected_error"]


def test_interrupt_is_recorded_then_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import omsys.pipeline.internal.run as module

    def interrupt(*args: Any) -> Any:
        raise KeyboardInterrupt

    monkeypatch.setattr(module, "describe_environment", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path)
    record = json.loads((tmp_path / "run" / "run.json").read_text("utf-8"))
    Draft202012Validator(run_record_schema()).validate(record)
    assert record["status"] == "failed"
    assert [i["code"] for i in record["issues"]] == ["run.interrupted"]


def test_mesher_issues_are_recorded_without_local_paths(tmp_path: Path) -> None:
    records = []
    for parent in ("first", "second/deeper"):
        folder = tmp_path / parent
        folder.mkdir(parents=True)
        case = folder / "case.yaml"
        case.write_text(CASE, encoding="utf-8")
        result = run_case(
            case,
            folder / "run",
            mesher=Component("fake_backend:MissingFileMesher", ENVIRONMENT),
            backend=Component("fake_backend:FakeBackend", ENVIRONMENT),
        )
        record = written(result)
        assert record["status"] == "failed"
        assert record["mesh"] is None
        assert [i["message"] for i in record["issues"]] == ["no geometry file part.step"]
        record.pop("volatile")
        records.append(record)
    assert records[0] == records[1]


def test_relative_paths_are_made_absolute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "case.yaml").write_text(CASE, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    result = run_case(
        Path("case.yaml"),
        Path("runs") / "one",
        mesher=MESHER,
        backend=Component("fake_backend:FakeBackend", ENVIRONMENT),
    )
    assert result.directory == tmp_path / "runs" / "one"
    assert written(result)["status"] == "succeeded"


def test_material_files_are_read_and_hashed(tmp_path: Path) -> None:
    (tmp_path / "lib").mkdir()
    material = b"conductivity: 45 W/(m*K)\n"
    (tmp_path / "lib" / "steel.yaml").write_bytes(material)
    text = CASE.replace(
        "materials: {steel: {conductivity: 45 W/(m*K)}}",
        "materials: {steel: {$ref: lib/steel.yaml}}",
    )
    record = written(run(tmp_path, text=text))
    assert record["status"] == "succeeded"
    (entry,) = record["case"]["inputs"]
    assert entry == {
        "pointer": "/materials/steel/$ref",
        "file": "lib/steel.yaml",
        "sha256": hashlib.sha256(material).hexdigest(),
    }
    inline = written(run(tmp_path, name="inline"))
    assert record["case"]["hash"] == inline["case"]["hash"]  # the material, not where it is


def test_a_missing_material_file_stops_the_run(tmp_path: Path) -> None:
    text = CASE.replace(
        "materials: {steel: {conductivity: 45 W/(m*K)}}",
        "materials: {steel: {$ref: lib/steel.yaml}}",
    )
    record = written(run(tmp_path, text=text))
    assert record["status"] == "invalid"
    assert [(i["code"], i["pointer"]) for i in record["issues"]] == [
        ("material.file_not_found", "/materials/steel/$ref")
    ]


def test_a_backend_issue_about_a_material_file_points_at_its_ref(tmp_path: Path) -> None:
    (tmp_path / "steel.yaml").write_text("conductivity: 45 W/(m*K)\n", encoding="utf-8")
    text = CASE.replace(
        "materials: {steel: {conductivity: 45 W/(m*K)}}", "materials: {steel: {$ref: steel.yaml}}"
    )
    record = written(run(tmp_path, backend="MaterialRefusingBackend", text=text))
    (issue,) = [i for i in record["issues"] if i["code"] == "backend.not_well_posed"]
    assert issue["pointer"] == "/materials/steel/$ref"
    assert "(at /conductivity in the material file steel.yaml)" in issue["message"]


def test_home_folder_is_written_as_a_whole_segment(monkeypatch: pytest.MonkeyPatch) -> None:
    from omsys.model.errors import Issue
    from omsys.pipeline.internal.run import _relative

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/home/ann")))
    issue = Issue("run.unexpected_error", "", "in /home/ann/x and /home/anna/y and /home/ann")
    message = _relative(issue, Path("/runs/r"), Path("/cases")).message
    assert message == "in ~/x and /home/anna/y and ~"
