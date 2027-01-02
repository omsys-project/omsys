"""What only the FEniCSx backend does: MPI ranks and GAMG (ADR 0057, ADR 0069).

Its results are checked by the benchmarks, in ``tests/adapters/test_benchmarks.py``:
those on two ranks and with time stepping run on FEniCSx alone.
Locally the tests are skipped when the ``gmsh`` or ``fenicsx`` environment is not
installed; in CI they must run.
"""

import json
import shutil
import tomllib
from pathlib import Path

import pytest
from engines import (
    ENGINES,
    FLUX,
    GMSH,
    GMSH_MESHER,
    PULL,
    ROOT,
    VALID,
    backend,
    case_from,
    elastic,
    run_on,
    solve,
    square,
)
from jsonschema import Draft202012Validator

from omsys.cli import commands
from omsys.pipeline.interfaces import manifest_schema
from omsys.pipeline.internal.run import Component, RunResult, run_case


def test_capabilities(tmp_path: Path) -> None:
    manifest = backend("fenicsx", tmp_path).capabilities()
    assert manifest.name == "fenicsx"
    assert manifest.engine.startswith("dolfinx 0.11.")
    assert manifest.physics["heat_transfer"].analyses == ["steady", "transient"]
    support = manifest.physics["linear_elasticity"]
    assert support.analyses == ["steady", "transient"]
    assert sorted(support.boundary_conditions) == [
        "displacement",
        "pressure",
        "symmetry",
        "traction",
    ]
    # The published manifest schema accepts what the backend publishes (M2-2).
    Draft202012Validator(manifest_schema()).validate(json.loads(manifest.to_json()))
    # It runs where its pixi environment installs.
    pixi = tomllib.loads((ROOT / "pixi.toml").read_text("utf-8"))
    assert sorted(manifest.platforms) == sorted(pixi["workspace"]["platforms"])


def test_two_ranks_are_reported(tmp_path: Path) -> None:
    run = solve(case_from(square(FLUX, extra="resources: {ranks: 2}")), tmp_path)
    assert run.issues == []
    assert run.diagnostics is not None
    assert "ran on 2 MPI ranks" in [m.text for m in run.diagnostics.messages]


def test_multigrid_converges_quickly_on_two_ranks(tmp_path: Path) -> None:
    extra = (
        "resources: {ranks: 2}\nsolver: {linear: {method: iterative, relative_tolerance: 1e-12}}"
    )
    run = solve(case_from(elastic(PULL, size="0.1", extra=extra)), tmp_path)
    assert run.issues == []
    assert run.diagnostics is not None and run.diagnostics.converged
    iterations = run.diagnostics.convergence[-1].iteration
    assert 0 < iterations <= 15  # GAMG with the rigid-body modes takes 12


def test_two_ranks_solve_the_same_systems_and_their_results_can_be_queried(
    tmp_path: Path,
) -> None:
    """The unknowns are counted over all ranks, and a query reads the gathered result."""

    text = (VALID / "elastic_plate.yaml").read_text("utf-8")
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    one = run_on("fenicsx", tmp_path / "one", text)
    two = run_on("fenicsx", tmp_path / "two", text + "resources: {ranks: 2}\n")
    assert one.ok and two.ok, (one.issues, two.issues)
    assert two.record["diagnostics"]["dofs"] == one.record["diagnostics"]["dofs"]
    assert "ran on 2 MPI ranks" in [m["text"] for m in two.record["diagnostics"]["messages"]]
    answer = commands.query(two.directory, "stats", field="von_mises_stress")
    assert answer.ok, answer.issues
    assert answer.result["nodes"] == two.record["mesh"]["nodes"]


CONFLICT = "backend.conflicting_supports"
SECTOR = (ROOT / "benchmarks/linear_elasticity/cylinder_sector.case.yaml").read_text("utf-8")
ALONG_X = "{boundary: along_x, type: symmetry}"


def sector(tmp_path: Path, condition: str, extra: str = "") -> RunResult:
    """Run the sector of a cylinder with another condition on its side along x."""
    assert ALONG_X in SECTOR
    geometry = "cylinder_sector.geo"
    shutil.copy(ROOT / "benchmarks/linear_elasticity" / geometry, tmp_path / geometry)
    return run_on("fenicsx", tmp_path, SECTOR.replace(ALONG_X, condition) + extra)


@pytest.mark.parametrize(
    "extra", ["", "resources: {ranks: 2}\n", "solver: {linear: {method: iterative}}\n"]
)
def test_planes_of_symmetry_hold_the_load(extra: str, tmp_path: Path) -> None:
    """The balance of forces closes with what each plane supplies."""
    result = sector(tmp_path, ALONG_X, extra)
    assert result.ok, result.issues
    reactions = result.record["diagnostics"]["reactions"]
    assert [r["condition"][-1] for r in reactions] == ["0", "1"]


