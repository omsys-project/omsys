"""Tests for the Gmsh mesher, run in Gmsh's own environment (ADR 0033, ADR 0054).

The unit square and unit cube are meshed with their named boundaries, as the
milestone requires. Gmsh never loads into the test process: every call goes
through the isolated runner. Locally the tests are skipped when the ``gmsh``
environment is not installed (``pixi install -e gmsh``); in CI they must run.
"""

import json
import math
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from omsys.adapters.gmsh import GMSH_MESHER, gmsh_environment_python
from omsys.cli import commands
from omsys.model.case_text import parse_case_text
from omsys.model.validation import validate_case
from omsys.pipeline.interfaces import Mesher, MeshOutcome, SICase
from omsys.pipeline.internal.msh import read_gmsh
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


def test_points_of_a_script_without_a_size_get_the_cases(tmp_path: Path) -> None:
    # Gmsh takes a tenth of the diagonal there, which capped the size silently (ADR 0008).
    cells = {}
    for name, own in (("none", ""), ("own", ", 0.05")):
        script = "".join(
            f"Point({n}) = {{{x}, {y}, 0{own if n == 1 else ''}}};\n"
            for n, (x, y) in enumerate([(0, 0), (1, 0), (1, 1), (0, 1)], start=1)
        )
        script += "Line(1) = {1, 2};\nLine(2) = {2, 3};\nLine(3) = {3, 4};\nLine(4) = {4, 1};\n"
        script += "Curve Loop(1) = {1, 2, 3, 4};\nPlane Surface(1) = {1};\n"
        script += 'Physical Surface("domain") = {1};\nPhysical Curve("xmin") = {4};\n'
        (tmp_path / f"{name}.geo").write_text(script, "utf-8")
        text = MINIMAL.replace(
            "mesh: {generator: gmsh, size: 0.25}",
            f"geometry: {{file: {name}.geo}}\nmesh: {{generator: gmsh, size: 0.5}}",
        )
        outcome = mesh(case_from(text, base=tmp_path), tmp_path / name)
        assert outcome.mesh is not None, outcome.issues
        cells[name] = outcome.mesh.cells
    assert cells["none"] < 20  # a tenth of the diagonal gives more than 100
    assert cells["own"] > 3 * cells["none"]  # a size the script sets stays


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


def combined(*parts: str) -> str:
    """Return a case with parts such as ``"plate add rectangle, min: [0, 0], max: [1, 1]"``."""
    listed = []
    for part in parts:
        name, operation, one = part.split(" ", 2)
        listed.append(f"    - {{name: {name}, {operation}: {{shape: {one}}}}}\n")
    return f"{MINIMAL}geometry:\n  parts:\n{''.join(listed)}"


def test_round_shapes_name_their_sides(tmp_path: Path) -> None:
    for text, names in (
        ("disk, centre: [1, 2], radius: 1", {"edge"}),
        ("cylinder, start: [0, 0, 0], end: [1, 1, 1], radius: 1", {"side", "start", "end"}),
    ):
        outcome = mesh(case_from(shape(text)), tmp_path / text[:4])
        assert outcome.mesh is not None, outcome.issues
        assert set(outcome.mesh.regions) == {"domain", *names}
    start, end = outcome.mesh.regions["start"], outcome.mesh.regions["end"]
    assert start.low[0] < 0 < start.high[0] and end.low[0] < 1 < end.high[0]


PLATE = "plate add rectangle, min: [0, 0], max: [4, 2]"
SIDES = {"plate_xmin", "plate_xmax", "plate_ymin", "plate_ymax"}


@pytest.mark.parametrize(
    ("parts", "names"),
    [
        ([PLATE, "hole subtract disk, centre: [2, 1], radius: 0.3"], SIDES | {"hole_edge"}),
        (  # round ends on both sides: the plate's own ends are inside, and no boundary
            [
                PLATE,
                "left add disk, centre: [0, 1], radius: 1",
                "right add disk, centre: [4, 1], radius: 1",
            ],
            {"plate_ymin", "plate_ymax", "left_edge", "right_edge"},
        ),
        (
            [
                "one add disk, centre: [0, 0], radius: 1",
                "two intersect disk, centre: [1, 0], radius: 1",
            ],
            {"one_edge", "two_edge"},
        ),
        (
            [
                "block add box, min: [0, 0, 0], max: [4, 2, 1]",
                "bore subtract cylinder, start: [2, 1, 0.5], end: [2, 1, 2], radius: 0.5",
            ],
            {f"block_{a}{b}" for a in "xyz" for b in ("min", "max")} | {"bore_side", "bore_start"},
        ),
    ],
)
def test_parts_name_the_boundaries(parts: list[str], names: set[str], tmp_path: Path) -> None:
    outcome = mesh(case_from(combined(*parts)), tmp_path)
    assert outcome.issues == []
    assert outcome.mesh is not None
    assert set(outcome.mesh.regions) == {"domain", *names}


