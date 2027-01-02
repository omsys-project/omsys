"""The verification harness without an engine: quadrature, the error measure, rules (ADR 0062)."""

from __future__ import annotations

import itertools
import json
import math
import random
import sys
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pytest
import yaml

from omsys.model.expressions import FUNCTIONS, evaluate, parse_expression
from omsys.pipeline.internal.fields import (
    ReaderUnavailable,
    UnsupportedResult,
    evaluate_array,
    l2_error,
    modules,
    nodal_error,
    quadrature,
    value_at,
)
from omsys.pipeline.internal.run import Component
from omsys.pipeline.internal.runner import Environment
from omsys.pipeline.internal.verification import (
    benchmark_schema,
    load_benchmark,
    rates,
    verify_benchmark,
)

ROOT = Path(__file__).resolve().parents[2]
BENCHMARKS = ROOT / "benchmarks"


@pytest.mark.parametrize("dimension", [2, 3])
def test_quadrature_is_exact_to_degree_seven(dimension: int) -> None:
    points, weights = quadrature(dimension)
    coordinates = points[:, 1:]  # barycentric -> reference coordinates
    for powers in itertools.product(range(8), repeat=dimension):
        if sum(powers) > 7:
            continue
        values = np.prod(coordinates**powers, axis=1)
        exact = math.prod(math.factorial(p) for p in powers) / math.factorial(
            sum(powers) + dimension
        )
        assert float(values @ weights) == pytest.approx(exact, rel=1e-12, abs=1e-15), powers


def test_quadrature_is_not_exact_beyond_its_degree() -> None:
    points, weights = quadrature(2)
    values = points[:, 1] ** 8
    assert float(values @ weights) != pytest.approx(math.factorial(8) / math.factorial(10))


def test_arrays_evaluate_like_the_scalar_evaluator() -> None:
    texts = [f"{f}(0.3 + 0.2*x)" for f in FUNCTIONS]
    texts += ["1 + x^2 - y/(2 + z) * t", "-pi*x", "2^x", "3"]
    rng = random.Random(1)
    points = np.array([[rng.random(), rng.random(), rng.random()] for _ in range(20)])
    for text in texts:
        node = parse_expression(text)
        values = evaluate_array(node, points, t=0.7)
        expected = [evaluate(node, x=p[0], y=p[1], z=p[2], t=0.7) for p in points]
        assert values.shape == (20,)
        assert values.tolist() == pytest.approx(expected, rel=1e-14), text


def test_rates() -> None:
    # Errors falling as h^2, then as h, as h halves.
    assert rates([1.0, 0.5, 0.25], [1.0, 0.25, 0.0625]) == pytest.approx([2, 2])
    assert rates([0.2, 0.1], [1.0, 0.5]) == pytest.approx([1])


# --- result files ------------------------------------------------------------------------