@pytest.mark.parametrize(
    ("condition", "code", "found"),
    [
        ("{boundary: outside, type: symmetry}", "backend.symmetry_not_flat", "outside"),
        ("{boundary: outside, type: traction, value: {x: 0 Pa}}", "backend.not_well_posed", "("),
        ("{boundary: outside, type: displacement, x: 1 mm, y: 0 mm}", CONFLICT, None),
    ],
)
def test_what_a_plane_of_symmetry_cannot_be(
    condition: str, code: str, found: str | None, tmp_path: Path
) -> None:
    (issue,) = sector(tmp_path, condition).issues
    assert issue.code == code
    assert found is None or (issue.found or "").startswith(found)


VIBRATING = (VALID / "vibrating_plate.yaml").read_text("utf-8")
HELD = "{boundary: xmin, type: displacement, x: 0 m, y: 0 m}"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (HELD, HELD),
        (HELD, "{boundary: xmin, type: traction, value: {x: 0 Pa}}"),  # nothing holds it
        (HELD, "{boundary: xmin, type: symmetry}"),
        (HELD, '{boundary: xmin, type: displacement, x: {expression: "t", unit: m}}'),
        ("step: 0.02 ms", "step: 0.02 ms, scheme: bdf2"),
        ("step: 0.02 ms}", "step: 0.02 ms}\nresources: {ranks: 2}"),
        ("step: 0.02 ms}", "step: 0.02 ms}\n  linear: {method: iterative}"),
    ],
)
def test_the_momentum_of_a_moving_body_balances(old: str, new: str, tmp_path: Path) -> None:
    """The loads, what the conditions supply, and the mass times the acceleration."""
    assert old in VIBRATING
    result = run_on("fenicsx", tmp_path, VIBRATING.replace(old, new))
    assert result.ok, result.issues
    (balance,) = [c for c in result.record["post_solve"] if c["check"] == "balance"]
    assert balance["status"] == "passed"
    assert "inertia" in [t["term"] for t in balance["terms"]]
    fields = [f["name"] for r in result.record["results"] for f in r["fields"]]
    assert fields == ["displacement", "velocity", "stress", "von_mises_stress"]


def test_a_body_that_would_jump_at_the_start_is_refused(tmp_path: Path) -> None:
    moved = "{boundary: xmin, type: displacement, x: 1 mm, y: 0 m}"
    (issue,) = run_on("fenicsx", tmp_path, VIBRATING.replace(HELD, moved)).issues
    assert (issue.code, issue.pointer) == (
        "backend.start_conflict",
        "/physics/plate/boundary_conditions/0",
    )


PLATE = (VALID / "adaptive_plate.yaml").read_text("utf-8")


@pytest.mark.parametrize("extra", ["", "scheme: crank_nicolson", "start: 1 min"])
def test_steps_that_adapt_are_recorded_and_stop_at_the_output_times(
    extra: str, tmp_path: Path
) -> None:
    result = run_on("fenicsx", tmp_path, PLATE.replace("step: 1 s", f"step: 1 s\n    {extra}"))
    assert result.ok, result.issues
    record = result.record
    (balance,) = [c for c in record["post_solve"] if c["check"] == "balance"]
    assert balance["status"] == "passed"
    assert record["diagnostics"]["last_steps"] == "native/last_steps"
    taken = [s for s in record["diagnostics"]["steps"] if s["accepted"]]
    assert all(s["error"] <= 2 for s in taken)
    start = 60 if extra.startswith("start") else 0
    ends = {s["time"] for s in taken}
    assert {t for t in range(start + 120, 601, 120)} | {600} <= ends
    answer = commands.query(result.directory, "stats", field="temperature", time=start + 120.0)
    assert answer.ok, answer.issues


def test_a_step_that_would_be_too_short_stops_the_run(tmp_path: Path) -> None:
    text = PLATE.replace("tolerance: 2 K", "tolerance: 1e-6 K, min_step: 0.5 s")
    (issue,) = run_on("fenicsx", tmp_path, text).issues
    assert (issue.code, issue.pointer) == ("backend.step_too_short", "/solver/time/adaptive")


def test_steps_that_adapt_keep_no_checkpoints(tmp_path: Path) -> None:
    text = PLATE.replace("step: 1 s", "step: 1 s\n    checkpoints: {every: 2 min}")
    issues = run_on("fenicsx", tmp_path, text).issues
    assert [(i.code, i.pointer) for i in issues if i.severity == "error"] == [
        ("backend.unsupported_time_stepping", "/solver/time/checkpoints")
    ]


