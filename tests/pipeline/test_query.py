"""Integration and interpolation of ``omsys query`` on cells with known integrals (ADR 0075).

These test the formulas on hand-made cells, not computed results; queries of real runs
are in the CLI, MCP and acceptance tests.
"""

import math
from pathlib import Path

import numpy as np
import pytest

from omsys.pipeline.internal.msh import MeshUnreadable, read_gmsh
from omsys.pipeline.internal.query import integrate, shape

# A quadratic triangle on the unit right triangle, in VTK's order: corners, then the
# middles of edges 0-1, 1-2 and 2-0.
P2_TRIANGLE = np.array(
    [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0.5, 0, 0], [0.5, 0.5, 0], [0, 0.5, 0]], dtype=float
)


def test_shape_functions_sum_to_one_and_interpolate_their_nodes() -> None:
    for dimension, nodes, corners in [(1, 3, 2), (2, 6, 3), (3, 10, 4), (2, 3, 3)]:
        rng = np.random.default_rng(0)
        bary = rng.dirichlet(np.ones(dimension + 1), size=5)
        n, dn = shape(dimension, nodes, bary)
        assert n.sum(axis=1) == pytest.approx(np.ones(5))
        assert dn.sum(axis=1) == pytest.approx(np.zeros((5, dimension)), abs=1e-12)
        at_corners = shape(dimension, nodes, np.eye(dimension + 1))[0]
        assert at_corners[:, :corners] == pytest.approx(np.eye(corners))


def test_a_quadratic_field_is_integrated_exactly() -> None:
    x = P2_TRIANGLE[:, 0:1]
    total = integrate(P2_TRIANGLE, x**2, 2, np.arange(6)[None, :])
    assert total.measure == pytest.approx(0.5)
    assert total.components == pytest.approx([1 / 12])  # ∫ x² over the triangle


def test_a_curved_edge_adds_its_parabolic_segment() -> None:
    delta = 0.1
    curved = P2_TRIANGLE.copy()
    curved[4, :2] += delta / math.sqrt(2)  # the middle of the hypotenuse, pushed outward
    total = integrate(curved, np.ones((6, 1)), 2, np.arange(6)[None, :])
    assert total.measure == pytest.approx(0.5 + 2 / 3 * math.sqrt(2) * delta)


def test_lines_in_space_and_vector_magnitudes() -> None:
    points = np.array([[0, 0, 0], [3, 4, 0], [1.5, 2, 0]], dtype=float)
    values = np.array([[3, 4, 0], [3, 4, 0], [3, 4, 0]], dtype=float)
    total = integrate(points, values, 1, np.array([[0, 1, 2]]))
    assert total.measure == pytest.approx(5)
    assert total.components == pytest.approx([15, 20, 0])
    assert total.magnitude == pytest.approx(25)


def test_only_ascii_meshes_of_format_4_1_are_read(tmp_path: Path) -> None:
    path = tmp_path / "old.msh"
    path.write_text("$MeshFormat\n2.2 0 8\n$EndMeshFormat\n", encoding="utf-8")
    with pytest.raises(MeshUnreadable, match=r"format 4\.1"):
        read_gmsh(path)
    path.write_bytes(b"$MeshFormat\n4.1 1 8\n\xff\xfe$EndMeshFormat\n")
    with pytest.raises(MeshUnreadable, match="ASCII"):
        read_gmsh(path)