def test_sides_in_one_plane_that_meet_are_one_boundary(tmp_path: Path) -> None:
    text = combined(PLATE, "arm add rectangle, min: [0, 0], max: [1, 4]")
    outcome = mesh(case_from(text), tmp_path)
    assert outcome.mesh is not None, outcome.issues
    regions = outcome.mesh.regions
    for names in (("plate_xmin", "arm_xmin"), ("plate_ymin", "arm_ymin")):
        one, other = (regions[n] for n in names)
        assert one.tag == other.tag  # the boundary has both names, and one group
        assert one.measure == pytest.approx(4)
    assert regions["plate_ymax"].measure == pytest.approx(3)


@pytest.mark.parametrize(
    "template",
    [
        "plate_with_hole, part: whole, width: 2, height: 1, hole_radius: 0.2",
        "plate_with_hole, part: quarter, width: 2, height: 1, hole_radius: 0.2",
        "l_bracket, height: 2, length: 1, thickness: 0.3, fillet_radius: 0.1",
        "pipe_sector, inner_radius: 1, outer_radius: 2, angle: 30 deg",
        "pipe_sector, inner_radius: 1, outer_radius: 2, angle: 300 deg",
    ],
)
def test_a_template_has_the_boundaries_it_names(template: str, tmp_path: Path) -> None:
    from omsys.model.shapes import sides

    case = case_from(f"{MINIMAL}geometry: {{template: {template}}}\n")
    outcome = mesh(case, tmp_path)
    assert outcome.issues == []
    assert outcome.mesh is not None
    geometry = case.model_dump(mode="json")["case"]["geometry"]
    assert set(outcome.mesh.regions) == {"domain", *sides(geometry)}


@pytest.mark.parametrize(
    ("part", "code"),
    [
        ("away subtract disk, centre: [9, 9], radius: 1", "mesh.part_without_effect"),
        ("within add disk, centre: [2, 1], radius: 0.5", "mesh.part_without_effect"),
        ("over subtract disk, centre: [2, 1], radius: 9", "mesh.empty_shape"),
    ],
)
def test_parts_that_do_nothing_or_leave_nothing(part: str, code: str, tmp_path: Path) -> None:
    outcome = mesh(case_from(combined(PLATE, part)), tmp_path)
    operation = part.split()[1]
    assert [(i.code, i.pointer) for i in outcome.issues] == [
        (code, f"/geometry/parts/1/{operation}")
    ]


def test_a_side_cut_away_is_an_unknown_region(tmp_path: Path) -> None:
    text = combined(PLATE, "end subtract rectangle, min: [3, -1], max: [5, 3]").replace(
        "    material: steel\n",
        "    material: steel\n    boundary_conditions:\n"
        "      - {boundary: plate_xmax, type: temperature, value: 300 K}\n",
    )
    (issue,) = mesh(case_from(text), tmp_path).issues
    assert issue.code == "reference.unknown_region"
    assert "end_xmin" in issue.alternatives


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
        "geometry: {file: cylinder.step}\nmesh: {generator: gmsh, size: 0.15 mm}\n"
        "regions:\n  solid: {dim: domain, select: {tags: [1]}}\n"
        "  top: {dim: boundary, select: {plane: {point: [0, 0, 1 mm], normal: [0, 0, 1]}}}",
    ).replace("region: domain", "region: solid")  # the file is in millimetres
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


def test_geometry_without_a_domain(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        "geometry: {file: curve_only.geo}\nmesh: {generator: gmsh, size: 0.1}",
    )
    outcome = mesh(case_from(text, base=HERE), tmp_path)
    assert [(i.code, i.pointer) for i in outcome.issues] == [("mesh.no_domain", "")]


def groups_of(outcome: MeshOutcome) -> dict[str, list[int]]:
    """Return the geometry entities of each physical group, read from the mesh file."""
    assert outcome.mesh is not None, outcome.issues
    text = outcome.mesh.path.read_text("utf-8")
    lines = text.split("$PhysicalNames\n", 1)[1].split("$EndPhysicalNames", 1)[0].splitlines()[1:]
    names = {tuple(line.split()[:2]): line.split()[2].strip('"') for line in lines}
    entities = text.split("$Entities\n", 1)[1].split("$EndEntities", 1)[0].splitlines()
    counts = [int(n) for n in entities[0].split()]
    found: dict[str, list[int]] = {name: [] for name in names.values()}
    at = 1 + counts[0]
    for dim in (1, 2, 3):
        for line in entities[at : at + counts[dim]]:
            fields = line.split()
            for k in range(int(fields[7])):
                found[names[(str(dim), fields[8 + k])]].append(int(fields[0]))
        at += counts[dim]
    return found


def shape_case(low: str, high: str, size: str, conditions: str, regions: str = "") -> SICase:
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        f"geometry: {{shape: rectangle, min: {low}, max: {high}}}\n"
        f"mesh: {{generator: gmsh, size: {size}}}\n{regions}",
    )
    return case_from(text + f"    boundary_conditions:\n{conditions}")


