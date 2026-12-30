"""The generated benchmark pages are current and on the site (ADR 0071)."""

import json
from pathlib import Path

import pytest
import yaml

from omsys.pipeline.internal.benchmark_pages import (
    BenchmarkPageError,
    benchmark_files,
    render_benchmark_pages,
)

ROOT = Path(__file__).resolve().parents[2]
PAGES = ROOT / "docs" / "reference" / "benchmarks"


def test_every_benchmark_has_a_current_page() -> None:
    pages = render_benchmark_pages(ROOT / "benchmarks")
    committed = {p.relative_to(PAGES).as_posix(): p for p in PAGES.rglob("*.md")}
    assert committed.keys() == pages.keys(), "run `pixi run reference-docs`"
    for name, text in pages.items():
        assert committed[name].read_text("utf-8") == text, (
            f"{name} is stale; run `pixi run reference-docs`"
        )


def _nav_pages(entry: object) -> list[str]:
    if isinstance(entry, str):
        return [entry]
    if isinstance(entry, dict):
        return [page for value in entry.values() for page in _nav_pages(value)]
    if isinstance(entry, list):
        return [page for value in entry for page in _nav_pages(value)]
    return []


def test_every_benchmark_page_is_in_the_navigation() -> None:
    nav = _nav_pages(yaml.safe_load((ROOT / "mkdocs.yml").read_text("utf-8"))["nav"])
    for name in render_benchmark_pages(ROOT / "benchmarks"):
        assert f"reference/benchmarks/{name}" in nav, f"add {name} to the nav in mkdocs.yml"


def test_a_page_states_the_problem_inputs_and_rules(tmp_path: Path) -> None:
    root = tmp_path / "benchmarks"
    (root / "heat").mkdir(parents=True)
    (root / "heat" / "plate.case.yaml").write_text(
        """\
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
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 20 degC}
      - {boundary: xmax, type: temperature, value: {expression: "20 + x", unit: degC}}
""",
        encoding="utf-8",
    )
    benchmark = {
        "benchmark": "omsys-benchmark/v1",
        "title": "A plate",
        "problem": "Solve $-\\Delta T = 0$.",
        "source": "A test | with a bar.",
        "case": "plate.case.yaml",
        "exact": {"temperature": "293.15", "u": ["x", "0", "0"]},
        "rules": [
            {
                "rule": "max_error",
                "field": "temperature",
                "norm": "nodal",
                "tolerance": 1e-9,
                "time": 0,
                "reason": "linear elements hold a constant",
            }
        ],
    }
    (root / "heat" / "plate.yaml").write_text(json.dumps(benchmark), encoding="utf-8")
    pages = render_benchmark_pages(root)
    assert set(pages) == {"heat/plate.md", "index.md"}
    page = pages["heat/plate.md"]
    assert page.startswith("# A plate\n")
    assert "## Problem\n\nSolve $-\\Delta T = 0$.\n" in page
    assert "| `/mesh/size` | length | `1 cm` | 0.01 m |" in page
    assert (
        "| `/physics/body/boundary_conditions/0/value` | temperature | `20 degC` | 293.15 K |"
        in page
    )
    assert (
        "| `/physics/body/boundary_conditions/1/value` | temperature | `20 + x` degC |"
        " the expression + 273.15 K |"
    ) in page
    assert "```yaml\nschema: omsys/v0.1\n" in page  # the whole case, as written
    assert "| `u` | `x`<br>`0`<br>`0` |" in page
    assert "The case runs once, as written." in page
    assert (
        "| Maximum error | `temperature` | nodal |  | ≤ 1e-09 K at t = 0 s |"
        " linear elements hold a constant |"
    ) in page
    assert "A test \\| with a bar." not in page  # the source is prose, not a cell
    assert "[ADR 0032](../../../adr/0032-benchmark-tolerances.md)" in page
    index = pages["index.md"]
    assert "| [A plate](heat/plate.md) | temperature nodal error ≤ 1e-09 K at t = 0 s |" in index

    (root / "heat" / "plate.yaml").write_text(json.dumps({**benchmark, "problem": ""}), "utf-8")
    with pytest.raises(BenchmarkPageError, match="not a valid benchmark"):
        render_benchmark_pages(root)
    (root / "heat" / "plate.yaml").rename(root / "plate.yaml")
    with pytest.raises(BenchmarkPageError, match="one folder down"):
        benchmark_files(root)


def test_a_page_states_published_values_and_the_geometry(tmp_path: Path) -> None:
    root = tmp_path / "benchmarks"
    (root / "solid").mkdir(parents=True)
    (root / "solid" / "plate.geo").write_text("Rectangle(1) = {0, 0, 0, 1, 1};\n", "utf-8")
    (root / "solid" / "plate.case.yaml").write_text(
        """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {file: plate.geo}
mesh: {generator: gmsh, size: 0.5}
materials: {steel: {conductivity: 45}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: 300 K}
""",
        encoding="utf-8",
    )
    benchmark = {
        "benchmark": "omsys-benchmark/v1",
        "title": "A plate",
        "problem": "A test.",
        "source": "A test.",
        "case": "plate.case.yaml",
        "published": {
            "source": {
                "authors": ["A. Author", "B. Author"],
                "title": "Targets",
                "publication": "J. Tests 1",
                "year": 2000,
                "doi": "10.1234/test",
            },
            "values": [
                {
                    "name": "t_at_a",
                    "field": "temperature",
                    "point": [0, 0, 0],
                    "value": 300,
                    "location": "Table 1",
                }
            ],
            "profiles": [
                {
                    "name": "t_along_x",
                    "field": "temperature",
                    "points": [[0, 0, 0], [0.5, 0, 0]],
                    "values": [300, 0],
                    "location": "Table 2",
                }
            ],
        },
        "rules": [
            {"rule": "point_value", "value": "t_at_a", "tolerance": 0.01, "reason": "r"},
            {"rule": "profile", "profile": "t_along_x", "tolerance": 0.5, "reason": "r"},
        ],
    }
    (root / "solid" / "plate.yaml").write_text(yaml.safe_dump(benchmark), "utf-8")
    pages = render_benchmark_pages(root)
    page = pages["solid/plate.md"]
    assert (
        "Published: A. Author, B. Author, [Targets](https://doi.org/10.1234/test), J. Tests 1,"
        " 2000." in page
    )
    assert "| `t_at_a` | `temperature` |  | (0, 0, 0) | 300 K | Table 1 |" in page
    assert "The geometry comes from `plate.geo`:\n\n```\nRectangle(1)" in page
    assert (
        "| Published value | `t_at_a` | at its point | the published value | ≤ 0.01 relative |"
        in page
    )
    assert "Profile `t_along_x`: `temperature`, from Table 2." in page
    assert "| (0, 0, 0) | 300 K |\n| (0.5, 0, 0) | 0 K |" in page
    assert (
        "| Published profile | `t_along_x` | largest difference at its points |"
        " the published values | ≤ 0.5 K |" in page
    )
    assert "t_at_a ≤ 0.01 relative; t_along_x ≤ 0.5 K" in pages["index.md"]