SQUARE = (
    [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
    [[0, 1, 2], [0, 2, 3]],
)
CUBE_POINTS = [[x, y, z] for z in (0, 1) for y in (0, 1) for x in (0, 1)]
CUBE = (  # the six tetrahedra of the Kuhn triangulation of the unit cube
    CUBE_POINTS,
    [[0, 1, 3, 7], [0, 1, 5, 7], [0, 2, 3, 7], [0, 2, 6, 7], [0, 4, 5, 7], [0, 4, 6, 7]],
)


def write_result(
    path: Path,
    mesh: tuple[list[list[int]], list[list[int]]],
    values: list[float] | list[list[float]],
    *,
    cell_type: int | None = None,
    parts: int = 1,
    field: str = "temperature",
) -> Path:
    """Write a one-step VTKHDF file the way dolfinx does."""
    points, cells = mesh
    per = len(cells[0])
    with h5py.File(path, "w") as file:
        root = file.create_group("VTKHDF")
        root.attrs["Type"] = np.bytes_(b"UnstructuredGrid")
        root.attrs["Version"] = np.array([2, 2], dtype=np.int32)
        root["NumberOfPoints"] = np.array([len(points)] * parts)
        root["NumberOfCells"] = np.array([len(cells)])
        root["NumberOfConnectivityIds"] = np.array([len(cells) * per])
        root["Points"] = np.array(points, dtype=float)
        root["Connectivity"] = np.array(cells).ravel()
        root["Offsets"] = np.arange(0, len(cells) * per + 1, per)
        default = 69 if per == 3 else 71
        root["Types"] = np.full(len(cells), default if cell_type is None else cell_type)
        data = np.array(values, dtype=float)
        root.create_group("PointData")[field] = data if data.ndim == 2 else data[:, None]
        steps = root.create_group("Steps")
        steps["Values"] = np.array([0.5])
        for name in ("PointOffsets", "CellOffsets", "PartOffsets", "ConnectivityIdOffsets"):
            steps[name] = np.array([0])
        steps["NumberOfParts"] = np.array([parts])
        steps.create_group("PointDataOffsets")[field] = np.array([0])
    return path


def test_a_linear_field_has_no_error(tmp_path: Path) -> None:
    linear = parse_expression("300 + 2*x - 3*y + 4*z")
    for name, mesh in (("square", SQUARE), ("cube", CUBE)):
        values = [evaluate(linear, x=p[0], y=p[1], z=p[2]) for p in mesh[0]]
        measured = l2_error(
            write_result(tmp_path / f"{name}.h5", mesh, values), "temperature", linear
        )
        assert measured.error < 1e-12
        assert (measured.cells, measured.nodes) == (len(mesh[1]), len(mesh[0]))
        assert measured.dimension == (2 if name == "square" else 3)
        assert measured.time == 0.5


def test_the_error_is_the_l2_norm(tmp_path: Path) -> None:
    # A zero field against x on the unit square: sqrt(integral of x^2) = sqrt(1/3).
    file = write_result(tmp_path / "square.h5", SQUARE, [0.0] * 4)
    assert l2_error(file, "temperature", parse_expression("x")).error == pytest.approx(
        math.sqrt(1 / 3), rel=1e-12
    )
    # Against x*y*z on the unit cube: sqrt(integral of x^2 y^2 z^2) = 1/(3 sqrt 3).
    file = write_result(tmp_path / "cube.h5", CUBE, [0.0] * 8)
    assert l2_error(file, "temperature", parse_expression("x*y*z")).error == pytest.approx(
        1 / (3 * math.sqrt(3)), rel=1e-12
    )
    # The exact solution is evaluated at the time of the last step (0.5 here).
    assert l2_error(file, "temperature", parse_expression("t")).error == pytest.approx(0.5)


def test_the_l2_norm_adds_the_components_of_a_vector(tmp_path: Path) -> None:
    # A zero vector against (x, 0, 1) on the unit square: sqrt(1/3 + 1) (ADR 0084).
    file = write_result(tmp_path / "vector.h5", SQUARE, [[0.0, 0.0, 0.0]] * 4)
    exact = [parse_expression(e) for e in ("x", "0", "1")]
    assert l2_error(file, "temperature", exact).error == pytest.approx(math.sqrt(4 / 3))
    with pytest.raises(UnsupportedResult, match="3 components and the exact solution 1"):
        l2_error(file, "temperature", exact[0])


def test_unmeasurable_results_are_refused(tmp_path: Path) -> None:
    zero = [0.0] * 4
    exact = parse_expression("x")
    cases: dict[str, Path] = {
        "cells of VTK type 9 with 3 nodes": write_result(
            tmp_path / "quad.h5", SQUARE, zero, cell_type=9
        ),
        "more than one piece": write_result(tmp_path / "parts.h5", SQUARE, zero, parts=2),
        "no point field named": write_result(tmp_path / "field.h5", SQUARE, zero, field="other"),
    }
    raised = ([[0, 0, 0], [1, 0, 0], [1, 1, 1], [0, 1, 0]], SQUARE[1])
    cases["plane z = 0"] = write_result(tmp_path / "raised.h5", raised, zero)
    (tmp_path / "empty.h5").write_bytes(b"")
    cases["not a readable HDF5 file"] = tmp_path / "empty.h5"
    for why, path in cases.items():
        with pytest.raises(UnsupportedResult) as err:
            l2_error(path, "temperature", exact)
        assert err.value.issue.code == "verify.unsupported_result"
        assert why in err.value.issue.message


def test_an_exact_solution_that_is_not_finite_is_refused(tmp_path: Path) -> None:
    # A NaN error is not above any tolerance, so the rule used to pass.
    path = write_result(tmp_path / "square.h5", SQUARE, [0.0] * 4)
    for text in ("sqrt(x - 0.5)", "log(x - 2)", "1/(x - x)"):
        exact = parse_expression(text)
        with pytest.raises(UnsupportedResult, match="exact solution is not a finite number"):
            l2_error(path, "temperature", exact)
        with pytest.raises(UnsupportedResult, match="exact solution is not a finite number"):
            nodal_error(path, "temperature", [exact])


def test_the_nodal_error_reads_every_component(tmp_path: Path) -> None:
    x = [p[0] for p in SQUARE[0]]
    values = [[1 + xi, 0.0, 2.0] for xi in x]
    values[3][2] = 2.5  # the one wrong value
    path = write_result(tmp_path / "u.vtkhdf", SQUARE, values, field="u")
    exact = [parse_expression(e) for e in ("1 + x", "0", "2")]
    measured = nodal_error(path, "u", exact)
    assert measured.error == pytest.approx(0.5)
    assert (measured.dimension, measured.cells, measured.nodes) == (2, 2, 4)
    with pytest.raises(UnsupportedResult, match="3 components and the exact solution 2"):
        nodal_error(path, "u", exact[:2])


def test_the_step_is_chosen_by_its_time(tmp_path: Path) -> None:
    path = write_result(tmp_path / "t.vtkhdf", SQUARE, [0.5, 0.5, 0.5, 0.5])
    exact = parse_expression("t")  # the file's one step is at t = 0.5
    assert l2_error(path, "temperature", exact, time=0.5).error == pytest.approx(0, abs=1e-15)
    assert nodal_error(path, "temperature", [exact]).time == 0.5
    with pytest.raises(UnsupportedResult, match=r"no step at t = 0.2 s \(it has 0.5\)"):
        nodal_error(path, "temperature", [exact], time=0.2)


def test_a_step_is_read_from_a_file_of_several(tmp_path: Path) -> None:
    path = write_result(tmp_path / "t.vtkhdf", SQUARE, [0.0] * 4)
    with h5py.File(path, "a") as file:  # three steps at t = 0, 1, 2, holding T = t
        root = file["VTKHDF"]
        del root["PointData"]["temperature"], root["Steps"]
        root["PointData"]["temperature"] = np.repeat([0.0, 1.0, 2.0], 4)[:, None]
        steps = root.create_group("Steps")
        steps["Values"] = np.array([0.0, 1.0, 2.0])
        for name in ("PointOffsets", "CellOffsets", "PartOffsets", "ConnectivityIdOffsets"):
            steps[name] = np.zeros(3, dtype=int)
        steps["NumberOfParts"] = np.ones(3, dtype=int)
        steps.create_group("PointDataOffsets")["temperature"] = np.array([0, 4, 8])
    exact = [parse_expression("1")]
    assert nodal_error(path, "temperature", exact, time=1.0).error == 0
    assert nodal_error(path, "temperature", exact, time=0.0).error == 1
    last = nodal_error(path, "temperature", exact)
    assert (last.time, last.error) == (2.0, 1.0)


def test_non_finite_values_cannot_be_measured(tmp_path: Path) -> None:
    path = write_result(tmp_path / "t.vtkhdf", SQUARE, [0.0, 1.0, float("nan"), 0.0])
    with pytest.raises(UnsupportedResult, match="NaN or infinite"):
        nodal_error(path, "temperature", [parse_expression("0")])
    with pytest.raises(UnsupportedResult, match="NaN or infinite"):
        l2_error(path, "temperature", parse_expression("0"))


def test_an_experimental_benchmark_cannot_be_verified_yet(tmp_path: Path) -> None:
    (tmp_path / "measured.csv").write_text("x,T\n0,1\n", encoding="utf-8")
    path = benchmark(tmp_path, exact=None, experimental=EXPERIMENTAL)
    loaded, issues = load_benchmark(path)
    assert loaded is None
    assert [(i.code, i.pointer) for i in issues] == [("verify.invalid_benchmark", "/rules/0")]
    assert "no rule compares results with experimental data yet" in issues[0].message


def test_a_missing_reader_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "h5py", None)  # import fails
    with pytest.raises(ReaderUnavailable) as err:
        modules()
    assert err.value.issue.code == "verify.reader_unavailable"
    assert "omsys[verify]" in (err.value.issue.fix or "")