def geo_case(
    file: str, base: Path, *, regions: str = "", rest: str = "", domain: str = "domain"
) -> SICase:
    text = MINIMAL.replace("region: domain", f"region: {domain}").replace(
        "mesh: {generator: gmsh, size: 0.25}",
        f"geometry: {{file: {file}}}\nmesh: {{generator: gmsh, size: 0.3}}\n{regions}",
    )
    return case_from(text + rest, base=base)


def test_regions_of_the_same_entities_share_a_group(tmp_path: Path) -> None:
    # An engine reads one tag per facet: in two groups, one condition was dropped (ADR 0074).
    case = shape_case(
        "[0, 0]",
        "[1, 1]",
        "0.25",
        "      - {boundary: left, type: temperature, value: 300}\n"
        "      - {boundary: right, type: temperature, value: 400}\n",
        "regions:\n"
        "  left: {dim: boundary, select: {plane: {point: [0, 0], normal: [1, 0]}}}\n"
        "  right: {dim: boundary, select: {box: {min: [1, 0], max: [1, 1]}}}\n"
        "  sides: {dim: boundary, select: {tags: [2, 4]}}\n",
    )
    outcome = mesh(case, tmp_path)
    groups = groups_of(outcome)
    assert outcome.mesh is not None
    regions = outcome.mesh.regions
    assert regions["left"].tag == regions["xmin"].tag
    assert regions["right"].tag == regions["xmax"].tag
    assert "sides" not in regions  # unused, and it overlaps both
    assert (groups["left"], groups["right"]) == ([4], [2])
    owned = [e for name in ("left", "right", "ymin", "ymax") for e in groups[name]]
    assert sorted(owned) == [1, 2, 3, 4]


def test_used_regions_that_overlap_in_part_are_refused(tmp_path: Path) -> None:
    case = shape_case(
        "[0, 0]",
        "[1, 1]",
        "0.25",
        "      - {boundary: xmin, type: temperature, value: 300}\n"
        "      - {boundary: sides, type: temperature, value: 400}\n",
        "regions:\n  sides: {dim: boundary, select: {tags: [2, 4]}}\n",
    )
    outcome = mesh(case, tmp_path)
    assert outcome.mesh is None
    assert [(i.code, i.pointer, i.found) for i in outcome.issues] == [
        ("mesh.overlapping_regions", "/physics/body/boundary_conditions/1/boundary", "sides")
    ]


TWO_SQUARES = """SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 1};
Rectangle(2) = {1, 0, 0, 1, 1};
Coherence;
Physical Surface("all") = {1, 2};
Physical Surface("part") = {1};
"""


def test_an_unused_part_of_the_domain_is_left_out(tmp_path: Path) -> None:
    (tmp_path / "two.geo").write_text(TWO_SQUARES, "utf-8")
    whole = geo_case("two.geo", tmp_path, domain="all")
    assert groups_of(mesh(whole, tmp_path / "a")) == {"all": [1, 2]}
    # Solving on the part would drop the other cells from the mesh: refused.
    outcome = mesh(geo_case("two.geo", tmp_path, domain="part"), tmp_path / "b")
    assert [i.code for i in outcome.issues] == ["mesh.overlapping_regions"]


def test_a_named_domain_without_physics_is_refused(tmp_path: Path) -> None:
    # Its cells would stay in the mesh, and an iterative solve would report 0 K there.
    script = TWO_SQUARES.replace('"all") = {1, 2}', '"rest") = {2}')
    (tmp_path / "two.geo").write_text(script, "utf-8")
    outcome = mesh(geo_case("two.geo", tmp_path, domain="part"), tmp_path / "a")
    assert outcome.mesh is None
    assert [(i.code, i.pointer, i.found) for i in outcome.issues] == [
        ("mesh.domain_without_physics", "/physics/body/region", "rest")
    ]
    # Without a name the other square is not in the mesh, which then holds the part alone.
    unnamed = script.replace('Physical Surface("rest") = {2};\n', "")
    (tmp_path / "two.geo").write_text(unnamed, "utf-8")
    made = mesh(geo_case("two.geo", tmp_path, domain="part"), tmp_path / "b")
    assert groups_of(made) == {"part": [1]}


THREE_SQUARES = """SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 1};
Rectangle(2) = {1, 0, 0, 1, 1};
Rectangle(3) = {2, 0, 0, 1, 1};
Coherence;
Physical Surface("one") = {1};
Physical Surface("two") = {2};
Physical Surface("three") = {3};
Physical Curve("cold") = {4};
Physical Curve("middle") = {2};
"""


