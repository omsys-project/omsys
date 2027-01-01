"""Writing a result field as a VTKHDF file (ADR 0058).

Run in the backend's environment, by its solver: it needs numpy and h5py.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import h5py
import numpy as np

KINDS = {1: "Scalars", 3: "Vectors", 9: "Tensors"}
"""How VTK marks a point array by its number of components."""


def write_field(
    directory: Path,
    field: str,
    points: np.ndarray,
    cells: list[list[int]],
    types: list[int],
    values: np.ndarray | Sequence[np.ndarray],
    times: Sequence[float] = (0.0,),
) -> None:
    """Write ``field`` to ``<field>.vtkhdf``: ``values`` holds a row for each of ``points``.

    With several ``times`` it holds one such array for each.

    ``cells`` lists the points of each cell in VTK's order, and ``types`` its VTK type.
    """
    listed = [values] if isinstance(values, np.ndarray) else list(values)
    if len(listed) != len(times):
        raise ValueError(f"{len(listed)} steps of {field} for {len(times)} times")
    per_cell = np.array([len(c) for c in cells], dtype=np.int64)
    offsets = np.concatenate([[0], np.cumsum(per_cell)])
    with h5py.File(directory / f"{field}.vtkhdf", "w") as file:
        root = file.create_group("VTKHDF")
        root.attrs["Version"] = np.array([2, 2], dtype=np.int32)
        root.attrs.create("Type", np.bytes_("UnstructuredGrid"))
        root["NumberOfPoints"] = np.array([len(points)], dtype=np.int64)
        root["NumberOfCells"] = np.array([len(cells)], dtype=np.int64)
        root["NumberOfConnectivityIds"] = np.array([offsets[-1]], dtype=np.int64)
        root["Points"] = points
        root["Offsets"] = offsets.astype(np.int64)
        root["Connectivity"] = np.concatenate(cells).astype(np.int64)
        root["Types"] = np.array(types, dtype=np.uint8)
        data = root.create_group("PointData")
        rows = np.concatenate(listed)
        data.attrs.create(KINDS[rows.shape[1]], np.bytes_(field))
        data[field] = rows
        data[field].attrs["NumberOfComponents"] = np.int64(rows.shape[1])
        steps = root.create_group("Steps")
        n = len(times)
        steps.attrs["NSteps"] = np.array([n], dtype=np.int32)
        steps["Values"] = np.array(times, dtype=float)
        for name in ("PartOffsets", "PointOffsets", "CellOffsets", "ConnectivityIdOffsets"):
            steps[name] = np.zeros(n, dtype=np.int32)  # every step is on the one mesh
        steps["NumberOfParts"] = np.ones(n, dtype=np.int32)
        starts = np.arange(n, dtype=np.int64) * len(points)
        steps.create_group("PointDataOffsets")[field] = starts
