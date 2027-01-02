"""The settings and the preCICE configuration of a coupled case (ADR 0090).

That preCICE accepts the configuration is checked in ``tests/adapters``.
"""

from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from test_interfaces import si_case

from omsys.pipeline.internal.coupling import DEFAULTS, configuration, exchanges, parts, settings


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
    assert asdict(once) == {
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
    assert '<participants first="block" second="plate" />' in configuration(
        case, 2, Path("/run/coupling")
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_a_force_is_summed_and_a_displacement_has_points_of_its_own(reverse: bool) -> None:
    def change(data: Any) -> None:
        if reverse:
            data["coupling"]["contact"]["exchange"].reverse()

    case = si_case("coupled_flow_and_solid.yaml", change)
    text = configuration(case, 2, Path("/run/coupling"))
    assert '<participants first="flow" second="layer" />' in text
    assert text.count('constraint="conservative"') == 1
    assert text.count('constraint="consistent"') == 1
    assert "<data:vector" in text and "<data:scalar" not in text
    flow, layer = (part.coupling for part in parts(case).values())
    assert flow is not None and layer is not None
    assert flow.meshes == {"displacement": "flow-displacement-mesh"}
    assert layer.meshes == {"displacement": "layer-displacement-mesh"}


def test_the_time_is_the_cases_and_one_block_listens_where_told() -> None:
    text = configuration(coupled(), 3, Path("/run/coupling"), listener="plate", port=45001)
    assert '<time-window-size value="10.0" />' in text
    assert '<max-time-windows value="60" />' in text
    assert 'exchange-directory="/run/coupling"' in text
    assert 'acceptor="block" connector="plate" port="45001"' in text
    assert text.count('dimensions="3"') == 2


def test_a_run_that_starts_later_takes_the_steps_that_are_left() -> None:
    def change(data: Any) -> None:
        data["solver"]["time"] = {"start": "5 s", "end": "15 s", "step": "2.5 s"}

    case = si_case("coupled_plates.yaml", change)
    text = configuration(case, 2, Path("/run/coupling"))
    assert '<max-time-windows value="4" />' in text
    assert '<time-window-size value="2.5" />' in text
    assert {part.coupling.steps for part in parts(case).values() if part.coupling} == {4}


def test_each_block_gets_a_case_of_its_own() -> None:
    case = coupled()
    plate, block = parts(case).values()
    for part, name in ((plate, "plate"), (block, "block")):
        assert list(part.case.physics) == [name]
        assert part.case.coupling is None
        assert part.case_hash == case.case_hash
        assert type(part).from_json(part.to_json()) == part
    assert plate.coupling is not None and block.coupling is not None
    assert plate.coupling.model_dump() == {
        "pointer": "/coupling/contact",
        "participant": "plate",
        "interface": "middle",
        "mesh": "plate-mesh",
        "meshes": {},
        "takes": {"temperature": "Temperature"},
        "gives": {"heat_flux": "Heat-Flux"},
        "steps": 60,
        "configuration": None,
        "port": None,
    }
    assert (block.coupling.takes, block.coupling.gives) == (
        plate.coupling.gives,
        plate.coupling.takes,
    )