def layers(tmp_path: Path, script: str, materials: str, mesh_keys: str = "") -> SICase:
    """Return heat conduction in squares side by side, each with a material (ADR 0111)."""
    (tmp_path / "squares.geo").write_text(script, "utf-8")
    second = ", b: {conductivity: 2}" if ": b" in materials else ""
    return case_from(
        "schema: omsys/v0.1\n"
        "problem: {kind: field}\n"
        "geometry: {file: squares.geo}\n"
        f"mesh: {{generator: gmsh, size: 0.5{mesh_keys}}}\n"
        f"materials: {{a: {{conductivity: 1}}{second}}}\n"
        "physics:\n"
        "  body:\n"
        "    type: heat_transfer\n"
        f"    materials: {materials}\n"
        "    boundary_conditions:\n"
        "      - {boundary: cold, type: temperature, value: 300}\n"
        "      - {boundary: middle, type: heat_flux, value: 5}\n",
        base=tmp_path,
    )


def test_a_physics_has_a_group_for_each_of_its_domains(tmp_path: Path) -> None:
    case = layers(tmp_path, THREE_SQUARES, "{one: a, two: b, three: a}")
    outcome = mesh(case, tmp_path / "a")
    groups = groups_of(outcome)
    assert [groups[name] for name in ("one", "two", "three")] == [[1], [2], [3]]


def test_a_domain_is_left_out_on_purpose_only(tmp_path: Path) -> None:
    refused = mesh(layers(tmp_path, THREE_SQUARES, "{one: a, two: b}"), tmp_path / "a")
    assert [(i.code, i.pointer, i.found) for i in refused.issues] == [
        ("mesh.domain_without_physics", "/physics/body/materials/one", "three")
    ]
    case = layers(tmp_path, THREE_SQUARES, "{one: a, two: b}", ", leave_out: [three]")
    outcome = mesh(case, tmp_path / "b")
    assert outcome.mesh is not None, outcome.issues
    assert "three" not in groups_of(outcome)


def test_domains_that_share_no_edge_are_refused(tmp_path: Path) -> None:
    script = THREE_SQUARES.replace("Coherence;\n", "")
    case = layers(tmp_path, script, "{one: a, two: b, three: a}")
    outcome = mesh(case, tmp_path / "a")
    assert outcome.mesh is None
    assert [(i.code, i.pointer, i.found) for i in outcome.issues] == [
        ("mesh.domains_not_joined", "/physics/body/materials/two", "two")
    ]


def test_a_flux_inside_the_body_is_refused(tmp_path: Path) -> None:
    from omsys.pipeline.internal.boundaries import inner_boundary_issues

    def issues(materials: str, keys: str, name: str) -> list[tuple[str, str]]:
        case = layers(tmp_path, THREE_SQUARES, materials, keys)
        outcome = mesh(case, tmp_path / name)
        assert outcome.mesh is not None, outcome.issues
        data = case.case.model_dump(mode="json", exclude_none=True)
        return [(i.code, i.pointer) for i in inner_boundary_issues(data, outcome.mesh)]

    inside = ("mesh.condition_inside_the_body", "/physics/body/boundary_conditions/1/boundary")
    assert issues("{one: a, two: b, three: a}", "", "a") == [inside]
    # With the squares beyond it left out, the same edge is on the outside.
    assert issues("{one: a}", ", leave_out: [two, three]", "b") == []


COUPLED = ROOT / "benchmarks" / "coupled"


def parts_of(change: Callable[[Any], None] | None = None) -> dict[str, SICase]:
    from omsys.pipeline.internal.coupling import parts

    return parts(case_from("strong_slabs.case.yaml", change, base=COUPLED))


def test_each_block_of_a_coupled_case_has_a_mesh_of_its_own_domain(tmp_path: Path) -> None:
    both = parts_of()
    a, b = (mesh(both[name], tmp_path / name).mesh for name in ("a", "b"))
    assert a is not None and b is not None
    assert set(a.regions) == {"left", "cold", "middle"}
    assert set(b.regions) == {"right", "middle", "hot"}
    for part in (a, b):  # the numbers are of what is in the file, not of the whole geometry
        found = read_gmsh(part.path)
        cells = found.groups[2, part.regions["left" if part is a else "right"].tag].elements
        assert part.cells == len(cells)
        assert part.nodes == len({n for _, nodes in cells for n in nodes}) == len(found.nodes)


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        (
            lambda d: d["physics"]["a"]["boundary_conditions"][0].update(boundary="hot"),
            "/physics/a/boundary_conditions/0/boundary",
        ),
        (lambda d: d["coupling"]["contact"].update(interface="far"), "/coupling/contact/interface"),
    ],
    ids=["condition", "interface"],
)
def test_a_boundary_of_the_other_block_is_refused(
    change: Callable[[Any], None], pointer: str, tmp_path: Path
) -> None:
    def changed(data: Any) -> None:
        far = {"select": {"plane": {"point": [2, 0], "normal": [1, 0]}}}
        data["regions"]["far"] = {"dim": "boundary", **far}
        change(data)

    outcome = mesh(parts_of(changed)["a"], tmp_path)
    assert outcome.mesh is None
    assert [(i.code, i.pointer) for i in outcome.issues] == [
        ("mesh.boundary_of_other_domain", pointer)
    ]


