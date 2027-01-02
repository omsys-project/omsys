"""Physics blocks solved one after the other, one taking a field of another (ADR 0109).

The fakes write fixture values: nothing here tests an engine.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from test_coupled_run import block_record, codes, fake
from test_interfaces import si_case
from test_run_record import written

from omsys.pipeline.internal import sequence
from omsys.pipeline.internal.run import PerBlock, RunResult, dry_run_case, run_case

CASE = Path(__file__).parents[1] / "model" / "cases" / "valid" / "elastic_heated_by_a_block.yaml"


def run(tmp_path: Path, heat: str = "SizedBackend", **changes: Any) -> RunResult:
    backend = PerBlock({"heat": fake(heat), "plate": fake("StretchedBackend")})
    return run_case(CASE, tmp_path / "run", mesher=fake("SquareMesher"), backend=backend, **changes)


def test_the_block_a_field_is_taken_from_goes_first() -> None:
    parts = sequence.parts(si_case(CASE.name))
    assert list(parts) == ["heat", "plate"]  # the case lists them the other way round
    assert not parts["heat"].given
    (given,) = parts["plate"].given.values()
    assert list(parts["plate"].given) == ["/physics/plate/temperature"]
    assert (given.block, given.field) == ("heat", "temperature")
    assert parts["heat"].case_hash == parts["plate"].case_hash


@pytest.mark.parametrize("retry", [False, True])
def test_the_second_block_gets_the_result_of_the_first(tmp_path: Path, retry: bool) -> None:
    result = run(tmp_path, retry_alternatives=retry)
    assert result.ok, result.issues
    record = written(result)
    assert record["coupling"] is None
    assert list(record["blocks"]) == ["heat", "plate"]
    assert {f["block"] for f in record["results"]} == {"heat", "plate"}
    plate = result.directory / "blocks" / "plate"
    case = json.loads((plate / "native" / "case.json").read_text("utf-8"))
    given = Path(case["given"]["/physics/plate/temperature"]["file"])
    assert given.is_file() and given.is_relative_to(result.directory / "blocks" / "heat")
    # The expansion at the given temperature is part of the strain that is checked.
    strain = {a["assumption"]: a for a in block_record(result, "plate")["assumptions"]}
    highest = 1 + 1 + 0.25**2  # the fixture of SizedBackend, in kelvins above 0 K
    assert strain["small_strain"]["value"] == pytest.approx(1e-2 * highest)
    assert "one after the other" in (result.directory / "report.md").read_text("utf-8")


def test_a_block_is_not_solved_without_the_field_it_takes(tmp_path: Path) -> None:
    result = run(tmp_path, heat="FailingBackend")
    assert result.record["status"] == "failed"
    assert [b["status"] for b in result.record["blocks"].values()] == ["failed", "refused"]
    assert codes(block_record(result, "plate")["issues"]) == ["run.other_block_stopped"]


def test_a_dry_run_counts_every_block(tmp_path: Path) -> None:
    done = dry_run_case(CASE, mesher=fake("FakeMesher"), backend=fake("CountingBackend"))
    assert codes(done.issues) == ["backend.unsupported_physics"]  # it has heat only
    assert done.blocks is not None and list(done.blocks) == ["heat", "plate"]
