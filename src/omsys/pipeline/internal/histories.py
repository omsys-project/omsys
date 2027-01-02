"""Reading the result of a dynamic system: its states over the time (ADR 0130)."""

from __future__ import annotations

import csv
import math
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path

PHYSICS = "dynamic_system"
"""What a run record writes where a field problem has the name of its physics."""
FORMAT = "csv"
"""The format of its result file, as a run record names it."""


@dataclass
class History:
    """The states of a system at the written times, in SI."""

    times: list[float]
    values: dict[str, list[float]]

    def at(self, name: str, time: float) -> float | None:
        """Return a state at a written time; None when nothing was written then."""
        tolerance = 1e-9 * max(abs(self.times[0]), abs(self.times[-1]))
        k = bisect_left(self.times, time - tolerance)
        if k < len(self.times) and abs(self.times[k] - time) <= tolerance:
            return self.values[name][k]
        return None

    def mean(self, name: str) -> float:
        """Return the mean over the time, by the trapezoidal rule on the written values."""
        t, v = self.times, self.values[name]
        total = sum((t[k + 1] - t[k]) * (v[k] + v[k + 1]) / 2 for k in range(len(t) - 1))
        return total / (t[-1] - t[0])


def read_history(path: Path) -> History:
    """Read a result file; :class:`ValueError` or ``OSError`` when it is not one."""
    with path.open(newline="", encoding="utf-8") as file:
        rows = csv.reader(file)
        names = next(rows, [])
        if names[:1] != ["t"] or len(names) < 2:
            raise ValueError(f"{path.name} is not a table of states")
        columns = list(zip(*([float(c) for c in row] for row in rows), strict=True))
    if len(columns) != len(names) or len(columns[0]) < 2:
        raise ValueError(f"{path.name} has no states at two times")
    if not all(math.isfinite(v) for column in columns for v in column):
        raise ValueError(f"{path.name} holds values that are not finite")
    times = list(columns[0])
    return History(times, {n: list(c) for n, c in zip(names[1:], columns[1:], strict=True)})
