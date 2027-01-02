"""The cells OpenFOAM solves on around the nodes of a mesh of tetrahedra (ADR 0116)."""

import itertools

import numpy as np
import pytest

from omsys.adapters.openfoam.space import SpaceMesh, around_nodes, facets, orient


def cubes(n: int, moved: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """Return a unit cube as n^3 cubes cut into six tetrahedra each, its inner nodes moved."""
    steps = np.arange(n + 1) / n
    points = np.array([(x, y, z) for z in steps for y in steps for x in steps])
    inside = np.all((points > 1e-9) & (points < 1 - 1e-9), axis=1)
    points[inside] += moved / n * np.random.default_rng(0).uniform(-1, 1, (inside.sum(), 3))
    strides = (1, n + 1, (n + 1) ** 2)
    found = []
    for k, j, i in itertools.product(range(n), repeat=3):
        start = i + strides[1] * j + strides[2] * k
        for way in itertools.permutations(strides):
            found.append([start, start + way[0], start + way[0] + way[1], start + sum(strides)])
    return points, orient(points, np.array(found))


def built(points: np.ndarray, tetrahedra: np.ndarray) -> SpaceMesh:
    """Return the cells, with the boundary at the top under a tag of its own."""
    rows, other = facets(tetrahedra)
    outer = np.flatnonzero(other < 0)
    top = np.all(points[rows[outer], 2] > 1 - 1e-9, axis=1)
    return around_nodes(points, tetrahedra, {1: outer[~top], 2: outer[top]})


@pytest.mark.parametrize(("n", "moved"), [(1, 0.0), (3, 0.0), (4, 0.25)])
def test_the_cells_fill_the_domain_once_and_are_closed(n: int, moved: float) -> None:
    points, tetrahedra = cubes(n, moved)
    mesh = built(points, tetrahedra)
    assert sorted(mesh.nodes.tolist()) == list(range(len(points)))
    assert mesh.areas.min() > 0
    assert mesh.areas.sum() == pytest.approx(1)
    assert mesh.areas @ mesh.centres == pytest.approx([0.5] * 3)
    vectors = mesh.face_vectors(mesh.faces)
    total = np.zeros((mesh.count, 3))
    np.add.at(total, np.concatenate([mesh.internal[:, 0], *mesh.owners.values()]), vectors)
    np.add.at(total, mesh.internal[:, 1], -vectors[: len(mesh.internal)])
    assert np.abs(total).max() < 1e-12
    across = mesh.centres[mesh.internal[:, 1]] - mesh.centres[mesh.internal[:, 0]]
    assert np.all(np.einsum("ij,ij->i", vectors[: len(mesh.internal)], across) > 0)


def test_a_boundary_is_integrated_over_once_and_points_out() -> None:
    mesh = built(*cubes(3, 0.2))
    places, on, shares, vectors = mesh.rule(2)
    assert vectors.sum(axis=0) == pytest.approx([0, 0, 1])
    sizes = np.linalg.norm(vectors, axis=1)
    assert np.sum(shares * sizes[on] * places[:, 0] ** 4) == pytest.approx(1 / 5)
    assert len(mesh.owners[2]) == 16  # one face for each node on it


def test_a_node_two_parts_touch_in_has_a_cell_in_each() -> None:
    points, tetrahedra = cubes(1)
    other = points + 1  # a second cube, at the corner (1, 1, 1) of the first
    place = np.arange(8) + 8
    place[0] = 7
    both = np.concatenate([tetrahedra, place[tetrahedra]])
    mesh = built(np.concatenate([points, other]), both)
    assert mesh.nodes.tolist().count(7) == 2
    assert mesh.areas.sum() == pytest.approx(2)
