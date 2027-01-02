"""Tests for finding the rigid motions an elastic body's supports leave free (ADR 0082).

The equations are checked on points chosen here; whole cases, meshed by Gmsh, are in
``tests/adapters/test_engines.py`` and ``tests/acceptance/test_free_to_rotate.py``.
"""

from pathlib import Path

import pytest
from fake_backend import SQUARE_MSH
from test_interfaces import si_case

from omsys.pipeline.interfaces import Mesh, MeshRegion
from omsys.pipeline.internal.msh import MeshUnreadable, read_boundaries
from omsys.pipeline.internal.supports import free_motions, support_issues

LEFT = [(-0.5, -0.5), (-0.5, 0.5)]
BOTTOM = [(-0.5, -0.5), (0.5, -0.5)]
CORNER, OPPOSITE = (-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)


@pytest.mark.parametrize(
    ("held", "dimension", "count"),
    [
        ({}, 2, 3),
        ({}, 3, 6),
        ({"x": LEFT, "y": BOTTOM}, 2, 0),  # symmetry planes
        ({"x": BOTTOM, "y": LEFT}, 2, 1),  # turns about the corner they share
        ({"x": LEFT, "y": LEFT[:1]}, 2, 0),
        ({"x": LEFT[:1], "y": LEFT[:1]}, 2, 1),  # a pin
        ({"x": LEFT}, 2, 1),  # slides along y
        ({"x": LEFT, "y": [(0.0, 0.0), (1e-9, 0.0)]}, 2, 0),
        ({"x": [(0.0, 0.0), (0.0, 1e-9)], "y": [(0.0, 0.0)]}, 2, 1),  # as good as a pin
        ({"x": [CORNER], "y": [CORNER], "z": [CORNER]}, 3, 3),  # a ball joint
        ({a: [CORNER, OPPOSITE] for a in "xyz"}, 3, 1),  # a hinge along the diagonal
    ],
)
def test_free_motions_are_counted(
    held: dict[str, list[tuple[float, ...]]], dimension: int, count: int
) -> None:
    assert len(free_motions(held, dimension)) == count


INCLINED = ([0.6, 0.8], [(-0.4, 0.3), (0.4, -0.3)])


@pytest.mark.parametrize(
    ("held", "planes", "dimension", "count"),
    [
        ({}, [INCLINED], 2, 1),  # slides along the plane
        ({"x": LEFT}, [INCLINED], 2, 0),
        ({}, [INCLINED, ([0.8, -0.6], [(0.3, 0.4), (-0.3, -0.4)])], 2, 0),
        ({}, [([0.6, 0.8, 0.0], [(0.0, 0.0, 0.0), (-0.4, 0.3, 0.0), (0.0, 0.0, 0.5)])], 3, 3),
    ],
)
def test_planes_of_symmetry_hold_what_moves_through_them(
    held: dict[str, list[tuple[float, ...]]],
    planes: list[tuple[list[float], list[tuple[float, ...]]]],
    dimension: int,
    count: int,
) -> None:
    assert len(free_motions(held, dimension, planes)) == count


def test_a_hinge_leaves_the_rotation_about_its_line() -> None:
    (motion,) = free_motions({a: [CORNER, OPPOSITE] for a in "xyz"}, 3)
    rotation = [v / motion[3] for v in motion[3:]]
    assert rotation == pytest.approx([1, 1, 1])
    assert motion[:3] == pytest.approx([0, 0, 0])


def square(directory: Path, text: str = SQUARE_MSH) -> Mesh:
    path = directory / "mesh.msh"
    path.write_text(text, encoding="utf-8")
    tags = {"xmin": 2, "xmax": 3, "ymin": 4, "ymax": 5}
    regions = {"domain": MeshRegion(kind="domain", tag=1)} | {
        name: MeshRegion(kind="boundary", tag=tag) for name, tag in tags.items()
    }
    return Mesh(path=path, format="msh4", dimension=2, regions=regions, nodes=4, cells=2)


def physics(*conditions: dict[str, object]) -> dict[str, object]:
    block = {"type": "linear_elasticity", "boundary_conditions": list(conditions)}
    return {"physics": {"plate": block}}


def test_the_issue_names_the_motion_and_where_it_turns(tmp_path: Path) -> None:
    data = physics(
        {"type": "displacement", "boundary": "ymin", "x": 0},
        {"type": "displacement", "boundary": "xmax", "y": 0},
    )
    (issue,) = support_issues(data, square(tmp_path))
    assert (issue.code, issue.pointer, issue.found) == (
        "backend.not_well_posed",
        "/physics/plate/boundary_conditions",
        "rotation about z",
    )
    assert "rotation about z through (1, 0) m" in issue.message


def test_a_plane_of_symmetry_leaves_a_slide_along_it(tmp_path: Path) -> None:
    (issue,) = support_issues(physics({"type": "symmetry", "boundary": "xmin"}), square(tmp_path))
    assert (issue.code, issue.found) == ("backend.not_well_posed", "y")


def test_slides_and_rotations_are_named_together(tmp_path: Path) -> None:
    data = physics({"type": "displacement", "boundary": "ymin", "x": 0})
    (issue,) = support_issues(data, square(tmp_path))
    assert issue.found == "y, rotation about z"


def test_the_shipped_plate_is_held(tmp_path: Path) -> None:
    case = si_case("elastic_plate.yaml").case.model_dump(
        mode="json", by_alias=True, exclude_unset=True
    )
    assert support_issues(case, square(tmp_path)) == []


def test_a_mesh_that_cannot_be_read_is_left_to_the_backend(tmp_path: Path) -> None:
    assert support_issues(physics(), square(tmp_path, "not a mesh\n")) == []
    malformed = SQUARE_MSH.replace("$Elements\n", "$Elements\nx ", 1)
    with pytest.raises(MeshUnreadable, match="malformed"):
        read_boundaries(square(tmp_path, malformed).path, 1)
