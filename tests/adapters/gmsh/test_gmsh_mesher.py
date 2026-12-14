"""Tests for the Gmsh mesher, run in Gmsh's own environment (ADR 0033, ADR 0054).

The unit square and unit cube are meshed with their named boundaries, as the
milestone requires. Gmsh never loads into the test process: every call goes
through the isolated runner. Locally the tests are skipped when the ``gmsh``
environment is not installed (``pixi install -e gmsh``); in CI they must run.
"""

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from omsys.adapters.gmsh import GMSH_MESHER, gmsh_environment_python
from omsys.model.case_text import parse_case_text
from omsys.model.validation import validate_case
from omsys.pipeline.interfaces import Mesher, MeshOutcome, SICase
from omsys.pipeline.internal.runner import Environment, RemoteMesher, SubprocessRunner

ROOT = Path(__file__).resolve().parents[3]
VALID = ROOT / "tests" / "model" / "cases" / "valid"
HERE = Path(__file__).parent / "cases"


def gmsh_environment() -> Environment:
    return Environment("gmsh", python=tuple(gmsh_environment_python()))


def _gmsh_available() -> bool:
    command = [*gmsh_environment().python, "-c", "import gmsh"]
    return subprocess.run(command, capture_output=True, check=False).returncode == 0


if not _gmsh_available():
    if os.environ.get("CI"):
        raise RuntimeError("the gmsh environment is required in CI")
    pytest.skip("the gmsh environment is not installed", allow_module_level=True)


def case_from(
    text_or_name: str, change: Callable[[Any], None] | None = None, base: Path = VALID
) -> SICase:
    path = base / text_or_name
    data = parse_case_text(path.read_text("utf-8") if path.is_file() else text_or_name)
    if change is not None:
        change(data)
    result = validate_case(data)
    assert result.ok, result.issues
    return SICase.from_validation(result, source_directory=base)


def mesh(case: SICase, tmp_path: Path) -> MeshOutcome:
    mesher = RemoteMesher(GMSH_MESHER, SubprocessRunner(gmsh_environment(), tmp_path / "steps"))
    assert isinstance(mesher, Mesher)
    return mesher.mesh(case, tmp_path / "mesh")


MINIMAL = """
schema: omsys/v0.1
problem: {kind: field}
mesh: {generator: gmsh, size: 0.25}
materials: {steel: {conductivity: 45}}
physics:
  body:
    type: heat_transfer
    region: domain
    material: steel
"""


def test_capabilities(tmp_path: Path) -> None:
    mesher = RemoteMesher(GMSH_MESHER, SubprocessRunner(gmsh_environment(), tmp_path))
    manifest = mesher.capabilities()
    assert manifest.name == "gmsh"
    assert manifest.version.startswith("4.")
    assert "rectangle" in manifest.geometry


def test_unit_square_with_named_boundaries(tmp_path: Path) -> None:
    outcome = mesh(case_from("unit_square.yaml"), tmp_path)
    assert outcome.issues == []
    assert outcome.mesh is not None
    result = outcome.mesh
    assert result.dimension == 2
    assert result.format == "msh4"
    assert result.path.is_file()
    assert result.path.read_text("utf-8").startswith("$MeshFormat\n4.1")
    assert {n: r.kind for n, r in result.regions.items()} == {
        "domain": "domain",
        "xmin": "boundary",
        "xmax": "boundary",
        "ymin": "boundary",
        "ymax": "boundary",
    }
    assert len({r.tag for r in result.regions.values()}) == 5
    assert result.cells > 100  # size 0.05 on a unit square
    assert "$PhysicalNames\n5\n" in result.path.read_text("utf-8")