@pytest.mark.parametrize(
    ("high", "size"), [("[5e-7, 5e-7]", "1e-7"), ("[1, 1e-6]", "0.01")], ids=["tiny", "thin"]
)
def test_sides_of_small_and_thin_shapes_stay_apart(high: str, size: str, tmp_path: Path) -> None:
    # A tolerance of a micrometre gave each side all four edges (ADR 0074).
    width = high[1:].split(",")[0]
    case = shape_case(
        "[0, 0]",
        high,
        size,
        "      - {boundary: low, type: temperature, value: 300}\n",
        "regions:\n"
        "  low: {dim: boundary, select: {plane: {point: [0, 0], normal: [0, 1]}}}\n"
        f"  boxed: {{dim: boundary, select: {{box: {{min: [0, 0], max: [{width}, 0]}}}}}}\n",
    )
    outcome = mesh(case, tmp_path)
    groups = groups_of(outcome)
    assert {n: groups[n] for n in ("xmin", "xmax", "ymax", "low")} == {
        "xmin": [4],
        "xmax": [2],
        "ymax": [3],
        "low": [1],
    }
    assert outcome.mesh is not None
    tags = {outcome.mesh.regions[name].tag for name in ("low", "ymin", "boxed")}
    assert len(tags) == 1


HALF_DISC = """SetFactory("OpenCASCADE");
Point(1) = {0, -1, 0}; Point(2) = {0, 1, 0}; Point(3) = {0, 0, 0};
Line(1) = {1, 2}; Circle(2) = {1, 3, 2};
Curve Loop(1) = {2, -1}; Plane Surface(1) = {1};
Physical Surface("domain") = {1};
"""
HALF_BALL = """SetFactory("OpenCASCADE");
Sphere(1) = {0, 0, 0, 1, 0, Pi/2, 2*Pi};
Physical Volume("domain") = {1};
"""


@pytest.mark.parametrize(
    ("script", "point", "normal"),
    [(HALF_DISC, "[0, 0]", "[1, 0]"), (HALF_BALL, "[0, 0, 0]", "[0, 0, 1]")],
    ids=["arc", "dome"],
)
def test_a_plane_does_not_select_what_curves_out_of_it(
    script: str, point: str, normal: str, tmp_path: Path
) -> None:
    (tmp_path / "half.geo").write_text(script, "utf-8")
    case = geo_case(
        "half.geo",
        tmp_path,
        regions=f"regions: {{flat: {{dim: boundary, select: {{plane: {{point: {point}, "
        f"normal: {normal}}}}}}}}}",
        rest="    boundary_conditions:\n      - {boundary: flat, type: temperature, value: 300}\n",
    )
    made = mesh(case, tmp_path / "first")
    assert len(groups_of(made)["flat"]) == 1
    # A mesh file has no curves to sample: its nodes are looked at instead.
    assert made.mesh is not None
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        f"mesh: {{file: {made.mesh.path}}}\nregions: {{again: {{dim: boundary, "
        f"select: {{plane: {{point: {point}, normal: {normal}}}}}}}}}",
    )
    again = mesh(case_from(text), tmp_path / "again")
    assert again.mesh is not None, again.issues
    assert again.mesh.regions["again"].tag == again.mesh.regions["flat"].tag


def test_every_mesh_code_is_produced_by_a_test() -> None:
    from omsys.model.errors import registered_codes

    tested = {
        "mesh.file_not_found",
        "mesh.no_domain",
        "mesh.empty_shape",  # checked during validation: tests/model/cases/rejected
        "mesh.boundary_of_other_domain",
        "mesh.domain_without_physics",
        "mesh.domains_not_joined",
        "mesh.blocks_do_not_fit",  # so is this: tests/adapters/fenicsx
        "mesh.condition_inside_the_body",  # checked once the mesh is there, by the core
        "mesh.empty_selection",
        "mesh.unknown_tag",
        "mesh.overlapping_regions",
        "mesh.file_has_fields",
        "mesh.not_refined",
        "mesh.inverted_elements",
        "mesh.poor_elements",
        "mesh.part_without_effect",
    }
    assert {c.code for c in registered_codes() if c.code.startswith("mesh.")} == tested


def test_gmsh_never_loads_into_this_process() -> None:
    import sys

    assert "gmsh" not in sys.modules


# --- finer near regions (ADR 0101) -----------------------------------------------------


HOLE = MINIMAL.replace(
    "mesh: {generator: gmsh, size: 0.25}",
    "geometry: {file: plate_with_hole.geo}\nmesh: {generator: gmsh, size: 0.25}",
).replace("region: domain", "region: plate")
PART = MINIMAL.replace(
    "mesh: {generator: gmsh, size: 0.25}",
    "geometry: {file: cylinder.step}\nmesh: {generator: gmsh, size: 0.25}\n"
    "regions:\n  solid: {dim: domain, select: {tags: [1]}}\n"
    "  top: {dim: boundary, select: {plane: {point: [0, 0, 1 mm], normal: [0, 0, 1]}}}",
).replace("region: domain", "region: solid")