# --- benchmark files ---------------------------------------------------------------------

CASE = """\
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}
mesh: {generator: gmsh, size: 0.5}
materials: {unit: {conductivity: 1}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: unit
    boundary_conditions:
      - {boundary: xmin, type: temperature, value: {expression: "1 + x"}}
"""


def _without_none(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_none(v) for k, v in value.items() if v is not None}
    return value


def benchmark(tmp_path: Path, **changes: Any) -> Path:
    """Write a benchmark of CASE into ``tmp_path``, with top-level keys changed."""
    (tmp_path / "case.yaml").write_text(CASE, encoding="utf-8")
    data: dict[str, Any] = {
        "benchmark": "omsys-benchmark/v1",
        "title": "test",
        "problem": "a test",
        "source": "a test",
        "case": "case.yaml",
        "exact": {"temperature": "1 + x"},
        "refinement": {"pointer": "/mesh/size", "values": [0.5, 0.25]},
        "rules": [
            {
                "rule": "convergence_rate",
                "field": "temperature",
                "norm": "l2",
                "expected": 2,
                "tolerance": 0.1,
                "reason": "a test",
            }
        ],
    }
    data.update(changes)
    path = tmp_path / "benchmark.json"
    path.write_text(json.dumps(_without_none(data)), "utf-8")
    return path


def test_the_shipped_benchmarks_are_valid() -> None:
    files = sorted(BENCHMARKS.glob("*/*.yaml"))
    benchmarks = [f for f in files if not f.name.endswith(".case.yaml")]
    assert benchmarks
    for file in benchmarks:
        loaded, issues = load_benchmark(file)
        assert issues == [], file
        assert loaded is not None


def test_benchmark_schema_is_valid() -> None:
    from jsonschema import Draft202012Validator

    Draft202012Validator.check_schema(benchmark_schema())
    assert benchmark_schema()["$id"].endswith("/benchmark-v1.schema.json")


