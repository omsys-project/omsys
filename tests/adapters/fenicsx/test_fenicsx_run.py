"""Whole runs on FEniCSx: run.json, and results that VTK's own reader opens (ADR 0058).

Locally skipped when the ``gmsh``, ``fenicsx`` or ``vtk`` environment is not
installed; in CI they must run.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.adapters.fenicsx import (
    FENICSX_BACKEND,
    fenicsx_environment_python,
    fenicsx_environment_variables,
)
from omsys.adapters.gmsh import GMSH_MESHER, gmsh_environment_python
from omsys.pipeline.internal.run import Component, RunResult, run_case, run_record_schema
from omsys.pipeline.internal.runner import Environment

# Every FEniCSx process these tests start, directly or through the runner, gets
# the environment's MPI settings (ADR 0057).
os.environ.update(fenicsx_environment_variables())

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
FENICSX = Environment("fenicsx", python=tuple(fenicsx_environment_python()))
GMSH = Environment("gmsh", python=tuple(gmsh_environment_python()))
VTK_PYTHON = ROOT / ".pixi" / "envs" / "vtk" / "bin" / "python"


def _import_error(python: list[str], module: str) -> str | None:
    """Return why ``module`` cannot be imported with ``python``, or None when it can."""
    try:
        completed = subprocess.run(
            [*python, "-c", f"import {module}"], capture_output=True, check=False, text=True
        )
    except OSError as err:
        return f"{python[0]}: {err}"
    if completed.returncode == 0:
        return None
    return f"import {module} with {python[0]} exited {completed.returncode}: {completed.stderr}"


_MISSING = [
    error
    for error in (
        _import_error(list(FENICSX.python), "dolfinx"),
        _import_error(list(GMSH.python), "gmsh"),
        _import_error([str(VTK_PYTHON)], "vtkmodules"),
    )
    if error is not None
]
if _MISSING:
    if os.environ.get("CI"):
        raise RuntimeError(
            "the fenicsx, gmsh and vtk environments are required in CI:\n" + "\n".join(_MISSING)
        )
    pytest.skip("the fenicsx, gmsh or vtk environment is not installed", allow_module_level=True)


STEADY = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [10 cm, 5 cm]}
mesh: {generator: gmsh, size: 1 cm}
materials: {steel: {conductivity: 45 W/(m*K), density: 7850 kg/m^3, specific_heat: 460 J/(kg*K)}}
physics:
  plate:
    type: heat_transfer
    region: domain
    material: steel
    initial_temperature: 20 degC
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 100 degC}
      - {boundary: xmax, type: convection, coefficient: 25 W/(m^2*K), ambient: 20 degC}
"""
TRANSIENT = STEADY + "solver: {time: {end: 1 min, step: 15 s, scheme: bdf2}}\n"


def run(tmp_path: Path, text: str, name: str = "run") -> RunResult:
    case = tmp_path / "case.yaml"
    case.write_text(text, encoding="utf-8")
    result = run_case(
        case,
        tmp_path / name,
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(FENICSX_BACKEND, FENICSX),
    )
    record = json.loads((result.directory / "run.json").read_text("utf-8"))
    Draft202012Validator(run_record_schema()).validate(record)
    assert (result.directory / "report.md").is_file()
    assert (result.directory / "report.html").is_file()
    return result


def open_with_vtk(path: Path) -> dict[str, Any]:
    command = [str(VTK_PYTHON), "-I", str(HERE / "read_with_vtk.py"), str(path)]
    out = subprocess.run(command, capture_output=True, check=True, text=True).stdout
    data: dict[str, Any] = json.loads(out)
    return data


