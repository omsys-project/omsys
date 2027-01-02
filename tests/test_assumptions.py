"""The assumptions of a model, checked in the results (ADR 0105), by command line and MCP.

The fake backends write fixture values, which nothing computes: these tests check which
assumption is reported, with what code, and not any engine.
"""

from pathlib import Path
from typing import Any

import pytest

from omsys.cli import components
from omsys.pipeline.internal.run import Component
from test_cli import BALANCED, FAKES, call, fakes  # noqa: F401  (a fixture)
from test_mcp import session

STRETCHED = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 1}
materials: {rubber: {youngs_modulus: 1 Pa, poisson_ratio: 0.3%s}}
physics:
  body:
    type: linear_elasticity
    region: domain
    material: rubber
    plane: stress
    boundary_conditions:
      - {boundary: xmin, type: displacement, x: 0 m, y: 0 m}
      - {boundary: xmax, type: traction, value: {x: 0.5 Pa}}
"""


def use(monkeypatch: pytest.MonkeyPatch, backend: str) -> None:
    fake = {"fake": Component(f"fake_backend:{backend}", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(fake))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SquareMesher", FAKES))


def found(document: dict[str, Any]) -> dict[str, str]:
    return {a["assumption"]: a["status"] for a in document["result"]["assumptions"]}


def codes(document: dict[str, Any]) -> list[str]:
    return sorted(i["code"] for i in document["issues"] if i["code"].startswith("assumption."))


def test_a_body_stretched_too_far_is_reported(
    fakes: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    use(monkeypatch, "StretchedBackend")
    (fakes / "case.yaml").write_text(STRETCHED % ", yield_strength: 0.1 Pa", encoding="utf-8")
    _, document = call(capsys, "run", "case.yaml", "-o", "run")
    expected = ["below_yield", "small_displacement", "small_strain"]
    assert found(document) == dict.fromkeys(expected, "may_not_hold")
    assert codes(document) == [f"assumption.{name}" for name in expected]
    assert all(i["severity"] == "warning" for i in document["issues"])
    assert document["result"]["status"] == "succeeded"
    assert "may not hold" in (fakes / "run" / "report.md").read_text("utf-8")

    _, document = call(capsys, "query", "run", "checks")
    for row in document["result"]["assumptions"]:
        assert row["value"] > row["limit"] and row["source"]


def test_the_expansion_with_the_temperature_is_part_of_the_strain(
    fakes: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The fixture's stress alone is a strain of 0.5 along x; 100 K of 1e-2 1/K add 1.
    use(monkeypatch, "StretchedBackend")
    for n, temperature in enumerate(("400 K", "{expression: 300 + 100*x, unit: K}")):
        case = STRETCHED % ", thermal_expansion: 1e-2 1/K"
        case = case.replace(
            "    plane: stress\n",
            f"    plane: stress\n    temperature: {temperature}\n"
            "    reference_temperature: 300 K\n",
        )
        (fakes / "case.yaml").write_text(case, encoding="utf-8")
        call(capsys, "run", "case.yaml", "-o", f"run{n}")
        _, document = call(capsys, "query", f"run{n}", "checks")
        rows = {a["assumption"]: a for a in document["result"]["assumptions"]}
        assert rows["small_strain"]["value"] == pytest.approx(1.5)


def test_a_material_without_a_yield_strength_is_not_evaluated_and_says_so(
    fakes: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    use(monkeypatch, "StretchedBackend")
    (fakes / "case.yaml").write_text(STRETCHED % "", encoding="utf-8")
    _, document = call(capsys, "run", "case.yaml", "-o", "run")
    assert found(document)["below_yield"] == "not_evaluated"
    assert "assumption.below_yield" not in codes(document)
    _, document = call(capsys, "query", "run", "checks")
    (row,) = (a for a in document["result"]["assumptions"] if a["assumption"] == "below_yield")
    assert row["value"] is None and "yield_strength" in row["reason"]


def test_temperatures_outside_the_materials_range_are_reported_over_mcp(
    fakes: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use(monkeypatch, "ReactingBackend")  # its temperatures are from 1 K to 2 K
    limits = {
        "narrow": "lowest_temperature: 1.2 K, highest_temperature: 1.8 K",
        "wide": "lowest_temperature: 0.5 K, highest_temperature: 3 K",
    }
    calls: list[tuple[str, dict[str, Any]]] = []
    for name, limit in limits.items():
        case = fakes / f"{name}.yaml"
        case.write_text(BALANCED.replace("W/(m*K)}", f"W/(m*K), {limit}}}"), encoding="utf-8")
        calls.append(("run", {"case": str(case), "output": str(fakes / name)}))
    calls.append(("query", {"run": str(fakes / "narrow"), "kind": "checks"}))
    _, (narrow, wide, checks) = session(calls)
    names = ["above_lowest_temperature", "below_highest_temperature"]
    assert found(narrow) == dict.fromkeys(names, "may_not_hold")
    assert codes(narrow) == [f"assumption.{name}" for name in names]
    assert found(wide) == dict.fromkeys(names, "holds")
    assert codes(wide) == []
    assert checks["result"]["passed"] is True  # about the solve alone
    assert found(checks) == found(narrow)


def test_every_check_of_the_catalog_has_a_measure_and_a_code() -> None:
    from omsys.model.catalog import CATALOG_KEY, catalog_entries
    from omsys.model.errors import registered_codes
    from omsys.pipeline.internal.assumptions import MEASURES

    named = {
        c["name"]
        for entry in catalog_entries().values()
        for c in entry[CATALOG_KEY].get("assumption_checks", [])
    }
    assert named == set(MEASURES)
    assert {f"assumption.{name}" for name in named} <= {c.code for c in registered_codes()}