RULE = {"rule": "convergence_rate", "norm": "l2", "expected": 2, "tolerance": 0.1, "reason": "r"}
SOURCE = {
    "authors": ["A. Author"],
    "title": "Measured temperatures",
    "publication": "J. Tests 1, 1-2",
    "year": 2000,
    "doi": "10.1234/test",
}
EXPERIMENTAL = {
    "data": "measured.csv",
    "source": SOURCE,
    "location": "Table 2",
    "uncertainty": "±0.5 K",
    "licence": "CC-BY-4.0",
}


@pytest.mark.parametrize(
    ("changes", "pointer", "words"),
    [
        ({"rules": None}, "", "'rules' is a required property"),
        (
            {"rules": [{**RULE, "field": "temperature", "rule": "peak"}]},
            "/rules/0/rule",
            "convergence_rate",
        ),
        ({"rules": [{**RULE, "field": "temperature", "tolerance": 0}]}, "/rules/0/tolerance", ""),
        ({"exact": {"temperature": "1 +"}}, "/exact/temperature", "does not parse"),
        ({"rules": [{**RULE, "field": "pressure"}]}, "/rules/0/field", "no exact solution"),
        ({"case": "missing.yaml"}, "/case", "cannot be read"),
        ({"refinement": {"pointer": "/mesh/order", "values": [1, 2]}}, "/refinement/pointer", ""),
        ({"refinement": {"pointer": "/mesh/size", "values": [0.5]}}, "/refinement/values", ""),
        ({"problem": None}, "", "'problem' is a required property"),
        ({"exact": None}, "", "exactly one reference"),
        ({"experimental": EXPERIMENTAL}, "", "exactly one reference"),
        (
            {"exact": None, "experimental": {**EXPERIMENTAL, "licence": None}},
            "/experimental",
            "'licence' is a required property",
        ),
        (
            {"exact": None, "experimental": {**EXPERIMENTAL, "source": {**SOURCE, "doi": None}}},
            "/experimental/source",
            "is not valid under any of the given schemas",
        ),
        ({"exact": None, "experimental": EXPERIMENTAL}, "/experimental/data", "cannot be read"),
        ({"exact": {"temperature": ["x", "y", "+"]}}, "/exact/temperature/2", "does not parse"),
        ({"refinement": None}, "/rules/0", "needs levels to compare"),
    ],
)
def test_invalid_benchmarks_are_reported(
    tmp_path: Path, changes: dict[str, Any], pointer: str, words: str
) -> None:
    loaded, issues = load_benchmark(benchmark(tmp_path, **changes))
    assert loaded is None
    assert {i.code for i in issues} == {"verify.invalid_benchmark"}, issues
    assert issues[0].pointer == pointer
    assert words in issues[0].message


@pytest.mark.parametrize(
    ("case", "block", "words"),
    [
        ("coupled_plates.yaml", {}, "must name the one it measures"),
        ("coupled_plates.yaml", {"block": "middle"}, "must name the one it measures"),
        ("unit_square.yaml", {"block": "plate"}, "has one set of results"),
    ],
)
def test_a_rule_names_a_block_of_a_coupled_case_only(
    tmp_path: Path, case: str, block: dict[str, str], words: str
) -> None:
    valid = Path(__file__).parents[1] / "model" / "cases" / "valid" / case
    rule = {**RULE, **block, "field": "temperature"}
    loaded, issues = load_benchmark(benchmark(tmp_path, case=str(valid), rules=[rule]))
    assert loaded is None
    assert [(i.code, i.pointer) for i in issues] == [("verify.invalid_benchmark", "/rules/0/block")]
    assert words in issues[0].message
    rule = {**RULE, "block": "plate", "field": "temperature"}
    if case.startswith("coupled"):
        assert load_benchmark(benchmark(tmp_path, case=str(valid), rules=[rule]))[1] == []


def test_an_unreadable_benchmark_file(tmp_path: Path) -> None:
    (tmp_path / "bad.yaml").write_text("benchmark: [", encoding="utf-8")
    loaded, issues = load_benchmark(tmp_path / "bad.yaml")
    assert loaded is None and [i.code for i in issues] == ["verify.invalid_benchmark"]


# --- the harness, with the fake mesher and backend ---------------------------------------

FAKES = Environment("test", variables={"PYTHONPATH": str(Path(__file__).parent)})
MESHER = Component("fake_backend:FakeMesher", FAKES)
BACKEND = Component("fake_backend:FakeBackend", FAKES)


def test_nothing_runs_without_a_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "h5py", None)
    done = verify_benchmark(benchmark(tmp_path), tmp_path / "runs", mesher=MESHER, backend=BACKEND)
    assert done.result is None
    assert [i.code for i in done.issues] == ["verify.reader_unavailable"]
    assert not (tmp_path / "runs").exists()