@pytest.mark.parametrize(
    ("text", "steps"),
    [(STEADY, 1), (TRANSIENT, 5), (STEADY + "resources: {ranks: 2}\n", 1)],
    ids=["steady", "transient", "two-ranks"],
)
def test_results_open_with_vtk(text: str, steps: int, tmp_path: Path) -> None:
    result = run(tmp_path, text)
    assert result.ok, result.issues
    record = result.record
    (file,) = record["results"]
    assert [f["name"] for f in file["fields"]] == ["temperature"]
    assert file["fields"][0]["unit"] == "K"
    seen = open_with_vtk(result.directory / file["file"])
    assert len(seen["steps"]) == steps
    for step in seen["steps"]:
        assert step["arrays"] == ["temperature"]
        assert step["points"] == record["mesh"]["nodes"]
        assert step["cells"] == record["mesh"]["cells"]
        low, high = step["range"]
        assert low >= 293.15 - 1e-6 and high <= 373.15 + 1e-6  # maximum principle
    if steps > 1:
        assert seen["times"] == pytest.approx([0, 15, 30, 45, 60])


@pytest.mark.parametrize("name", ["elastic_plate.yaml", "elastic_cube.yaml"])
def test_elasticity_results_open_with_vtk(name: str, tmp_path: Path) -> None:
    result = run(tmp_path, (ROOT / "tests/model/cases/valid" / name).read_text("utf-8"))
    assert result.ok, result.issues
    record = result.record
    seen = {}
    for file in record["results"]:
        (field,) = file["fields"]
        (step,) = open_with_vtk(result.directory / file["file"])["steps"]
        assert step["arrays"] == [field["name"]]
        assert step["points"] == record["mesh"]["nodes"]
        seen[field["name"]] = (step["components"][0], field["unit"])
    # Vectors have three components and the stress nine, in 2D as in 3D (ADR 0066).
    assert seen == {"displacement": (3, "m"), "stress": (9, "Pa"), "von_mises_stress": (1, "Pa")}


def test_case_without_source_or_flux_solves(tmp_path: Path) -> None:
    # Only a fixed temperature and insulated sides: the right-hand side is empty, and
    # the exact solution is that temperature everywhere.
    text = STEADY.replace(
        "      - {boundary: xmax, type: convection, coefficient: 25 W/(m^2*K), ambient: 20 degC}\n",
        "",
    )
    result = run(tmp_path, text)
    assert result.ok, result.issues
    (step,) = open_with_vtk(result.directory / result.record["results"][0]["file"])["steps"]
    assert step["range"] == pytest.approx([373.15, 373.15], abs=1e-9)


def test_record_of_a_transient_run(tmp_path: Path) -> None:
    record = run(tmp_path, TRANSIENT).record
    assert record["analysis"] == "transient"
    assert record["character"]["plate"]["type"] == "parabolic"
    assert record["backend"]["name"] == "fenicsx"
    assert record["backend"]["engine"].startswith("dolfinx 0.10.")
    settings = record["backend"]["settings"]
    assert settings["linear_solver"]["method"] == "direct"
    assert settings["linear_solver"]["chosen_by"] == "default"
    assert settings["petsc_options"]["pc_factor_mat_solver_type"] == "mumps"
    assert settings["time"] == {
        "scheme": "bdf2",
        "start": 0.0,
        "end": 60.0,
        "step": 15.0,
        "steps": 4,
        "first_step": "implicit_euler",
    }
    assert [e["name"] for e in record["environments"]] == ["omsys", "gmsh", "fenicsx"]
    assert record["diagnostics"]["converged"] is True
    assert "timings" not in record["diagnostics"]
    assert set(record["volatile"]["timings"]) >= {"solve"}


def test_report_of_a_transient_run(tmp_path: Path) -> None:
    result = run(tmp_path, TRANSIENT)
    record = result.record
    markdown = (result.directory / "report.md").read_text("utf-8")
    assert f"```text\n{record['formulation']['plate']['equation']}\n```" in markdown
    assert "| `time.scheme` | `bdf2` |" in markdown
    # Every number the report shows is the record's, written exactly.
    history = record["diagnostics"]["convergence"]
    assert history
    for row in history:
        time = "—" if row.get("time") is None else repr(row["time"])
        assert f"| {row['iteration']} | {time} | {row['residual']!r} |" in markdown
    for value in record["case"]["values"]:
        if value["si"] is not None:
            assert f"| `{value['si']!r}` |" in markdown