def shape(text: str) -> str:
    return MINIMAL.replace("mesh:", f"geometry: {{shape: {text}}}\nmesh:")


@pytest.mark.parametrize(
    ("text", "near", "size", "distance"),
    [
        (shape("rectangle, min: [0, 0], max: [1, 1]"), "xmin", 0.02, 0.5),
        (shape("box, min: [0, 0, 0], max: [1, 1, 1]"), "zmax", 0.05, 0.5),
        (HOLE, "hole", 0.02, 0.5),
        (PART.replace("size: 0.25", "size: 0.25 mm"), "top", 5e-5, 5e-4),
    ],
    ids=["rectangle", "box", "geo", "step"],
)
def test_finer_near_a_boundary(
    text: str, near: str, size: float, distance: float, tmp_path: Path
) -> None:
    refine = f", refine: [{{near: {near}, size: {size}, distance: {distance}}}]"
    at = text.index("size: 0.25") + len("size: 0.25")
    at += len(" mm") if text[at : at + 3] == " mm" else 0
    fine = mesh(case_from(text[:at] + refine + text[at:], base=HERE), tmp_path / "fine")
    coarse = mesh(case_from(text, base=HERE), tmp_path / "coarse")
    assert fine.mesh is not None, fine.issues
    assert coarse.mesh is not None and coarse.mesh.refinements == []
    (made,) = fine.mesh.refinements
    assert (made.near, made.size, made.distance) == (near, size, distance)
    assert 0.5 * size < made.edge < 1.2 * size
    assert fine.mesh.cells > 2 * coarse.mesh.cells


def test_the_size_grows_evenly_from_the_region(tmp_path: Path) -> None:
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        "geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}\n"
        "mesh: {generator: gmsh, size: 0.1, refine: [{near: xmin, size: 0.01, distance: 0.9}]}",
    )
    outcome = mesh(case_from(text), tmp_path)
    assert outcome.mesh is not None, outcome.issues
    for x, edge in edges(outcome.mesh.path):
        asked = 0.01 + 0.1 * x
        assert edge < 1.8 * asked, x  # near the size everywhere, whatever the distance
    middle = [edge for x, edge in edges(outcome.mesh.path) if 0.4 < x < 0.6]
    assert 0.035 < sum(middle) / len(middle) < 0.07  # 0.06 asked halfway


def edges(path: Path) -> list[tuple[float, float]]:
    """Return the edges of a mesh's triangles: the x of the middle, and the length."""
    script = (
        "import gmsh, json, math, sys\n"
        "gmsh.initialize(); gmsh.option.setNumber('General.Terminal', 0); gmsh.open(sys.argv[1])\n"
        "tags, xyz, _ = gmsh.model.mesh.getNodes()\n"
        "at = {int(t): [float(v) for v in xyz[3*i:3*i+3]] for i, t in enumerate(tags)}\n"
        "n = [int(v) for v in gmsh.model.mesh.getElementEdgeNodes(2)]\n"
        "ends = [(at[a], at[b]) for a, b in zip(n[::2], n[1::2])]\n"
        "print(json.dumps([[(a[0] + b[0]) / 2, math.dist(a, b)] for a, b in ends]))\n"
    )
    command = [*gmsh_environment().python, "-c", script, str(path)]
    done = subprocess.run(command, capture_output=True, text=True, check=True)
    return [(x, length) for x, length in json.loads(done.stdout.splitlines()[-1])]


def test_finer_in_a_part_of_the_domain(tmp_path: Path) -> None:
    (tmp_path / "halves.geo").write_text(
        'SetFactory("OpenCASCADE");\nRectangle(1) = {0, 0, 0, 1, 1};\n'
        "Rectangle(2) = {1, 0, 0, 1, 1};\nCoherence;\n"
        'Physical Surface("all") = {1, 2};\nPhysical Curve("left") = {4};\n'
    )
    text = MINIMAL.replace(
        "mesh: {generator: gmsh, size: 0.25}",
        "geometry: {file: halves.geo}\nregions: {right: {dim: domain, select: {tags: [2]}}}\n"
        "mesh: {generator: gmsh, size: 0.2, refine: [{near: right, size: 0.05, distance: 0.3}]}",
    ).replace("region: domain", "region: all")
    outcome = mesh(case_from(text, base=tmp_path), tmp_path / "run")
    assert outcome.mesh is not None, outcome.issues
    (made,) = outcome.mesh.refinements
    assert 0.03 < made.edge < 0.06


