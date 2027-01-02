"""A search for the smallest value of a function that is slow to compute (ADR 0133).

It works on the unit cube, knows nothing of cases, and uses no derivatives. Around the best
point so far it fits a quadratic to the nearest points solved and tries the smallest value of
that; when that is no better, it tries points at one step along directions at right angles to
each other, both ways. The step doubles after an improvement and halves without one, and the
search ends when it is below the tolerance.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

FIRST_STEP = 0.25
MARGIN = 1e-6
"""How far inside a constraint the model aims, so that its error does not miss by a hair."""

Place = tuple[float, ...]


@dataclass(frozen=True)
class Trial:
    """The function at a place, and how far each constraint is passed: at most 0 when met."""

    value: float
    constraints: tuple[float, ...] = ()

    @property
    def violation(self) -> float:
        """Return how far the constraints that are not met are passed together."""
        return sum(max(0.0, c) for c in self.constraints)

    def better_than(self, other: Trial) -> bool:
        """Tell which is better: the lower violation, then the lower value."""
        return (self.violation, self.value) < (other.violation, other.value)


@dataclass
class Search:
    """What a search found: its best place, and every place tried with its trial."""

    best: Place | None = None
    converged: bool = False
    trials: dict[Place, Trial | None] = field(default_factory=dict)


class _Spent(Exception):
    """The search made the most calls it may."""


def find_lowest(
    function: Callable[[Place], Trial | None],
    dimensions: int,
    *,
    tolerance: float,
    most: int,
    np: Any,
) -> Search:
    """Search the unit cube from its middle, with at most ``most`` calls of ``function``.

    ``function`` returns None where it has no value; the search goes around such a place, but
    ends at once when it is the first. ``np`` is numpy.
    """
    found = Search()
    source = random.Random(1)  # the same function gives the same search

    def attempt(place: Sequence[float]) -> bool:
        """Try ``place``; return whether it is the best so far."""
        at = tuple(min(1.0, max(0.0, round(float(x), 9))) for x in place)
        if at not in found.trials:
            if len(found.trials) >= most:
                raise _Spent
            found.trials[at] = function(at)
        trial = found.trials[at]
        if trial is None:
            return False
        if found.best is not None:
            best = found.trials[found.best]
            assert best is not None
            if not trial.better_than(best):
                return False
        found.best = at
        return True

    try:
        if not attempt([0.5] * dimensions):
            return found
        step = FIRST_STEP
        while step >= tolerance:
            assert found.best is not None
            guess = _lowest_of_model(found, step, source, np)
            if (guess is not None and attempt(guess)) or any(
                attempt([x + step * d for x, d in zip(center, direction, strict=True)])
                for center in [found.best]
                for direction in _directions(dimensions, source)
            ):
                step = min(FIRST_STEP, 2 * step)
            else:
                step /= 2
        found.converged = True
    except _Spent:
        pass
    return found


def _directions(dimensions: int, source: random.Random) -> list[list[float]]:
    """Return directions at right angles to each other, turned at random, and their opposites."""
    while True:
        v = [source.gauss(0, 1) for _ in range(dimensions)]
        size = math.sqrt(sum(x * x for x in v))
        if size > 1e-6:
            break
    v = [x / size for x in v]
    made = []
    for i in range(dimensions):  # the columns of Householder's reflection
        column = [(i == j) - 2 * v[i] * v[j] for j in range(dimensions)]
        longest = max(map(abs, column))
        made.append([x / longest for x in column])
    return made + [[-x for x in d] for d in made]


def _lowest_of_model(found: Search, step: float, source: random.Random, np: Any) -> Any:
    """Return the best place of quadratics through the nearest trials, or None without one.

    The function and each constraint have a quadratic. The place is at most four steps of the
    nearest trials' box away.
    """
    assert found.best is not None
    best = np.array(found.best)
    n = len(found.best)
    terms = (n + 1) * (n + 2) // 2
    solved = {place: t for place, t in found.trials.items() if t is not None}
    near = sorted(solved, key=lambda p: float(np.abs(np.array(p) - best).max()))[: terms + n]
    if len(near) < terms:
        return None
    offsets = np.array(near) - best
    size = float(np.abs(offsets).max())

    def powers(z: Any) -> Any:
        products = [z[:, i] * z[:, j] for i in range(n) for j in range(i, n)]
        return np.column_stack([np.ones(len(z)), z, *products])

    matrix = powers(offsets / size)
    if np.linalg.cond(matrix) > 1e8:
        return None
    values = np.array([[solved[p].value, *solved[p].constraints] for p in near])
    coefficients = np.linalg.lstsq(matrix, values, rcond=None)[0]
    reach = min(1.0, 4 * step / size)
    low = np.maximum(-reach, -best / size)
    high = np.minimum(reach, (1 - best) / size)
    center, width = np.zeros(n), high - low
    for _ in range(12):  # random places, ever closer to the best of them
        drawn = np.array([[source.random() - 0.5 for _ in range(n)] for _ in range(300)])
        places = np.vstack([center, np.clip(center + drawn * width, low, high)])
        modelled = powers(places) @ coefficients
        passed = np.maximum(modelled[:, 1:] + MARGIN, 0).sum(axis=1)
        passed = np.where(passed < 1e-9, 0, passed)
        center = places[np.lexsort((modelled[:, 0], passed))[0]]
        width = width * 0.45
    if float(np.abs(center * size).max()) < 1e-4 * step:
        return None  # the best place itself
    return best + center * size