@pytest.mark.parametrize("shape", ["rectangle", "box"])
def test_every_size_is_honoured(shape: str, tmp_path: Path) -> None:
    # Gmsh gives a shape's points sizes of its own, which used to cap the element size
    # silently: sizes 0.5, 0.25 and 0.125 all gave the same mesh (ADR 0008).
    high = "[1, 1]" if shape == "rectangle" else "[1, 1, 1]"
    low = "[0, 0]" if shape == "rectangle" else "[0, 0, 0]"
    nodes = []
    for size in ("0.5", "0.25", "0.125"):
        text = MINIMAL.replace(
            "mesh: {generator: gmsh, size: 0.25}",
            f"geometry: {{shape: {shape}, min: {low}, max: {high}}}\n"
            f"mesh: {{generator: gmsh, size: {size}}}",
        )
        outcome = mesh(case_from(text), tmp_path / size)
        assert outcome.mesh is not None, outcome.issues
        nodes.append(outcome.mesh.nodes)
    assert nodes == sorted(set(nodes)), nodes  # every halving refines


def test_unit_cube_with_named_boundaries(tmp_path: Path) -> None:
    def cube(data: Any) -> None:
        data["geometry"] = {"shape": "box", "min": [0, 0, 0], "max": [1, 1, 1]}
        data["mesh"]["size"] = 0.25

    outcome = mesh(case_from("unit_square.yaml", cube), tmp_path)
    assert outcome.mesh is not None, outcome.issues
    assert outcome.mesh.dimension == 3
    assert set(outcome.mesh.regions) == {"domain", "xmin", "xmax", "ymin", "ymax", "zmin", "zmax"}


def test_second_order_mesh(tmp_path: Path) -> None:
    first = mesh(case_from("unit_square.yaml"), tmp_path / "a").mesh
    second = mesh(
        case_from("unit_square.yaml", lambda d: d["mesh"].update(order=2)), tmp_path / "b"
    ).mesh
    assert first is not None
    assert second is not None
    assert second.cells == first.cells
    assert second.nodes > first.nodes


def test_regions_from_selectors(tmp_path: Path) -> None:
    def regions(data: Any) -> None:
        data["regions"] = {
            "left_box": {"dim": "boundary", "select": {"box": {"min": [-1, -1], "max": [0, 2]}}},
            "top_line": {
                "dim": "boundary",
                "select": {"plane": {"point": [0, 1], "normal": [0, 1]}},
            },
            "by_tag": {"dim": "domain", "select": {"tags": [1]}},
        }
        data["physics"]["body"]["region"] = "by_tag"
        data["physics"]["body"]["boundary_conditions"][0]["boundary"] = "top_line"

    outcome = mesh(case_from("unit_square.yaml", regions), tmp_path)
    assert outcome.mesh is not None, outcome.issues
    assert {"left_box", "top_line", "by_tag"} <= set(outcome.mesh.regions)


def test_geo_file_with_physical_groups(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        "geometry: {file: plate_with_hole.geo}\nmesh: {generator: gmsh, size: 0.1}",
    )
    text = text.replace("region: domain", "region: plate") + (
        "    boundary_conditions:\n      - {boundary: hole, type: temperature, value: 400}\n"
    )
    outcome = mesh(case_from(text, base=HERE), tmp_path)
    assert outcome.mesh is not None, outcome.issues
    assert {n: r.kind for n, r in outcome.mesh.regions.items()} == {
        "plate": "domain",
        "hole": "boundary",
        "left": "boundary",
    }


def test_unknown_region_from_a_file_is_reported(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        "geometry: {file: plate_with_hole.geo}\nmesh: {generator: gmsh, size: 0.1}",
    )
    text = text.replace("region: domain", "region: plate") + (
        "    boundary_conditions:\n"
        "      - {boundary: hol, type: temperature, value: 400}\n"
        "      - {boundary: plate, type: temperature, value: 300}\n"
    )
    outcome = mesh(case_from(text, base=HERE), tmp_path)
    assert outcome.mesh is None
    assert [(i.code, i.pointer) for i in outcome.issues] == [
        ("reference.unknown_region", "/physics/body/boundary_conditions/0/boundary"),
        ("reference.wrong_region_kind", "/physics/body/boundary_conditions/1/boundary"),
    ]
    assert outcome.issues[0].alternatives == ("hole", "left")


