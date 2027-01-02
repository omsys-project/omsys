"""Physics blocks solved one after the other, each taking a field of one before it (ADR 0109).

A block that says ``temperature: {from: wall}`` gets the temperature the block ``wall``
computed, at the nodes of the mesh. Nothing goes back, so the order is the whole coupling.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from omsys.model.generated.omsys_v0_1 import CaseFile
from omsys.model.pointers import escape
from omsys.model.validation import blocks_taken_from
from omsys.pipeline.interfaces import GivenField, SICase


def parts(si: SICase) -> dict[str, SICase]:
    """Return the case as one case for each physics block, in the order they are solved.

    Each holds its own block. JSON pointers stay those of the whole case, and so does
    ``case_hash``. A field taken from a block is given as the file that block will write.
    """
    data = si.model_dump(mode="json")["case"]
    blocks = data["physics"]
    taken = {name: blocks_taken_from(block) for name, block in blocks.items()}
    order: list[str] = []
    while len(order) < len(blocks):  # validated: no block takes from itself, or in a circle
        ready = [n for n in blocks if n not in order and set(taken[n].values()) <= set(order)]
        assert ready, "blocks that take from each other in a circle"
        order += ready
    found = {}
    for name in order:
        case = CaseFile.model_validate({**data, "physics": {name: blocks[name]}})
        given = {
            f"/physics/{escape(name)}/{key}": GivenField(
                block=source, field=key, file=Path("blocks") / source / f"{key}.vtkhdf"
            )
            for key, source in taken[name].items()
        }
        found[name] = si.model_copy(update={"case": case, "given": given})
    return found


def with_results(si: SICase, files: dict[tuple[str, str], Path]) -> SICase:
    """Return the block's case with the files its fields are in, by block and field."""
    given: dict[str, Any] = {
        pointer: field.model_copy(update={"file": files[field.block, field.field]})
        for pointer, field in si.given.items()
    }
    return si.model_copy(update={"given": given})