def test_meshes_that_do_not_refine_fail_the_rules(tmp_path: Path) -> None:
    # The fake mesher makes the same two cells whatever the size, and writes no real result.
    done = verify_benchmark(benchmark(tmp_path), tmp_path / "runs", mesher=MESHER, backend=BACKEND)
    assert done.result is not None and not done.passed
    assert [level["cells"] for level in done.result["levels"]] == [2, 2]
    assert [level["status"] for level in done.result["levels"]] == ["succeeded"] * 2
    codes = [i.code for i in done.issues]
    assert codes.count("verify.not_refined") == 1
    assert codes.count("verify.unsupported_result") == 2
    assert codes[-1] == "verify.rule_failed"
    (rule,) = done.result["rules"]
    assert rule["status"] == "failed" and rule["rates"] == [] and rule["errors"] == [None, None]
    level = json.loads((tmp_path / "runs" / "cases" / "level-2.json").read_text("utf-8"))
    assert level["mesh"]["size"] == 0.25


def test_a_failed_level_fails_the_rules(tmp_path: Path) -> None:
    path = benchmark(tmp_path, refinement={"pointer": "/mesh/size", "values": [0.5, "big"]})
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=BACKEND)
    assert done.result is not None and done.result["status"] == "failed"
    assert [level["status"] for level in done.result["levels"]] == ["succeeded", "invalid"]
    failed = [i for i in done.issues if i.code == "verify.level_failed"]
    assert len(failed) == 1 and failed[0].pointer == "/refinement/values/1"
    assert done.result["rules"][0]["status"] == "failed"
    record = json.loads((tmp_path / "runs" / "level-2" / "run.json").read_text("utf-8"))
    assert record["status"] == "invalid"


def test_relative_paths_resolve_against_the_case(tmp_path: Path) -> None:
    (tmp_path / "plate.geo").write_text("// not read by the fake mesher\n", encoding="utf-8")
    path = benchmark(tmp_path)
    case = (tmp_path / "case.yaml").read_text("utf-8")
    case = case.replace(
        "geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}", "geometry: {file: plate.geo}"
    )
    (tmp_path / "case.yaml").write_text(case, encoding="utf-8")
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=BACKEND)
    assert done.result is not None
    record = json.loads((tmp_path / "runs" / "level-1" / "run.json").read_text("utf-8"))
    assert [f["file"] for f in record["case"]["inputs"]] == ["plate.geo"], record["case"]


def test_the_directory_must_be_new(tmp_path: Path) -> None:
    from omsys.pipeline.internal.run import RunDirectoryNotEmpty

    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "old").write_text("", encoding="utf-8")
    with pytest.raises(RunDirectoryNotEmpty):
        verify_benchmark(benchmark(tmp_path), tmp_path / "runs", mesher=MESHER, backend=BACKEND)


def test_a_material_file_resolves_against_the_case(tmp_path: Path) -> None:
    (tmp_path / "unit.yaml").write_text("conductivity: 1\n", encoding="utf-8")
    path = benchmark(tmp_path)
    case = (tmp_path / "case.yaml").read_text("utf-8")
    inline = "materials: {unit: {conductivity: 1}}"
    assert inline in case
    case = case.replace(inline, "materials: {unit: {$ref: unit.yaml}}")
    (tmp_path / "case.yaml").write_text(case, encoding="utf-8")
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=BACKEND)
    assert done.result is not None
    assert [level["status"] for level in done.result["levels"]] == ["succeeded"] * 2
    record = json.loads((tmp_path / "runs" / "level-1" / "run.json").read_text("utf-8"))
    assert [f["file"] for f in record["case"]["inputs"]] == ["unit.yaml"]


# --- the rules, on fixture values the harness measures -------------------------------------

FIELD = Component("fake_backend:FieldBackend", FAKES)
TRANSIENT = (
    CASE.replace("{conductivity: 1}", "{conductivity: 1, density: 1, specific_heat: 1}").replace(
        "material: unit\n", "material: unit\n    initial_temperature: 1 K\n"
    )
    + "solver: {time: {end: 1 s, step: 0.1 s, scheme: bdf2}}\n"
)


def max_error(**changes: Any) -> dict[str, Any]:
    rule = {"rule": "max_error", "field": "temperature", "norm": "nodal", "tolerance": 1e-12}
    return {**rule, "reason": "a test", **changes}


def test_a_single_run_meets_its_tolerances(tmp_path: Path) -> None:
    rules = [max_error(), max_error(norm="l2", time=0)]
    path = benchmark(tmp_path, refinement=None, rules=rules)
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.passed, done.issues
    assert done.result is not None
    assert [level["value"] for level in done.result["levels"]] == [None]
    assert [r["errors"] for r in done.result["rules"]] == [[0.0], [0.0]]
    assert [r["time"] for r in done.result["rules"]] == [None, 0]


def test_an_error_over_its_tolerance_fails(tmp_path: Path) -> None:
    path = benchmark(
        tmp_path, refinement=None, exact={"temperature": "1 + 2*x"}, rules=[max_error()]
    )
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.result is not None and not done.passed
    (rule,) = done.result["rules"]
    assert rule["status"] == "failed" and rule["errors"] == [1.0]
    (issue,) = done.issues
    assert issue.code == "verify.rule_failed" and issue.pointer == "/rules/0"
    assert "must be at most 1e-12; measured 1" in issue.message


