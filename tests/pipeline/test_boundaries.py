"""Tests for finding the boundary facets of a flow that no condition covers (ADR 0084)."""

from pathlib import Path

from fake_backend import SQUARE_MSH
from test_supports import square

from omsys.pipeline.internal.boundaries import uncovered_boundary_issues

SIDES = ("xmin", "xmax", "ymin", "ymax")


def flow(*boundaries: str, type: str = "incompressible_flow") -> dict[str, object]:
    conditions = [{"type": "velocity", "boundary": b, "value": {"x": 0}} for b in boundaries]
    block = {"type": type, "region": "domain", "boundary_conditions": conditions}
    return {"physics": {"cavity": block}}


def test_a_flow_closed_all_round_has_no_issue(tmp_path: Path) -> None:
    assert uncovered_boundary_issues(flow(*SIDES), square(tmp_path)) == []


def test_a_side_without_a_condition_is_found_from_the_cells(tmp_path: Path) -> None:
    (issue,) = uncovered_boundary_issues(flow(*SIDES[:3]), square(tmp_path))
    assert (issue.code, issue.pointer, issue.found) == (
        "model.boundary_without_condition",
        "/physics/cavity/boundary_conditions",
        "1 facets",
    )
    assert "at (0.5, 1) m" in issue.message


def test_the_side_a_solid_moves_needs_no_condition(tmp_path: Path) -> None:
    data, mesh = flow(*SIDES[:3]), square(tmp_path)
    assert uncovered_boundary_issues(data, mesh, SIDES[3]) == []
    assert len(uncovered_boundary_issues(data, mesh, SIDES[0])) == 1


def test_other_physics_and_unreadable_meshes_are_left_alone(tmp_path: Path) -> None:
    solid = flow("xmin", type="heat_transfer")
    assert uncovered_boundary_issues(solid, square(tmp_path)) == []
    unreadable = square(tmp_path, SQUARE_MSH[:20])
    assert uncovered_boundary_issues(flow("xmin"), unreadable) == []
