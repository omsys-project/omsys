"""Tests for the search (ADR 0133) on functions whose smallest value is known.

They compute nothing physical. What the search finds with a solver behind it is checked by the
benchmarks heat_transfer/critical_radius and heat_transfer/insulation_thickness.
"""

import math
from collections.abc import Callable

import pytest

from omsys.pipeline.internal.search import Place, Search, Trial, find_lowest

np = pytest.importorskip("numpy")


def search(
    function: Callable[[Place], Trial | None], n: int, tolerance: float = 1e-3, most: int = 300
) -> Search:
    return find_lowest(function, n, tolerance=tolerance, most=most, np=np)


def valley(x: Place) -> Trial:
    a, b = 4 * x[0] - 2, 4 * x[1] - 2
    return Trial((1 - a) ** 2 + 10 * (b - a * a) ** 2)


def rough(x: Place) -> Trial:
    small = 1e-5 * math.sin(3000 * x[0] + 1700 * x[1])
    return Trial((x[0] - 0.2) ** 2 + (x[1] - 0.6) ** 2 + small)


def beam(x: Place) -> Trial:
    width, height = x[0] + 0.1, x[1] + 0.1
    return Trial(width * height * (x[2] + 1), (0.05 - width * height**2,))


@pytest.mark.parametrize(
    ("function", "n", "best", "within"),
    [
        (lambda x: Trial((x[0] - 0.3) ** 2), 1, (0.3,), 1e-3),
        (lambda x: Trial(abs(x[0] - 0.7137)), 1, (0.7137,), 1e-3),
        (lambda x: Trial(x[0]), 1, (0.0,), 0),
        (lambda x: Trial(-x[0] - x[1]), 2, (1.0, 1.0), 0),
        (valley, 2, (0.75, 0.75), 2e-3),
        (rough, 2, (0.2, 0.6), 5e-3),
        (lambda x: Trial(x[0], (0.4 - x[0],)), 1, (0.4,), 1e-3),
        # the height at its limit 1.1, the smallest width that is still strong enough
        (lambda x: Trial(x[0] + x[1], (0.25 - x[0] * x[1],)), 2, (0.5, 0.5), 0.05),
        (beam, 3, (0.0, math.sqrt(0.5) - 0.1, 0.0), 1e-3),
    ],
)
def test_the_known_best_place_is_found(
    function: Callable[[Place], Trial], n: int, best: Place, within: float
) -> None:
    found = search(function, n)
    assert found.converged and found.best is not None
    assert found.best == pytest.approx(best, abs=within)
    trial = found.trials[found.best]
    assert trial is not None and trial.violation == 0


def test_the_same_function_gives_the_same_search() -> None:
    assert list(search(valley, 2).trials) == list(search(valley, 2).trials)


def test_it_never_asks_twice_for_a_place() -> None:
    asked = []

    def function(x: Place) -> Trial:
        asked.append(x)
        return valley(x)

    assert len(search(function, 2).trials) == len(asked) == len(set(asked))


def test_it_stops_at_the_most_calls() -> None:
    found = search(valley, 2, most=7)
    assert not found.converged and len(found.trials) == 7 and found.best is not None


def test_it_goes_around_places_without_a_value() -> None:
    found = search(lambda x: None if x[0] > 0.6 else Trial(abs(x[0] - 0.55)), 1)
    assert found.best == pytest.approx((0.55,), abs=1e-3)
    assert None in found.trials.values()


def test_it_ends_when_the_first_place_has_no_value() -> None:
    found = search(lambda x: None, 2)
    assert found.best is None and len(found.trials) == 1


def test_it_comes_nearest_when_no_place_meets_the_constraints() -> None:
    found = search(lambda x: Trial(x[0], (1.5 - x[0],)), 1)
    assert found.best == (1.0,)
