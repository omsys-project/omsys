"""Whole runs on FEniCSx: run.json, and results that VTK's own reader opens (ADR 0058).

Locally skipped when the ``gmsh``, ``fenicsx`` or ``vtk`` environment is not
installed; in CI they must run.
"""

import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from engines import ENGINES, GMSH, ROOT, VALID, open_with_vtk, require, run_on
from jsonschema import Draft202012Validator

from omsys.adapters.fenicsx import FENICSX_BACKEND
from omsys.adapters.gmsh import GMSH_MESHER
from omsys.pipeline.internal.run import Component, RunResult, run_case


@pytest.fixture(autouse=True)
def _environments() -> None:
    require("fenicsx", "gmsh", "vtk")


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
    return run_on("fenicsx", tmp_path, text, name)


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
    if steps > 1:
        assert seen["times"] == pytest.approx([0, 15, 30, 45, 60])


def test_record_of_a_transient_run(tmp_path: Path) -> None:
    record = run(tmp_path, TRANSIENT).record
    assert record["analysis"] == "transient"
    assert record["character"]["plate"]["type"] == "parabolic"
    assert record["backend"]["name"] == "fenicsx"
    assert record["backend"]["engine"].startswith("dolfinx 0.11.")
    settings = record["backend"]["settings"]
    assert settings["linear_solver"]["method"] == "direct"
    assert settings["linear_solver"]["chosen_by"] == "character"  # ADR 0080
    assert settings["petsc_options"]["pc_factor_mat_solver_type"] == "mumps"
    assert settings["time"] == {
        "scheme": "bdf2",
        "start": 0.0,
        "end": 60.0,
        "step": 15.0,
        "steps": 4,
        "first_step": "implicit_euler",
        "chosen_by": "case",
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


SWEEP = {
    # Each valid example case, run for real: a result, or a coded refusal or failure,
    # never an engine crash.
    "expression_forms.yaml": ("succeeded", []),
    "manufactured_solution.yaml": ("succeeded", []),
    "transient_plate.yaml": ("succeeded", ["backend.setting_not_used"]),
    "parameters.yaml": ("succeeded", ["backend.setting_not_used"]),
    "unit_square.yaml": ("succeeded", []),
    "elastic_symmetry.yaml": ("succeeded", []),
    "adaptive_plate.yaml": ("succeeded", []),
    "checkpoints.yaml": ("succeeded", []),
    "rubber_plate.yaml": ("succeeded", []),
    "yielding_plate.yaml": ("succeeded", []),
    "template.yaml": ("succeeded", []),
    "two_tanks.yaml": ("succeeded", []),
    "weak_form_plate.yaml": ("succeeded", ["check.not_checked"]),
    "vibrating_plate.yaml": ("succeeded", []),
    "combined_shapes.yaml": ("succeeded", []),
    "material_file.yaml": ("succeeded", []),
    "lid_driven_cavity.yaml": ("refused", ["backend.unsupported_physics"]),
    "buoyant_channel.yaml": ("refused", ["backend.unsupported_physics"]),
    "flow_in_a_box.yaml": ("refused", ["backend.unsupported_physics"]),
    "heated_channel.yaml": ("refused", ["backend.unsupported_physics"]),
    "coupled_plates.yaml": ("failed", ["mesh.file_not_found"]),
    "coupled_one_way.yaml": ("failed", ["mesh.file_not_found"]),
    "coupled_as_one.yaml": ("failed", ["mesh.file_not_found"]),
    "coupled_flow_and_solid.yaml": ("refused", ["backend.unsupported_physics"]),
    "minimal.json": ("refused", ["backend.not_well_posed"]),
    "domain_materials.yaml": ("failed", ["mesh.file_not_found"]),
    "elastic_plate.yaml": ("succeeded", []),
    "elastic_cube.yaml": ("succeeded", []),
    "elastic_expansion_without_temperature.yaml": ("succeeded", []),
    "elastic_heated_by_a_block.yaml": ("succeeded", []),
    "elastic_thermal_expansion.yaml": ("succeeded", []),
    "property_forms.yaml": ("succeeded", []),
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
        backend=Component(FENICSX_BACKEND, ENGINES["fenicsx"][1]),
    )
    status, codes = SWEEP[name]
    assert (result.record["status"], [i.code for i in result.issues]) == (status, codes)


FORM = """
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 0.25}
physics:
  body:
    type: weak_form
    region: domain
    quantity: temperature
    coefficients: {q: 100 W/m^3, h: 1 W/(m^3*K), a: 1 K, L: 1 m}
    integrals:
      - {over: domain, integrand: "%s - a/a*L/L*q*v"}
"""


@pytest.mark.parametrize(
    ("term", "code", "pointer"),
    [
        ("h*(u - u)*v", "backend.not_well_posed", "/physics/body/integrals"),
        ("0*h*u*v", "backend.not_well_posed", "/physics/body/integrals"),
        ("0*h/a*u^2*v", "backend.not_well_posed", "/physics/body/integrals"),
        ("h/a*u^2*v", "backend.solver_failed", "/solver/nonlinear"),
        ("h*u*v*sqrt(-1)", "backend.non_finite_value", "/physics/body/integrals/0/integrand"),
        ("h*u*v*(-1)^0.5", "backend.non_finite_value", "/physics/body/integrals/0/integrand"),
        ("h*u*v*log(x/L - 2)", "backend.not_well_posed", "/physics/body/integrals"),
    ],
)
def test_a_weak_form_without_one_solution_ends_with_a_code(
    term: str, code: str, pointer: str, tmp_path: Path
) -> None:
    """No number is reported where the form does not determine one (ADR 0129)."""
    case = tmp_path / "form.yaml"
    case.write_text(FORM % term, encoding="utf-8")
    result = run_case(
        case,
        tmp_path / "run",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(FENICSX_BACKEND, ENGINES["fenicsx"][1]),
    )
    found = [(i.code, i.pointer) for i in result.issues if i.severity == "error"]
    assert (result.record["status"], found) == ("failed", [(code, pointer)])


def test_a_coupling_that_does_not_converge_says_in_which_step(tmp_path: Path) -> None:
    """preCICE stops both solvers there, and its message is in an engine's log only."""
    require("precice", "gmsh")
    folder = ROOT / "benchmarks" / "coupled"
    shutil.copy(folder / "two_slabs.geo", tmp_path)
    text = (folder / "strong_slabs.case.yaml").read_text("utf-8")
    case = tmp_path / "slabs.yaml"
    case.write_text(
        text.replace("strength: strong", "strength: strong\n    advanced: {max_iterations: 2}"),
        "utf-8",
    )
    result = run_case(
        case,
        tmp_path / "run",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(FENICSX_BACKEND, ENGINES["fenicsx"][1]),
    )
    assert result.record["status"] == "failed"
    (issue,) = [i for i in result.issues if i.code == "run.coupling_not_converged"]
    assert "time step 1 of 4" in issue.message
    assert result.record["coupling"]["steps_done"] == 0


@pytest.mark.parametrize(
    ("old", "new", "pointers"),
    [
        ("{point: [1, 0]", "{point: [2, 0]", ["/coupling/contact/interface"]),
        ("{boundary: cold,", "{boundary: hot,", ["/physics/a/boundary_conditions/0/boundary"]),
    ],
    ids=["interface", "condition"],
)
def test_one_system_joins_its_blocks_on_the_interface_only(
    old: str, new: str, pointers: list[str], tmp_path: Path
) -> None:
    result = as_one(tmp_path, (old, new))
    assert result.record["status"] == "refused"
    found = [(i.code, i.pointer) for i in result.issues if i.severity == "error"]
    assert found == [("mesh.blocks_do_not_fit", p) for p in pointers]


def test_blocks_that_start_apart_start_at_the_mean_where_they_meet(tmp_path: Path) -> None:
    result = as_one(tmp_path, ('"290 + 20*x"', '"300 + 20*x"'))
    assert result.record["status"] == "succeeded", result.issues
    record = result.record
    messages = [m["text"] for m in record["diagnostics"]["messages"] if m["severity"] == "warning"]
    assert any("10 K apart where they meet" in text for text in messages)
    # one balance for both blocks, and one set of results
    balances = [c for c in record["post_solve"] if c["check"] == "balance"]
    assert [(c["physics"], c["status"]) for c in balances] == [(None, "passed")]
    assert record["blocks"] is None
    assert record["coupling"]["strategy"] == "monolithic"
    joined = [s for s in record["problem"]["statement"] if "solved as one system" in s]
    assert len(joined) == 1


def as_one(tmp_path: Path, change: tuple[str, str]) -> RunResult:
    """Run the benchmark of two blocks solved as one system, with a change to its case."""
    require("gmsh", "fenicsx")
    folder = ROOT / "benchmarks" / "coupled"
    shutil.copy(folder / "two_slabs.geo", tmp_path)
    text = (folder / "joined_slabs.case.yaml").read_text("utf-8")
    assert text.count(change[0]) == 1
    case = tmp_path / "slabs.yaml"
    case.write_text(text.replace(*change), "utf-8")
    return run_case(
        case,
        tmp_path / "run",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(FENICSX_BACKEND, ENGINES["fenicsx"][1]),
    )


def test_scripted_mcp_session_calls_every_tool(tmp_path: Path) -> None:
    """The scripted MCP session of ADR 0044: `omsys mcp` over stdio, every tool, real runs."""
    require("mfem")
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
        ("run", {"case": str(elastic), "backend": "mfem"}),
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
    elastic_run = documents[7]["result"]  # linear elasticity on MFEM, through MCP too
    assert elastic_run["status"] == "succeeded"
    elastic_record = json.loads((Path(elastic_run["directory"]) / "run.json").read_text("utf-8"))
    fields = [f["name"] for file in elastic_record["results"] for f in file["fields"]]
    assert fields == ["displacement", "stress", "von_mises_stress"]
