"""The verification harness on FEniCSx: the shipped benchmarks pass, wrong ones fail (ADR 0062).

Locally skipped when the ``gmsh``, ``fenicsx`` or ``vtk`` environment is not
installed; in CI they must run.
"""

import json
import math
from pathlib import Path
from typing import Any

import pytest
import yaml
from engines import ENGINES, require
from jsonschema import Draft202012Validator
from test_fenicsx_run import FENICSX, GMSH, ROOT, run

from omsys.adapters.fenicsx import FENICSX_BACKEND
from omsys.adapters.gmsh import GMSH_MESHER
from omsys.model.expressions import parse_expression
from omsys.pipeline.internal.fields import l2_error
from omsys.pipeline.internal.run import Component
from omsys.pipeline.internal.verification import VerificationResult, verify_benchmark

SQUARE = ROOT / "benchmarks" / "heat_transfer" / "manufactured_square.yaml"


def verify(tmp_path: Path, **changes: Any) -> VerificationResult:
    """Run the square benchmark with top-level keys changed, its case beside it."""
    data = yaml.safe_load(SQUARE.read_text("utf-8"))
    data.update(changes)
    data["case"] = str(SQUARE.parent / data["case"])
    path = tmp_path / "benchmark.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return verify_benchmark(
        path,
        tmp_path / "runs",
        mesher=Component(GMSH_MESHER, GMSH),
        backend=Component(FENICSX_BACKEND, FENICSX),
    )


@pytest.mark.parametrize("engine", sorted(ENGINES))
def test_shipped_benchmark_passes_through_the_cli(
    engine: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from omsys.cli import main
    from omsys.cli.commands import output_schema

    require(engine)  # every engine passes the shipped benchmark (ADR 0010)

    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    output = str(tmp_path / "runs")
    code = main(["verify", str(SQUARE), "--backend", engine, "-o", output, "--json"])
    document = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    assert code == 0 and document["ok"] is True
    assert document["issues"] == []
    result = document["result"]
    assert result["status"] == "passed"
    assert [level["status"] for level in result["levels"]] == ["succeeded"] * 3
    cells = [level["cells"] for level in result["levels"]]
    assert cells == sorted(cells)
    (rule,) = result["rules"]
    assert rule["status"] == "passed"
    assert len(rule["rates"]) == 2
    assert all(abs(rate - 2) <= 0.1 for rate in rule["rates"]), rule
    errors = rule["errors"]
    for i, rate in enumerate(rule["rates"]):  # the reported rate follows from the errors
        h = math.log(cells[i + 1] / cells[i]) / 2
        assert rate == pytest.approx(math.log(errors[i] / errors[i + 1]) / h)


COARSE = {"pointer": "/mesh/size", "values": [0.125, 0.0625]}


def test_a_wrong_exact_solution_fails(tmp_path: Path) -> None:
    done = verify(tmp_path, refinement=COARSE, exact={"temperature": "1 + 1.1*sin(pi*x)*cos(pi*y)"})
    assert done.result is not None and done.result["status"] == "failed"
    (rule,) = done.result["rules"]
    assert rule["status"] == "failed"
    assert rule["rates"][0] < 1  # the error stays near the 10 % mismatch
    assert [i.code for i in done.issues] == ["verify.rule_failed"]


def test_a_wrong_expected_rate_fails(tmp_path: Path) -> None:
    data = yaml.safe_load(SQUARE.read_text("utf-8"))
    rules = [{**data["rules"][0], "expected": 3}]
    done = verify(tmp_path, refinement=COARSE, rules=rules)
    assert done.result is not None and done.result["status"] == "failed"
    (rule,) = done.result["rules"]
    assert rule["status"] == "failed" and len(rule["rates"]) == 1
    assert "must converge at rate 3 ± 0.1; measured" in done.issues[-1].message


def test_identical_levels_do_not_refine(tmp_path: Path) -> None:
    done = verify(tmp_path, refinement={"pointer": "/mesh/size", "values": [0.125, 0.125]})
    assert done.result is not None and done.result["status"] == "failed"
    assert [i.code for i in done.issues] == ["verify.not_refined", "verify.rule_failed"]
    assert done.result["rules"][0]["rates"] == []


CUBE = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: box, min: [0, 0, 0], max: [1, 1, 1]}
mesh: {generator: gmsh, size: 0.25}
materials: {unit: {conductivity: 1}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: unit
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
      - {boundary: xmax, type: temperature, value: 310 K}
"""


def test_a_tetrahedral_result_is_measured(tmp_path: Path) -> None:
    # T = 300 + 10 x solves this case, and linear elements hold it exactly.
    done = run(tmp_path, CUBE)
    assert done.ok, done.issues
    file = done.directory / done.record["results"][0]["file"]
    measured = l2_error(file, "temperature", parse_expression("300 + 10*x"))
    assert measured.dimension == 3
    assert measured.cells == done.record["mesh"]["cells"]
    assert measured.error < 1e-9
    assert l2_error(file, "temperature", parse_expression("300")).error == pytest.approx(
        10 / math.sqrt(3),
        rel=1e-12,  # the L2 norm of 10 x over the unit cube
    )


def test_two_ranks_measure_the_same_error(tmp_path: Path) -> None:
    text = (SQUARE.parent / "manufactured_square.case.yaml").read_text("utf-8")
    exact = parse_expression("1 + sin(pi*x)*cos(pi*y)")
    errors = []
    for ranks in (1, 2):
        done = run(tmp_path, text + f"resources: {{ranks: {ranks}}}\n", name=f"ranks-{ranks}")
        assert done.ok, done.issues
        messages = [m["text"] for m in done.record["diagnostics"]["messages"]]
        assert f"ran on {ranks} MPI ranks" in messages, messages
        file = done.directory / done.record["results"][0]["file"]
        errors.append(l2_error(file, "temperature", exact).error)
    assert errors[1] == pytest.approx(errors[0], rel=1e-8)