def test_step_file(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        "geometry: {file: cylinder.step}\nmesh: {generator: gmsh, size: 0.15}\n"
        "regions:\n  solid: {dim: domain, select: {tags: [1]}}\n"
        "  top: {dim: boundary, select: {plane: {point: [0, 0, 1], normal: [0, 0, 1]}}}",
    ).replace("region: domain", "region: solid")
    outcome = mesh(case_from(text, base=HERE), tmp_path)
    assert outcome.mesh is not None, outcome.issues
    assert outcome.mesh.dimension == 3
    assert {n: r.kind for n, r in outcome.mesh.regions.items()} == {
        "solid": "domain",
        "top": "boundary",
    }


def test_existing_mesh_file_keeps_its_groups(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        "geometry: {file: plate_with_hole.geo}\nmesh: {generator: gmsh, size: 0.1}",
    ).replace("region: domain", "region: plate")
    made = mesh(case_from(text, base=HERE), tmp_path / "first").mesh
    assert made is not None
    reread = MINIMAL.replace("mesh: {generator: gmsh, size: 0.25}", f"mesh: {{file: {made.path}}}")
    outcome = mesh(case_from(reread.replace("region: domain", "region: plate")), tmp_path / "again")
    assert outcome.mesh is not None, outcome.issues
    assert set(outcome.mesh.regions) == {"plate", "hole", "left"}
    assert outcome.mesh.cells == made.cells
    # The names written are those of the regions, each on its own group.
    text = outcome.mesh.path.read_text("utf-8")
    names = text.split("$PhysicalNames\n", 1)[1].split("$EndPhysicalNames", 1)[0]
    assert sorted(names.splitlines()[1:]) == ['1 1 "hole"', '1 2 "left"', '2 3 "plate"']


def test_missing_file(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        "geometry: {file: nowhere.geo}\nmesh: {generator: gmsh, size: 0.1}",
    )
    outcome = mesh(case_from(text, base=HERE), tmp_path)
    assert [(i.code, i.pointer) for i in outcome.issues] == [
        ("mesh.file_not_found", "/geometry/file")
    ]


def test_selection_problems(tmp_path: Path) -> None:
    def regions(data: Any) -> None:
        data["regions"] = {
            "nothing": {"dim": "boundary", "select": {"box": {"min": [5, 5], "max": [6, 6]}}},
            "no_tag": {"dim": "domain", "select": {"tags": [99]}},
        }

    outcome = mesh(case_from("unit_square.yaml", regions), tmp_path)
    assert outcome.mesh is None
    assert [(i.code, i.pointer) for i in outcome.issues] == [
        ("mesh.empty_selection", "/regions/nothing/select"),
        ("mesh.unknown_tag", "/regions/no_tag/select/tags"),
    ]


def test_empty_shape(tmp_path: Path) -> None:
    def flat(data: Any) -> None:
        data["geometry"]["max"] = [1, 0]

    outcome = mesh(case_from("unit_square.yaml", flat), tmp_path)
    assert [(i.code, i.pointer) for i in outcome.issues] == [("mesh.empty_shape", "/geometry")]


def test_geometry_without_a_domain(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        "geometry: {file: curve_only.geo}\nmesh: {generator: gmsh, size: 0.1}",
    )
    outcome = mesh(case_from(text, base=HERE), tmp_path)
    assert [(i.code, i.pointer) for i in outcome.issues] == [("mesh.no_domain", "")]


def test_every_mesh_code_is_produced_by_a_test() -> None:
    from omsys.model.errors import registered_codes

    tested = {
        "mesh.file_not_found",
        "mesh.no_domain",
        "mesh.empty_shape",
        "mesh.empty_selection",
        "mesh.unknown_tag",
    }
    assert {c.code for c in registered_codes() if c.code.startswith("mesh.")} == tested


def test_gmsh_never_loads_into_this_process() -> None:
    import sys

    assert "gmsh" not in sys.modules
