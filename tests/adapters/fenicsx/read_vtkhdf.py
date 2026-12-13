"""Print a VTKHDF temperature file as JSON; run in the fenicsx environment (it has h5py)."""

import json
import sys

import h5py

with h5py.File(sys.argv[1]) as file:
    root = file["VTKHDF"]
    points = root["Points"][:]
    times = root["Steps"]["Values"][:]
    offsets = root["Steps"]["PointDataOffsets"]["temperature"][:]
    data = root["PointData"]["temperature"][:, 0]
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