def test_refinements_that_cannot_be_made(tmp_path: Path) -> None:
    square = 'SetFactory("OpenCASCADE");\nRectangle(1) = {0, 0, 0, 1, 1};\n'
    groups = 'Physical Surface("all") = {1};\nPhysical Curve("left") = {4};\n'
    files = {
        "fields": 'Field[1] = MathEval;\nField[1].F = "0.1";\nBackground Field = 1;\n',
        "fixed": "Transfinite Curve{1:4} = 3;\nTransfinite Surface{1};\n",
        "plain": "",
    }
    codes = {}
    for name, extra in files.items():
        (tmp_path / f"{name}.geo").write_text(square + groups + extra)
        near = "nowhere" if name == "plain" else "left"
        text = MINIMAL.replace(
            "mesh: {generator: gmsh, size: 0.25}",
            f"geometry: {{file: {name}.geo}}\nmesh: {{generator: gmsh, size: 0.5, "
            f"refine: [{{near: {near}, size: 0.05, distance: 0.3}}]}}",
        ).replace("region: domain", "region: all")
        outcome = mesh(case_from(text, base=tmp_path), tmp_path / name)
        assert outcome.mesh is None
        codes[name] = [(i.code, i.pointer) for i in outcome.issues]
    assert codes == {
        "fields": [("mesh.file_has_fields", "/mesh/refine")],
        "fixed": [("mesh.not_refined", "/mesh/refine/0")],
        "plain": [("reference.unknown_region", "/mesh/refine/0/near")],
    }


# --- what the mesh turned out to be (ADR 0102) -------------------------------------------


def test_the_size_of_every_region(tmp_path: Path) -> None:
    outcome = mesh(
        case_from(HOLE.replace("size: 0.25", "size: 0.1, order: 2"), base=HERE), tmp_path
    )
    assert outcome.mesh is not None and outcome.issues == []
    plate, hole = (outcome.mesh.regions[n] for n in ("plate", "hole"))
    assert plate.measure == pytest.approx(2 - math.pi * 0.2**2, rel=1e-4)
    assert hole.measure == pytest.approx(2 * math.pi * 0.2, rel=1e-4)  # curved edges
    assert (plate.low, plate.high) == ([0, 0], pytest.approx([2, 1]))
    assert hole.low == pytest.approx([0.8, 0.3], abs=0.01)
    assert plate.elements == outcome.mesh.cells
    assert hole.quality is None
    assert plate.quality is not None
    assert 0.3 < plate.quality.minimum <= plate.quality.percentile_5 <= plate.quality.median <= 1
    assert plate.quality.poor == 0


def test_the_volume_of_a_curved_solid(tmp_path: Path) -> None:
    text = PART.replace("size: 0.25", "size: 0.2 mm, order: 2")
    outcome = mesh(case_from(text, base=HERE), tmp_path)
    assert outcome.mesh is not None, outcome.issues
    solid, top = (outcome.mesh.regions[n] for n in ("solid", "top"))
    assert solid.measure == pytest.approx(math.pi * 0.3e-3**2 * 1e-3, rel=1e-3)
    assert top.measure == pytest.approx(math.pi * 0.3e-3**2, rel=1e-3)


NODES = '$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$PhysicalNames\n1\n2 1 "all"\n$EndPhysicalNames\n'


def mesh_file(
    path: Path, points: list[tuple[float, float]], cells: list[tuple[int, ...]]
) -> SICase:
    """Write a mesh of triangles and quadrilaterals, and return a case on it."""
    kinds = {3: 2, 4: 3}
    path.write_text(
        NODES
        + f"$Nodes\n{len(points)}\n"
        + "".join(f"{i} {x} {y} 0\n" for i, (x, y) in enumerate(points, 1))
        + f"$EndNodes\n$Elements\n{len(cells)}\n"
        + "".join(
            f"{i} {kinds[len(c)]} 2 1 1 {' '.join(map(str, c))}\n" for i, c in enumerate(cells, 1)
        )
        + "$EndElements\n"
    )
    text = MINIMAL.replace("{generator: gmsh, size: 0.25}", f"{{file: {path.name}}}")
    return case_from(text.replace("region: domain", "region: all"), base=path.parent)


def test_badly_shaped_elements(tmp_path: Path) -> None:
    square = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    backwards = mesh(mesh_file(tmp_path / "a.msh", square, [(1, 3, 2), (1, 4, 3)]), tmp_path / "a")
    assert backwards.mesh is not None and backwards.issues == []  # only listed the other way
    assert backwards.mesh.regions["all"].measure == pytest.approx(1)

    sliver = [(0.0, 0.0), (1.0, 0.0), (1.0, 0.01)]
    poor = mesh(mesh_file(tmp_path / "b.msh", sliver, [(1, 2, 3)]), tmp_path / "b")
    assert poor.mesh is not None
    assert [(i.code, i.severity) for i in poor.issues] == [("mesh.poor_elements", "warning")]
    quality = poor.mesh.regions["all"].quality
    assert quality is not None and quality.poor == 1
    sides = 1 + 0.01**2 + (1 + 0.01**2)
    assert quality.minimum == pytest.approx(4 * math.sqrt(3) * 0.005 / sides, rel=1e-6)

    folded = [(0.0, 0.0), (1.0, 0.0), (0.2, 0.2), (0.0, 1.0)]
    for name, points, cell in (
        ("folded", folded, (1, 2, 3, 4)),
        ("flat", [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0)], (1, 2, 3)),
    ):
        bad = mesh(mesh_file(tmp_path / f"{name}.msh", points, [cell]), tmp_path / name)
        assert bad.mesh is None
        assert [i.code for i in bad.issues] == ["mesh.inverted_elements"], name


