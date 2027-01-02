"""Reading a field of another physics block at the nodes of the same mesh (ADR 0109)."""

import sys
from pathlib import Path

import numpy as np
import pytest

from omsys.adapters.native.nodal import read_nodal
from omsys.adapters.native.outputs import CaseIssue
from omsys.pipeline.internal.fields import UnsupportedResult, at_nodes

sys.path.insert(0, str(Path(__file__).parent / "pipeline"))
from fake_backend import write_square

CORNERS = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]])
POINTER = "/physics/body/temperature"


def test_nodes_are_found_in_any_order(tmp_path: Path) -> None:
    write_square(tmp_path / "t.vtkhdf", {"temperature": np.array([[1.0], [2], [3], [4]])})
    stored = np.array([1.0, 2, 3, 4])
    order = [2, 0, 3, 1, 0]
    points = CORNERS[order] + 1e-12  # the round-off of another engine
    for read in (
        read_nodal(tmp_path / "t.vtkhdf", "temperature", points, POINTER),
        at_nodes(tmp_path / "t.vtkhdf", "temperature", points),
    ):
        assert read.tolist() == stored[order].tolist()


def test_a_node_without_a_value_is_an_error_and_not_interpolated(tmp_path: Path) -> None:
    write_square(tmp_path / "t.vtkhdf", {"temperature": np.ones((4, 1))})
    points = np.array([[0.0, 0, 0], [0.5, 0.5, 0]])
    with pytest.raises(CaseIssue) as error:
        read_nodal(tmp_path / "t.vtkhdf", "temperature", points, POINTER)
    assert error.value.issue.code == "backend.field_not_on_mesh"
    assert error.value.issue.pointer == POINTER
    with pytest.raises(UnsupportedResult):
        at_nodes(tmp_path / "t.vtkhdf", "temperature", points)