def test_a_checkpoint_of_another_mesh_is_refused_by_the_solver(tmp_path: Path) -> None:
    text = (VALID / "checkpoints.yaml").read_text("utf-8")
    earlier = run_on("fenicsx", tmp_path, text, "one")
    assert earlier.ok, earlier.issues
    assert earlier.record["checkpoint"]["time"] == 60
    kept = [p.name for p in (earlier.directory / "native/checkpoint").iterdir()]
    assert kept == ["at-60-s.npz"]  # the latest only
    mesh = earlier.directory / earlier.record["mesh"]["file"]
    mesh.write_bytes(mesh.read_bytes() + b"\n")
    later = tmp_path / "two.yaml"
    later.write_text(text.replace("end: 1 min", "end: 2 min"), "utf-8")
    refused = run_case(
        later,
        tmp_path / "two",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(*ENGINES["fenicsx"]),
        continues=earlier.directory,
    )
    assert [i.code for i in refused.issues] == ["backend.checkpoint_mismatch"]


END = "x: -2 m, y: 1 m"
RUBBER = (VALID / "rubber_plate.yaml").read_text("utf-8")


@pytest.mark.parametrize(
    "extra", ["", "resources: {ranks: 2}", "solver: {linear: {method: iterative}}"]
)
def test_a_rubber_body_squeezed_far_is_in_balance(extra: str, tmp_path: Path) -> None:
    text = RUBBER.replace("x: 0.5 m", "x: -0.6 m") + extra
    result = run_on("fenicsx", tmp_path, text)
    assert result.ok, result.issues
    (balance,) = [c for c in result.record["post_solve"] if c["check"] == "balance"]
    assert balance["status"] == "passed"


def test_a_strip_bent_over_has_its_load_raised(tmp_path: Path) -> None:
    """Moved at once, the end would turn elements inside out."""
    text = RUBBER.replace("max: [1 m, 1 m]", "max: [5 m, 0.2 m]")
    text = text.replace("size: 0.25 m", "size: 0.1 m, order: 2").replace("x: 0.5 m, y: 0 m", END)
    text = text.replace("      - {boundary: ymin, type: symmetry}\n", "")
    result = run_on("fenicsx", tmp_path, text.replace("value: 10 kPa", "value: 0 Pa"))
    assert result.ok, result.issues
    texts = [m["text"] for m in result.record["diagnostics"]["messages"]]
    assert any(t.startswith("the load was raised in") for t in texts)


def test_a_load_without_equilibrium_says_how_far_it_got(tmp_path: Path) -> None:
    text = RUBBER.replace("value: 10 kPa", "value: -5 MPa")
    (issue,) = run_on("fenicsx", tmp_path, text).issues
    assert (issue.code, issue.pointer) == ("backend.solver_failed", "/physics/plate")
    assert "of the load" in issue.message and issue.fix


YIELDING = (VALID / "yielding_plate.yaml").read_text("utf-8")


@pytest.mark.parametrize(
    "extra", ["", "resources: {ranks: 2}", "solver: {linear: {method: iterative}}"]
)
def test_a_body_that_yields_is_in_balance(extra: str, tmp_path: Path) -> None:
    text = YIELDING + extra
    if extra.startswith("solver"):
        text = YIELDING.replace("solver:\n", "solver:\n  linear: {method: iterative}\n")
    result = run_on("fenicsx", tmp_path, text)
    assert result.ok, result.issues
    (balance,) = [c for c in result.record["post_solve"] if c["check"] == "balance"]
    assert balance["status"] == "passed"
    measured = {a["assumption"]: a["status"] for a in result.record["assumptions"]}
    assert set(measured) == {"small_displacement", "small_plastic_strain"}


def test_a_load_past_the_limit_is_refused(tmp_path: Path) -> None:
    text = YIELDING.replace("hardening_modulus: 2 GPa", "hardening_modulus: 0 Pa")
    text = text.replace(
        'type: pressure, value: {expression: "10*t"',
        'type: traction, value: {y: {expression: "-900*t"',
    )
    text = text.replace('"-900*t", unit: MPa}', '"-900*t", unit: MPa}}')
    (issue,) = run_on("fenicsx", tmp_path, text).issues
    assert (issue.code, issue.pointer) == ("backend.solver_failed", "/physics/plate")
    assert "no equilibrium was found at" in issue.message


def test_a_body_that_yields_must_be_held(tmp_path: Path) -> None:
    """Unlike an elastic body in time, it has no inertia."""
    text = YIELDING.replace("x: 0 m, y: 0 m", "x: 0 m")
    (issue,) = run_on("fenicsx", tmp_path, text).issues
    assert issue.code == "backend.not_well_posed"
