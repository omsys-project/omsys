"""What a run on several domains records of each (ADR 0111)."""

import json
import shutil
from pathlib import Path

import pytest
from engines import run_on

BENCHMARKS = Path(__file__).resolve().parents[2] / "benchmarks"


@pytest.mark.parametrize("engine", ["fenicsx", "mfem"])
def test_each_domain_is_judged_by_its_own_material(engine: str, tmp_path: Path) -> None:
    folder = BENCHMARKS / "linear_elasticity"
    shutil.copy(folder / "compound_cylinder.geo", tmp_path)
    text = (folder / "compound_cylinder.case.yaml").read_text("utf-8")
    # Any stress is above a yield strength this low, and it is the jacket that has it.
    text = text.replace("youngs_modulus: 200 GPa", "youngs_modulus: 200 GPa, yield_strength: 1 TPa")
    text = text.replace("youngs_modulus: 70 GPa", "youngs_modulus: 70 GPa, yield_strength: 1 Pa")
    result = run_on(engine, tmp_path, text)
    assert result.ok, result.issues
    assert sorted(i.code for i in result.issues) == [
        "assumption.below_yield",
        "backend.stress_smoothed",
    ]
    record = json.loads((result.directory / "run.json").read_text("utf-8"))
    made = {a["assumption"]: a for a in record["assumptions"]}
    assert "'jacket'" in made["below_yield"]["reason"]
    assert made["small_strain"]["status"] == "holds"
    assert "' is" not in made["small_displacement"]["reason"]  # it is of the whole body
    assert {c["check"]: c["status"] for c in record["post_solve"]}["balance"] == "passed"


@pytest.mark.parametrize("engine", ["fenicsx", "mfem"])
def test_a_property_is_checked_on_its_own_domain_only(engine: str, tmp_path: Path) -> None:
    folder = BENCHMARKS / "heat_transfer"
    shutil.copy(folder / "layered_wall.geo", tmp_path)
    text = (folder / "layered_wall.case.yaml").read_text("utf-8")

    def brick(formula: str) -> str:
        return text.replace("0.8 W/(m*K)", f'{{expression: "{formula}"}}')

    # Above zero in the brick, which ends at 0.2 m, and not in the insulation.
    result = run_on(engine, tmp_path, brick("0.25 - x"), "fits")
    assert result.ok, result.issues
    result = run_on(engine, tmp_path, brick("0.15 - x"), "leaves")
    assert [(i.code, i.pointer) for i in result.issues] == [
        ("material.out_of_range", "/materials/masonry/conductivity")
    ]
