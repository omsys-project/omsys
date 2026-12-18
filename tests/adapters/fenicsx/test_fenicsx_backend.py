"""What only the FEniCSx backend does: MPI ranks and GAMG (ADR 0057, ADR 0069).

Its results are checked by the benchmarks, in ``tests/adapters/test_benchmarks.py``:
those on two ranks and with time stepping run on FEniCSx alone.
Locally the tests are skipped when the ``gmsh`` or ``fenicsx`` environment is not
installed; in CI they must run.
"""

import json
import tomllib
from pathlib import Path

from engines import (
    FLUX,
    PULL,
    ROOT,
    backend,
    case_from,
    elastic,
    solve,
    square,
)
from jsonschema import Draft202012Validator

from omsys.pipeline.interfaces import manifest_schema


def test_capabilities(tmp_path: Path) -> None:
    manifest = backend("fenicsx", tmp_path).capabilities()
    assert manifest.name == "fenicsx"
    assert manifest.engine.startswith("dolfinx 0.10.")
    assert manifest.physics["heat_transfer"].analyses == ["steady", "transient"]
    support = manifest.physics["linear_elasticity"]
    assert support.analyses == ["steady"]
    assert sorted(support.boundary_conditions) == ["displacement", "pressure", "traction"]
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
    from engines import VALID, run_on

    from omsys.cli import commands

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
