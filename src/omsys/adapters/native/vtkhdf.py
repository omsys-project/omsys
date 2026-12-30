"""Writing a result field as a VTKHDF file with one step (ADR 0058).

Run in the backend's environment, by its solver: it needs numpy and h5py.
"""

from __future__ import annotations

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
    values: np.ndarray,
) -> None:
    """Write ``field`` to ``<field>.vtkhdf``: ``values`` holds a row for each of ``points``.

    ``cells`` lists the points of each cell in VTK's order, and ``types`` its VTK type.
    """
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
        data.attrs.create(KINDS[values.shape[1]], np.bytes_(field))
        data[field] = values
        data[field].attrs["NumberOfComponents"] = np.int64(values.shape[1])
        steps = root.create_group("Steps")
        steps.attrs["NSteps"] = np.array([1], dtype=np.int32)
        steps["Values"] = np.array([0.0])
        for name in ("PartOffsets", "PointOffsets", "CellOffsets", "ConnectivityIdOffsets"):
            steps[name] = np.array([0], dtype=np.int32)
        steps["NumberOfParts"] = np.array([1], dtype=np.int32)
        steps.create_group("PointDataOffsets")[field] = np.array([0], dtype=np.int64)
