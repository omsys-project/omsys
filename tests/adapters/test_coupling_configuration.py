"""preCICE accepts every configuration omsys can write (ADR 0090)."""

import itertools
import subprocess
from pathlib import Path
from typing import Any

from engines import PRECICE, case_from, require

from omsys.model.case_text import parse_case_text
from omsys.model.validation import validate_case
from omsys.pipeline.interfaces import SICase
from omsys.pipeline.internal.coupling import configuration

VALID = Path(__file__).parents[1] / "model" / "cases" / "valid"
CHOICES: dict[str, tuple[Any, ...]] = {
    "scheme": ("serial", "parallel"),
    "mapping": ("nearest_neighbor", "rbf"),
}
ACCELERATIONS = ("none", "constant", "aitken", "quasi_newton")


def every_case() -> dict[str, SICase]:
    """Return one case for each strength and each combination of closed settings."""
    found = {}
    for file, first in (
        ("coupled_plates.yaml", "temperature"),
        ("coupled_flow_and_solid.yaml", "force"),
    ):
        found |= {f"{first}-{name}": case for name, case in cases_of(file).items()}
    return found


def cases_of(file: str) -> dict[str, SICase]:
    """Return the cases made from one file."""
    found = {"defaults": case_from(file)}
    for strength in ("one_way", "two_way", "strong"):
        accelerations = ACCELERATIONS if strength == "strong" else (None,)
        for scheme, mapping, acceleration in itertools.product(*CHOICES.values(), accelerations):
            data = parse_case_text((VALID / file).read_text("utf-8"))
            coupling = data["coupling"]["contact"]
            coupling["strength"] = strength
            coupling["advanced"] = {"scheme": scheme, "mapping": mapping}
            if acceleration is not None:
                coupling["advanced"]["acceleration"] = acceleration
            if strength == "one_way":
                del coupling["exchange"][1]
            result = validate_case(data)
            assert result.ok, result.issues
            name = "-".join(filter(None, (strength, scheme, mapping, acceleration)))
            found[name] = SICase.from_validation(result)
    return found


def test_precice_accepts_every_configuration(tmp_path: Path) -> None:
    require("precice")
    check = Path(PRECICE.python[0]).parent / "precice-config-validate"
    refused = {}
    for (name, case), dimension in itertools.product(every_case().items(), (2, 3)):
        file = tmp_path / f"{name}-{dimension}.xml"
        file.write_text(configuration(case, dimension, tmp_path, port=45001), "utf-8")
        done = subprocess.run([str(check), str(file)], capture_output=True, check=False, text=True)
        if done.returncode != 0 or "No major issues detected" not in done.stdout:
            refused[file.name] = done.stdout + done.stderr
    assert refused == {}
    assert len(list(tmp_path.iterdir())) == 100


def test_the_check_refuses_a_wrong_configuration(tmp_path: Path) -> None:
    require("precice")
    check = Path(PRECICE.python[0]).parent / "precice-config-validate"
    file = tmp_path / "wrong.xml"
    text = configuration(case_from("coupled_plates.yaml"), 2, tmp_path)
    file.write_text(text.replace('first="block"', 'first="nobody"'), "utf-8")
    done = subprocess.run([str(check), str(file)], capture_output=True, check=False, text=True)
    assert done.returncode != 0 or "ERROR" in done.stdout + done.stderr