def test_a_step_at_another_time_cannot_be_measured(tmp_path: Path) -> None:
    path = benchmark(tmp_path, refinement=None, rules=[max_error(time=1)])
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.result is not None and not done.passed
    assert [(i.code, i.pointer) for i in done.issues] == [
        ("verify.unsupported_result", "/rules/0"),
        ("verify.rule_failed", "/rules/0"),
    ]
    assert done.issues[0].message.startswith("level 1: results.vtkhdf cannot be measured")
    assert done.result["rules"][0]["errors"] == [None]


TEMPORAL = {"rule": "temporal_rate", "field": "temperature", "norm": "l2", "reason": "a test"}


def test_the_error_falls_with_the_time_step(tmp_path: Path) -> None:
    path = benchmark(
        tmp_path,
        refinement={"pointer": "/solver/time/step", "values": ["0.2 s", "0.1 s", "50 ms"]},
        rules=[{**TEMPORAL, "expected": 2, "tolerance": 1e-9}],
    )
    (tmp_path / "case.yaml").write_text(TRANSIENT, encoding="utf-8")
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.passed, done.issues
    assert done.result is not None
    (rule,) = done.result["rules"]
    assert rule["errors"] == pytest.approx([0.4, 0.1, 0.025])
    assert rule["rates"] == pytest.approx([2, 2])


def test_time_steps_that_do_not_shrink_fail(tmp_path: Path) -> None:
    path = benchmark(
        tmp_path,
        refinement={"pointer": "/solver/time/step", "values": ["0.1 s", "0.2 s"]},
        rules=[{**TEMPORAL, "expected": 2, "tolerance": 0.1}, RULE | {"field": "temperature"}],
    )
    (tmp_path / "case.yaml").write_text(TRANSIENT, encoding="utf-8")
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.result is not None and not done.passed
    not_refined = [i.message for i in done.issues if i.code == "verify.not_refined"]
    assert len(not_refined) == 2  # one for each kind of rate
    assert any("shorter time step" in m and "steps of 0.1, 0.2 s" in m for m in not_refined)
    assert any("more cells" in m and "2, 2 cells" in m for m in not_refined)
    assert [r["status"] for r in done.result["rules"]] == ["failed", "failed"]


def test_a_steady_case_has_no_time_step(tmp_path: Path) -> None:
    rule = {**TEMPORAL, "expected": 2, "tolerance": 0.1}
    path = benchmark(tmp_path, rules=[rule])
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.result is not None and not done.passed
    assert "a level has no time step" in done.issues[-1].message


PUBLISHED: dict[str, Any] = {
    "source": {k: v for k, v in SOURCE.items() if k != "doi"},
    "values": [
        {
            "name": "t_at_b",
            "field": "temperature",
            "point": [1, 0, 0],
            "value": 2.0,
            "location": "1",
        }
    ],
}
"""T = 1 + x, the field the fake backend writes, at (1, 0, 0)."""


def point_value(**changes: Any) -> dict[str, Any]:
    rule = {"rule": "point_value", "value": "t_at_b", "tolerance": 1e-12, "reason": "a test"}
    return {**rule, **changes}


def published(**changes: Any) -> dict[str, Any]:
    return {**PUBLISHED, "values": [{**PUBLISHED["values"][0], **changes}]}


def test_the_value_at_a_node_is_read(tmp_path: Path) -> None:
    values = [[float(i), 10.0 + i] for i in range(4)]
    path = write_result(tmp_path / "u.vtkhdf", SQUARE, values, field="u")
    found = value_at(path, "u", 1, list(SQUARE[0][3]))
    assert (found.value, found.time) == (13.0, 0.5)
    with pytest.raises(UnsupportedResult, match=r"no node at \(0.5, 0.5, 0\)"):
        value_at(path, "u", 0, [0.5, 0.5, 0])
    with pytest.raises(UnsupportedResult, match="2 components, so no component 2"):
        value_at(path, "u", 2, [0, 0, 0])
    with pytest.raises(UnsupportedResult, match="2 components, and none is named"):
        value_at(path, "u", None, [0, 0, 0])
    with pytest.raises(UnsupportedResult, match=r"no step at t = 1 s"):
        value_at(path, "u", 0, [0, 0, 0], time=1)


def test_a_published_value_is_met(tmp_path: Path) -> None:
    path = benchmark(tmp_path, exact=None, published=PUBLISHED, rules=[point_value()])
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.passed, done.issues
    assert done.result is not None
    (rule,) = done.result["rules"]
    assert rule["values"] == [2.0, 2.0] and rule["errors"] == [0.0, 0.0]
    assert (rule["field"], rule["component"], rule["expected"]) == ("temperature", None, 2.0)


