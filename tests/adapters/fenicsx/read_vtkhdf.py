"""Print one field of a VTKHDF file as JSON; run in the fenicsx environment (it has h5py).

Usage: ``read_vtkhdf.py FILE [FIELD]``; FIELD defaults to ``temperature``. Each step
holds one value per node for a scalar, and a list of components for any other field.
"""

import json
import sys

import h5py

field = sys.argv[2] if len(sys.argv) > 2 else "temperature"
with h5py.File(sys.argv[1]) as file:
    root = file["VTKHDF"]
    points = root["Points"][:]
    times = root["Steps"]["Values"][:]
    offsets = root["Steps"]["PointDataOffsets"][field][:]
    data = root["PointData"][field][:]
    if data.shape[1] == 1:
        data = data[:, 0]
    count = points.shape[0]
    steps = [data[int(o) : int(o) + count].tolist() for o in offsets]
    json.dump(
        {
            "points": points.tolist(),
            "times": times.tolist(),
            "fields": list(root["PointData"].keys()),
            "steps": steps,
        },
        sys.stdout,
    )
