"""Reading a field that another physics block computed, at the nodes of the same mesh.

Run in the backend's environment, by its solver: it needs numpy and h5py (ADR 0109).
"""

from __future__ import annotations

from pathlib import Path

import h5py
import numpy as np

from omsys.adapters.native.outputs import CaseIssue
from omsys.model.errors import Issue

SAME_POINT = 1e-9
"""Nodes this close, as a share of the mesh's extent, are the same one."""


def read_nodal(path: Path, field: str, points: np.ndarray, pointer: str) -> np.ndarray:
    """Return the scalar ``field`` of a steady result file at ``points``, nodes of its mesh."""
    with h5py.File(path, "r") as file:
        root = file["VTKHDF"]
        nodes, values = root["Points"][:], root["PointData"][field][:]
    found = match(nodes, points)
    if np.any(found < 0):
        x = ", ".join(f"{c:g}" for c in points[int(np.flatnonzero(found < 0)[0])])
        raise CaseIssue(
            Issue(
                "backend.field_not_on_mesh",
                pointer,
                f"the {field} of the other physics block has no value at the mesh node ({x}) m",
            )
        )
    return np.asarray(values.reshape(len(nodes), -1)[found, 0], dtype=float)


def match(nodes: np.ndarray, points: np.ndarray) -> np.ndarray:
    """Return the index of the node at each of ``points``; -1 where there is none.

    Both are sorted along one direction that no mesh is aligned with, so only a few
    nodes have to be compared with each point.
    """
    extent = float(np.ptp(nodes, axis=0).max()) if len(nodes) else 0.0
    near = SAME_POINT * extent
    along = np.array([0.5773, 0.6411, 0.5057])
    order = np.argsort(nodes @ along)
    places = (nodes @ along)[order]
    first = np.searchsorted(places, points @ along - 2 * near)
    last = np.searchsorted(places, points @ along + 2 * near, side="right")
    found = np.full(len(points), -1)
    for step in range(int((last - first).max(initial=0))):
        open_ = np.flatnonzero((found < 0) & (first + step < last))
        candidate = order[first[open_] + step]
        same = np.linalg.norm(nodes[candidate] - points[open_], axis=1) <= near
        found[open_[same]] = candidate[same]
    return found