def test_a_value_off_the_published_one_fails(tmp_path: Path) -> None:
    path = benchmark(
        tmp_path,
        exact=None,
        refinement=None,
        published=published(value=2.1),
        rules=[point_value(tolerance=0.01)],
    )
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.result is not None and not done.passed
    (issue,) = done.issues
    assert issue.code == "verify.rule_failed" and issue.pointer == "/rules/0"
    assert "within 0.01 of 2.1, relative; measured 2" in issue.message
    assert done.result["rules"][0]["errors"] == [pytest.approx(0.1 / 2.1)]


def test_a_published_point_off_the_mesh_cannot_be_measured(tmp_path: Path) -> None:
    path = benchmark(
        tmp_path,
        exact=None,
        refinement=None,
        published=published(point=[0.5, 0.5, 0]),
        rules=[point_value()],
    )
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert not done.passed
    assert [i.code for i in done.issues] == ["verify.unsupported_result", "verify.rule_failed"]
    assert done.issues[0].pointer == "/rules/0"
    assert "level 1: " in done.issues[0].message and "no node at" in done.issues[0].message


@pytest.mark.parametrize(
    ("changes", "pointer", "words"),
    [
        ({"rules": [point_value()]}, "/rules/0/rule", "compares with a published value"),
        (
            {"exact": None, "published": PUBLISHED, "rules": [max_error()]},
            "/rules/0/rule",
            "checked by point_value and profile rules",
        ),
        (
            {"exact": None, "published": PUBLISHED, "rules": [point_value(value="other")]},
            "/rules/0/value",
            "no published value is named 'other'",
        ),
        (
            {
                "exact": None,
                "published": {**PUBLISHED, "values": PUBLISHED["values"] * 2},
                "rules": [point_value()],
            },
            "/published/values/1/name",
            "two published values",
        ),
        (
            {"exact": None, "published": published(value=0), "rules": [point_value()]},
            "/published/values/0/value",
            "",
        ),
        ({"published": PUBLISHED}, "", "exactly one reference"),
    ],
)
def test_invalid_published_benchmarks_are_reported(
    tmp_path: Path, changes: dict[str, Any], pointer: str, words: str
) -> None:
    loaded, issues = load_benchmark(benchmark(tmp_path, **changes))
    assert loaded is None
    assert {i.code for i in issues} == {"verify.invalid_benchmark"}, issues
    assert issues[0].pointer == pointer
    assert words in issues[0].message


def test_a_published_value_names_its_component_and_time(tmp_path: Path) -> None:
    path = benchmark(
        tmp_path,
        exact=None,
        refinement=None,
        published=published(component=0, value=3.0),
        rules=[point_value(time=0)],
    )
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.result is not None and not done.passed
    conforms(done.result)
    assert "component 0 of temperature at the point of t_at_b at t = 0 s" in done.issues[0].message


def test_a_published_field_the_run_did_not_write(tmp_path: Path) -> None:
    path = benchmark(
        tmp_path, exact=None, refinement=None, published=published(field="u"), rules=[point_value()]
    )
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.result is not None and not done.passed
    assert done.result["rules"][0]["values"] == [None]
    assert [(i.code, i.pointer) for i in done.issues] == [
        ("verify.unsupported_result", "/rules/0/value"),
        ("verify.rule_failed", "/rules/0"),
    ]
    conforms(done.result)


def conforms(result: dict[str, Any]) -> None:
    """Check a verification result against the --json output schema."""
    from jsonschema import Draft202012Validator

    from omsys.cli.commands import output_schema

    document = {"output": "omsys-output/v1", "omsys": "0", "command": "verify", "ok": False}
    Draft202012Validator(output_schema()).validate({**document, "result": result, "issues": []})


@pytest.mark.parametrize(
    ("line", "change", "pointer"),
    [
        ("value: 2.0", "value: .nan", "/published/values/0/value"),
        ("point: [1, 0, 0]", "point: [1, .nan, 0]", "/published/values/0/point/1"),
        ("tolerance: 1.0e-12", "tolerance: .inf", "/rules/0/tolerance"),
    ],
)
def test_numbers_that_are_not_finite_are_refused(
    tmp_path: Path, line: str, change: str, pointer: str
) -> None:
    data = json.loads(benchmark(tmp_path, exact=None, published=PUBLISHED).read_text("utf-8"))
    data["rules"] = [point_value()]
    text = yaml.safe_dump(data, default_flow_style=None)
    assert line in text
    path = tmp_path / "benchmark.yaml"
    path.write_text(text.replace(line, change), "utf-8")
    loaded, issues = load_benchmark(path)
    assert loaded is None
    assert [(i.pointer, i.message) for i in issues] == [(pointer, "must be a finite number")]


PROFILE: dict[str, Any] = {
    "source": PUBLISHED["source"],
    "profiles": [
        {
            "name": "t_along_x",
            "field": "temperature",
            "points": [[0.1, 0.3, 0], [0.25, 0.3, 0], [1, 0.3, 0]],
            "values": [1.1, 1.25, 2.0],
            "location": "Table 1",
        }
    ],
}
"""T = 1 + x along a line, at points between the nodes."""