ITERATIVE = STEADY + (
    "resources: {ranks: 2}\nsolver: {linear: {method: iterative, relative_tolerance: 1e-10}}\n"
)


@pytest.mark.parametrize("text", [STEADY, ITERATIVE], ids=["direct", "iterative-two-ranks"])
def test_same_case_gives_the_same_record(text: str, tmp_path: Path) -> None:
    first, second = run(tmp_path, text, "a"), run(tmp_path, text, "b")
    one, two = first.record, second.record
    one.pop("volatile")
    two.pop("volatile")
    assert one == two
    reports = [(r.directory / "report.md").read_text("utf-8") for r in (first, second)]
    assert reports[0].split("## Timing")[0] == reports[1].split("## Timing")[0]


@pytest.mark.parametrize("name", ["transient", "elastic_plate.yaml"])
def test_cli_runs_a_case_with_fenicsx(
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from omsys.cli import main
    from omsys.cli.commands import output_schema

    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    text = TRANSIENT if name == "transient" else (VALID / name).read_text("utf-8")
    (tmp_path / "case.yaml").write_text(text, encoding="utf-8")

    def call(*argv: str) -> tuple[int, dict[str, Any]]:
        code = main([*argv, "--json"])
        document: dict[str, Any] = json.loads(capsys.readouterr().out)
        Draft202012Validator(output_schema()).validate(document)
        return code, document

    code, document = call("backends")
    assert code == 0
    (fenicsx,) = [b for b in document["result"]["backends"] if b["name"] == "fenicsx"]
    assert fenicsx["available"] is True
    assert "heat_transfer" in fenicsx["manifest"]["physics"]

    code, document = call("check", "case.yaml", "--backend", "fenicsx")
    assert code == 0, document["issues"]
    assert document["result"]["backend"] == {"name": "fenicsx", "accepted": True}

    code, document = call("run", "case.yaml", "--backend", "fenicsx")
    assert code == 0, document["issues"]
    result = document["result"]
    directory = Path(result["directory"])
    assert directory.is_absolute()
    record = json.loads((directory / result["record"]).read_text("utf-8"))
    assert record["status"] == result["status"] == "succeeded"
    assert (directory / result["report"]["markdown"]).is_file()
    assert (directory / result["report"]["html"]).is_file()


VALID = ROOT / "tests" / "model" / "cases" / "valid"
SWEEP = {
    # Each valid example case, run for real: a result, or a coded refusal or failure,
    # never an engine crash.
    "expression_forms.yaml": ("succeeded", []),
    "manufactured_solution.yaml": ("succeeded", []),
    "transient_plate.yaml": ("succeeded", ["backend.setting_not_used"]),
    "parameters.yaml": ("succeeded", ["backend.setting_not_used"]),
    "unit_square.yaml": ("succeeded", []),
    "material_file.yaml": ("succeeded", []),
    "minimal.json": ("refused", ["backend.not_well_posed"]),
    "elastic_plate.yaml": ("succeeded", []),
    "elastic_cube.yaml": ("succeeded", []),
    "exponent_numbers.yaml": ("refused", ["backend.not_well_posed"]),
    "existing_mesh.yaml": ("failed", ["mesh.file_not_found"]),
    "plate_step.yaml": ("failed", ["mesh.file_not_found"]),
    "unit_cube_with_regions.yaml": (
        "failed",
        ["mesh.empty_selection", "mesh.empty_selection", "reference.unknown_region"],
    ),
}


def test_sweep_covers_every_valid_case() -> None:
    assert sorted(SWEEP) == sorted(p.name for p in VALID.iterdir())


@pytest.mark.parametrize("name", sorted(SWEEP))
def test_valid_case_runs_or_is_refused_with_codes(name: str, tmp_path: Path) -> None:
    case = tmp_path / "valid" / name
    case.parent.mkdir()
    case.write_bytes((VALID / name).read_bytes())
    shutil.copytree(VALID.parent / "materials", tmp_path / "materials")  # material files
    result = run_case(
        case,
        tmp_path / "run",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(FENICSX_BACKEND, FENICSX),
    )
    status, codes = SWEEP[name]
    assert (result.record["status"], [i.code for i in result.issues]) == (status, codes)


def test_scripted_mcp_session_calls_every_tool(tmp_path: Path) -> None:
    """The scripted MCP session of ADR 0044: `omsys mcp` over stdio, every tool, a real run."""
    import sys

    import anyio
    from mcp import Client, StdioServerParameters

    from omsys.cli.commands import output_schema
    from omsys.cli.mcp import TOOL_NAMES

    case = tmp_path / "case.yaml"
    case.write_text(STEADY, encoding="utf-8")
    elastic = tmp_path / "elastic.yaml"
    elastic.write_bytes((VALID / "elastic_plate.yaml").read_bytes())
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "omsys.cli", "mcp"],
        cwd=str(tmp_path),
        env={
            **os.environ,
            "OMSYS_CONFIG": str(tmp_path / "no-config.toml"),
            "XDG_STATE_HOME": str(tmp_path / "state"),
        },
    )
    calls: list[tuple[str, dict[str, Any]]] = [
        ("errors", {}),
        ("schema", {"name": "case"}),
        ("catalog", {"name": "heat_transfer"}),
        ("backends", {}),
        ("check", {"case": str(case), "backend": "fenicsx"}),
        ("run", {"case": str(case), "backend": "fenicsx"}),
        (
            "verify",
            {
                "benchmark": str(ROOT / "benchmarks/heat_transfer/manufactured_square.yaml"),
                "backend": "fenicsx",
            },
        ),
        ("run", {"case": str(elastic), "backend": "fenicsx"}),
    ]

    async def go() -> tuple[list[str], list[dict[str, Any]]]:
        async with Client(server, read_timeout_seconds=600) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            documents = []
            for name, arguments in calls:
                result = await client.call_tool(name, arguments)
                assert result.structured_content is not None
                documents.append(result.structured_content)
            directory = documents[5]["result"]["directory"]  # the run's
            result = await client.call_tool("report", {"directory": directory})
            assert result.structured_content is not None
            documents.append(result.structured_content)
            return names, documents

    names, documents = anyio.run(go)
    assert sorted(names) == sorted(TOOL_NAMES)
    assert [d["command"] for d in documents] == [*[c for c, _ in calls], "report"]
    for document in documents:
        Draft202012Validator(output_schema()).validate(document)
        assert document["ok"] is True, document["issues"]
    run = documents[5]["result"]
    assert run["status"] == "succeeded"
    verified = documents[6]["result"]
    assert verified["status"] == "passed"
    assert Path(verified["directory"]).parent == tmp_path / "runs"
    assert [rule["status"] for rule in verified["rules"]] == ["passed"]
    assert Path(run["directory"]).parent == tmp_path / "runs"
    record = json.loads((Path(run["directory"]) / "run.json").read_text("utf-8"))
    assert record["status"] == "succeeded"
    assert record["backend"]["name"] == "fenicsx"
    elastic_run = documents[7]["result"]  # linear elasticity, through MCP too
    assert elastic_run["status"] == "succeeded"
    elastic_record = json.loads((Path(elastic_run["directory"]) / "run.json").read_text("utf-8"))
    fields = [f["name"] for file in elastic_record["results"] for f in file["fields"]]
    assert fields == ["displacement", "stress", "von_mises_stress"]