# --- what a geometry holds (ADR 0103) ----------------------------------------------------


def look(file: Path) -> tuple[dict[int, Any], dict[int, Any], list[str]]:
    """Inspect a file: the domains and the boundaries by tag, and the codes of the issues."""
    outcome = commands.inspect(file)
    entities = [] if outcome.result is None else outcome.result["entities"]
    domains, boundaries = (
        {e["tag"]: e for e in entities if e["kind"] == kind} for kind in ("domain", "boundary")
    )
    return domains, boundaries, [i.code for i in outcome.issues]


def test_inspect_a_step_file() -> None:
    domains, boundaries, codes = look(HERE / "cylinder.step")
    assert codes == []
    (solid,) = domains.values()
    assert solid["measure"] == pytest.approx(math.pi * 0.3e-3**2 * 1e-3)  # it is in millimetres
    assert solid["centre"] == pytest.approx([0, 0, 0.5e-3], abs=1e-9)
    assert sorted(b["flat"] for b in boundaries.values()) == [False, True, True]
    for b in boundaries.values():
        assert b["beside"] == [solid["tag"]] and b["regions"] == []
        assert b["normal"] == (pytest.approx([0, 0, 1]) if b["flat"] else None)


def test_inspect_a_geo_file_and_a_shape(tmp_path: Path) -> None:
    domains, boundaries, codes = look(HERE / "plate_with_hole.geo")
    assert codes == []
    assert domains[3]["regions"] == ["plate"]
    assert boundaries[5]["regions"] == ["hole"] and boundaries[5]["flat"] is False
    assert boundaries[2]["normal"] == pytest.approx([1, 0])

    case = tmp_path / "case.yaml"  # no mesh, materials or physics yet
    case.write_text(
        "schema: omsys/v0.1\ngeometry: {shape: box, min: [0, 0, 0], max: [1, 2, 3 m]}\n"
        "regions: {lid: {dim: boundary, select: {plane: {point: [0, 0, 3], normal: [0, 0, 1]}}}}\n"
    )
    domains, boundaries, codes = look(case)
    assert codes == []
    assert domains[1]["measure"] == pytest.approx(6)
    (lid,) = (b for b in boundaries.values() if "lid" in b["regions"])
    assert lid["regions"] == ["lid", "zmax"] and lid["measure"] == pytest.approx(2)


def test_inspect_says_what_is_there_when_a_selector_picks_nothing(tmp_path: Path) -> None:
    case = tmp_path / "case.yaml"
    case.write_text(
        "geometry: {shape: rectangle, min: [0, 0], max: [1, 1]}\n"
        "regions: {top: {dim: boundary, select: {tags: [9]}}}\n"
    )
    _, boundaries, codes = look(case)
    assert codes == ["mesh.unknown_tag"]
    assert len(boundaries) == 4


def test_inspect_the_built_in_kernel_and_a_mesh(tmp_path: Path) -> None:
    (tmp_path / "plain.geo").write_text(
        "Point(1) = {0, 0, 0}; Point(2) = {3, 0, 0}; Point(3) = {0, 4, 0};\n"
        "Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 1};\n"
        "Curve Loop(1) = {1, 2, 3}; Plane Surface(1) = {1};\n"
    )
    domains, boundaries, codes = look(tmp_path / "plain.geo")
    assert codes == []
    assert domains[1]["measure"] is None  # the kernel does not tell it
    assert [boundaries[t]["measure"] for t in (1, 2, 3)] == pytest.approx([3, 5, 4])
    assert boundaries[2]["normal"] == pytest.approx([0.8, 0.6])

    mesh_file(tmp_path / "m.msh", [(0, 0), (1, 0), (0, 1)], [(1, 2, 3)])
    domains, _, codes = look(tmp_path / "m.msh")
    assert codes == [] and domains[1]["measure"] == pytest.approx(0.5)


def test_inspect_what_cannot_be_read(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text("geometry: [")
    (tmp_path / "empty.yaml").write_text("problem: {kind: field}\n")
    (tmp_path / "lost.yaml").write_text("geometry: {file: lost.step}\n")
    found = {
        n: look(tmp_path / n)[2] for n in ("none.step", "broken.yaml", "empty.yaml", "lost.yaml")
    }
    assert found == {
        "none.step": ["cli.file_not_found"],
        "broken.yaml": ["file.invalid_yaml"],
        "empty.yaml": ["model.geometry_required"],
        "lost.yaml": ["mesh.file_not_found"],
    }