def along(**changes: Any) -> dict[str, Any]:
    return {**PROFILE, "profiles": [{**PROFILE["profiles"][0], **changes}]}


def profile(**changes: Any) -> dict[str, Any]:
    rule = {"rule": "profile", "profile": "t_along_x", "tolerance": 1e-12, "reason": "a test"}
    return {**rule, **changes}


def verify_profile(tmp_path: Path, published: dict[str, Any], **changes: Any) -> Any:
    path = benchmark(tmp_path, exact=None, published=published, rules=[profile(**changes)])
    done = verify_benchmark(path, tmp_path / "runs", mesher=MESHER, backend=FIELD)
    assert done.result is not None, done.issues
    conforms(done.result)
    return done


def test_a_published_profile_is_interpolated_between_nodes(tmp_path: Path) -> None:
    done = verify_profile(tmp_path, PROFILE)
    assert done.passed, done.issues
    (rule,) = done.result["rules"]
    assert rule["expected"] == [1.1, 1.25, 2.0]
    assert rule["values"] == [pytest.approx([1.1, 1.25, 2.0], abs=1e-13)] * 2
    assert rule["errors"] == pytest.approx([0, 0], abs=1e-13)


def test_a_profile_fails_by_its_worst_point(tmp_path: Path) -> None:
    done = verify_profile(tmp_path, along(values=[1.1, 1.35, 1.96]), tolerance=0.05)
    assert not done.passed
    (issue,) = done.issues
    assert (issue.code, issue.pointer) == ("verify.rule_failed", "/rules/0")
    assert "at every point of t_along_x must be within 0.05" in issue.message
    assert "0.1 at (0.25, 0.3, 0)" in issue.message
    (rule,) = done.result["rules"]
    assert rule["errors"] == pytest.approx([0.1, 0.1])
    assert rule["worst"] == [[0.25, 0.3, 0]] * 2


@pytest.mark.parametrize(
    ("published", "changes", "words"),
    [
        (along(points=[[0.1, 0.3, 0], [0.2, 0, 0], [3, 0, 0]]), {}, "(3, 0, 0) is not in the mesh"),
        (along(component=1), {}, "no component 1"),
        (PROFILE, {"time": 7}, "no step at t = 7 s"),
    ],
)
def test_a_profile_that_cannot_be_measured(
    published: dict[str, Any], changes: dict[str, Any], words: str, tmp_path: Path
) -> None:
    done = verify_profile(tmp_path, published, **changes)
    assert not done.passed
    assert {i.code for i in done.issues} == {"verify.unsupported_result", "verify.rule_failed"}
    assert words in done.issues[0].message
    (rule,) = done.result["rules"]
    assert (rule["values"], rule["errors"], rule["worst"]) == ([None] * 2,) * 3


@pytest.mark.parametrize(
    ("changes", "pointer", "words"),
    [
        ({"rules": [profile()]}, "/rules/0/rule", "compares with a published value"),
        (
            {"exact": None, "published": PROFILE, "rules": [profile(profile="other")]},
            "/rules/0/profile",
            "no published profile is named 'other'",
        ),
        (
            {"exact": None, "published": PROFILE, "rules": [point_value(value="t_along_x")]},
            "/rules/0/value",
            "no published value is named 't_along_x'",
        ),
        (
            {"exact": None, "published": along(values=[1.0, 2.0]), "rules": [profile()]},
            "/published/profiles/0/values",
            "3 points and 2 values",
        ),
        (
            {
                "exact": None,
                "published": {**PROFILE, "profiles": PROFILE["profiles"] * 2},
                "rules": [profile()],
            },
            "/published/profiles/1/name",
            "two published profiles",
        ),
        (
            {"exact": None, "published": {"source": SOURCE}, "rules": [profile()]},
            "/published",
            "",
        ),
    ],
)
def test_invalid_published_profiles_are_reported(
    changes: dict[str, Any], pointer: str, words: str, tmp_path: Path
) -> None:
    loaded, issues = load_benchmark(benchmark(tmp_path, **changes))
    assert loaded is None
    assert [(i.code, i.pointer) for i in issues] == [("verify.invalid_benchmark", pointer)]
    assert words in issues[0].message


def test_profile_numbers_must_be_finite(tmp_path: Path) -> None:
    text = yaml.safe_dump(
        json.loads(
            benchmark(tmp_path, exact=None, published=PROFILE, rules=[profile()]).read_text("utf-8")
        ),
        default_flow_style=None,
    )
    path = tmp_path / "benchmark.yaml"
    path.write_text(text.replace("[1.1, 1.25, 2.0]", "[1.1, .nan, 2.0]"), "utf-8")
    loaded, issues = load_benchmark(path)
    assert loaded is None
    assert [i.pointer for i in issues] == ["/published/profiles/0/values/1"]
