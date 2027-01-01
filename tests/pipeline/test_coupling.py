"""The settings and the preCICE configuration of a coupled case (ADR 0090).

That preCICE accepts the configuration is checked in ``tests/adapters``.
"""

from typing import Any

import pytest
from test_interfaces import si_case

from omsys.pipeline.internal.coupling import DEFAULTS, configuration, exchanges, settings


def coupled(**changes: Any) -> Any:
    def change(data: Any) -> None:
        data["coupling"]["contact"].update(changes)

    return si_case("coupled_plates.yaml", change)


def test_omsys_chooses_what_the_case_leaves_out() -> None:
    chosen = settings(coupled())
    assert {k: getattr(chosen, k) for k in DEFAULTS} == DEFAULTS
    assert set(chosen.chosen_by.values()) == {"omsys"}
    chosen = settings(coupled(advanced={"acceleration": "aitken", "max_iterations": 7}))
    assert (chosen.acceleration, chosen.max_iterations, chosen.mapping) == ("aitken", 7, "rbf")
    assert [k for k, by in chosen.chosen_by.items() if by == "case"] == [
        "max_iterations",
        "acceleration",
    ]


def test_settings_that_do_not_apply_are_none() -> None:
    once = settings(coupled(strength="two_way"))
    assert once.record() == {
        "scheme": "serial",
        "mapping": "rbf",
        "relative_tolerance": None,
        "max_iterations": None,
        "acceleration": None,
        "relaxation": None,
        "chosen_by": {"scheme": "omsys", "mapping": "omsys"},
    }
    assert settings(coupled(advanced={"acceleration": "none"})).relaxation is None


@pytest.mark.parametrize("reverse", [False, True])
def test_the_block_that_gives_the_temperature_goes_first(reverse: bool) -> None:
    fields = [{"field": "temperature", "from": "block"}, {"field": "heat_flux", "from": "plate"}]
    case = coupled(exchange=fields[::-1] if reverse else fields)
    assert [(e.field, e.sender, e.receiver) for e in exchanges(case)] == [
        ("temperature", "block", "plate"),
        ("heat_flux", "plate", "block"),
    ]
    assert '<participants first="block" second="plate" />' in configuration(case, 2)


def test_the_time_is_the_cases_and_one_block_listens_where_told() -> None:
    text = configuration(coupled(), 3, listener="plate", port=45001)
    assert '<time-window-size value="10.0" />' in text
    assert '<max-time value="600.0" />' in text
    assert 'acceptor="block" connector="plate" port="45001"' in text
    assert text.count('dimensions="3"') == 2
