"""How a coupled case is solved with preCICE: the settings and its configuration (ADR 0090).

omsys writes preCICE's XML from the ``coupling`` section; users never do (ADR 0018). Each
physics block is a participant with its name, and gives preCICE the points of the interface
its solver knows the field at.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from omsys.model.errors import Issue
from omsys.model.generated import plain
from omsys.model.generated.omsys_v0_1 import CaseFile
from omsys.model.pointers import escape
from omsys.pipeline.interfaces import CouplingField, CouplingPart, SICase

DATA = {
    "temperature": "Temperature",
    "heat_flux": "Heat-Flux",
    "force": "Force",
    "displacement": "Displacement",
}
"""What preCICE calls each field. preCICE's OpenFOAM adapter knows a field by these names."""

VECTORS = ("force", "displacement")
APART = ("displacement",)
"""The fields whose points are a mesh of their own (ADR 0125)."""
FIRST = ("temperature", "force")
"""The fields whose giver starts each time step."""

DEFAULTS: dict[str, Any] = {
    "scheme": "serial",
    "mapping": "rbf",
    "relative_tolerance": 1e-6,
    "max_iterations": 50,
    "acceleration": "quasi_newton",
    "relaxation": 0.5,
}
"""What omsys chooses where ``advanced`` says nothing."""


@dataclass(frozen=True)
class CouplingSettings:
    """How one coupling is solved: the case's ``advanced`` settings, and omsys's defaults.

    A setting that does not apply to the coupling's strength is None.
    """

    scheme: Literal["serial", "parallel"]
    mapping: Literal["nearest_neighbor", "rbf"]
    relative_tolerance: float | None
    max_iterations: int | None
    acceleration: Literal["none", "constant", "aitken", "quasi_newton"] | None
    relaxation: float | None
    chosen_by: dict[str, Literal["case", "omsys"]]
    """Who chose each setting that applies."""


@dataclass(frozen=True)
class Exchange:
    """One field passing from a block to the other."""

    field: CouplingField
    sender: str
    receiver: str


def exchanges(si: SICase) -> list[Exchange]:
    """Return the fields exchanged, the first being the one each time step starts with.

    The block that gives the temperature goes first: the heat flux of the other is then
    found from a temperature just computed, and is what the acceleration works on. In the same
    way the force of the flow goes first and the displacement follows from it (ADR 0125).
    """
    (coupling,) = (si.case.coupling or {}).values()
    first, second = (plain(name) for name in coupling.between)
    found = []
    for item in coupling.exchange:
        sender = plain(item.from_)
        found.append(Exchange(plain(item.field), sender, second if sender == first else first))
    return sorted(found, key=lambda e: e.field not in FIRST)


def parts(si: SICase) -> dict[str, SICase]:
    """Return the coupled case as one case for each physics block, in the case's order.

    Each holds its own block and its part in the coupling. JSON pointers stay those of
    the whole case, and so does ``case_hash``.
    """
    ((name, coupling),) = (si.case.coupling or {}).items()
    fields = exchanges(si)
    data = si.model_dump(mode="json")["case"]
    del data["coupling"]
    found = {}
    for block in data["physics"]:
        part = CouplingPart(
            pointer=f"/coupling/{escape(plain(name))}",
            participant=block,
            interface=plain(coupling.interface),
            mesh=mesh_name(block),
            meshes={e.field: mesh_name(block, e.field) for e in fields if e.field in APART},
            takes={e.field: DATA[e.field] for e in fields if e.receiver == block},
            gives={e.field: DATA[e.field] for e in fields if e.sender == block},
            steps=steps(si),
        )
        case = CaseFile.model_validate({**data, "physics": {block: data["physics"][block]}})
        found[block] = si.model_copy(update={"case": case, "coupling": part})
    return found


def steps(si: SICase) -> int:
    """Return the number of time steps, as the backends count them."""
    start, end, step = _time(si)
    return round((end - start) / step)


def _time(si: SICase) -> tuple[float, float, float]:
    time = si.case.solver.time if si.case.solver is not None else None
    assert time is not None  # validated: a coupled case has one
    start = 0.0 if time.start is None else float(plain(time.start))
    return start, float(plain(time.end)), float(plain(time.step))


def settings(si: SICase) -> CouplingSettings:
    """Return the settings of the case's coupling, with omsys's where it gives none."""
    (coupling,) = (si.case.coupling or {}).values()
    given = {} if coupling.advanced is None else coupling.advanced.model_dump(exclude_none=True)
    iterated = ("relative_tolerance", "max_iterations", "acceleration", "relaxation")
    unused = set() if coupling.strength == "strong" else set(iterated)
    if given.get("acceleration") == "none":
        unused.add("relaxation")
    values: dict[str, Any] = {
        k: None if k in unused else given.get(k, v) for k, v in DEFAULTS.items()
    }
    return CouplingSettings(
        **values,
        chosen_by={k: "case" if k in given else "omsys" for k in DEFAULTS if k not in unused},
    )


def both_listen(si: SICase | None, blocks: list[str]) -> Issue:
    """Return the refusal of two solvers that each wait for the other to connect."""
    assert si is not None and si.coupling is not None
    return Issue(
        "backend.unsupported_coupling",
        si.coupling.pointer,
        "the solvers of both blocks wait for the other to connect, so neither can",
        found=", ".join(blocks),
        fix="choose another backend for one of them",
    )


def outcome(si: SICase, natives: dict[str, Path]) -> tuple[dict[str, Any], list[Issue]]:
    """Return what the run record says of the coupling, and any time step not agreed on.

    ``natives`` is the folder each block's solver ran in, where preCICE left its logs of
    the iterations; the record's counts are None when there is none. preCICE stops both
    solvers at the first time step they do not agree in, so there is at most one.
    """
    ((name, coupling),) = (si.case.coupling or {}).items()
    windows = next(filter(None, (_iterations(d, block) for block, d in natives.items())), None)
    chosen = settings(si)
    missed = None
    if coupling.strength == "strong":
        last = windows[-1][0] if windows else 0
        left = (_unfinished(d, block, last, chosen) for block, d in natives.items())
        missed = next(filter(None, left), None)
    if missed is not None:
        windows = [*(windows or []), missed]
    record = {
        "name": plain(name),
        "between": [plain(b) for b in coupling.between],
        "interface": plain(coupling.interface),
        "exchange": [asdict(e) for e in exchanges(si)],
        "strategy": "partitioned",
        "strength": str(coupling.strength),
        "settings": {k: v for k, v in asdict(chosen).items() if v is not None},
        "steps": steps(si),
        "steps_done": None if windows is None else len(windows) - (missed is not None),
        "iterations": None if windows is None else sum(n for _, n in windows),
        "most_iterations": None if windows is None else max(n for _, n in windows),
        "steps_not_converged": None if windows is None else int(missed is not None),
    }
    if missed is None:
        return record, []
    return record, [
        Issue(
            "run.coupling_not_converged",
            f"/coupling/{escape(plain(name))}",
            f"the two solvers did not agree within {chosen.max_iterations} iterations in "
            f"time step {missed[0]} of {steps(si)}",
            expected=f"a relative change of at most {chosen.relative_tolerance:g}",
            fix="shorten the time step, or under `advanced` raise max_iterations or change "
            "the acceleration",
        )
    ]


def as_one(si: SICase) -> dict[str, Any]:
    """Return what the run record says of a coupling solved as one system (ADR 0124).

    There is no exchange to count, and a steady run has no steps.
    """
    ((name, coupling),) = (si.case.coupling or {}).items()
    return {
        "name": plain(name),
        "between": [plain(b) for b in coupling.between],
        "interface": plain(coupling.interface),
        "exchange": [asdict(e) for e in exchanges(si)],
        "strategy": "monolithic",
        "strength": str(coupling.strength),
        "settings": {},
        "steps": None,
        "steps_done": None,
        "iterations": None,
        "most_iterations": None,
        "steps_not_converged": None,
    }


def _iterations(directory: Path, participant: str) -> list[tuple[int, int]] | None:
    """Read preCICE's log: each finished time step's number and its iterations."""
    path = directory / f"precice-{participant}-iterations.log"
    if not path.is_file():
        return None
    lines = [line.split() for line in path.read_text("utf-8").splitlines() if line.strip()]
    if not lines:  # the solver stopped before preCICE wrote any
        return None
    header, *rows = lines
    found = []
    for row in rows:
        values = dict(zip(header, row, strict=False))
        found.append((int(values["TimeWindow"]), int(values["Iterations"])))
    return found or None


def _unfinished(
    directory: Path, participant: str, last: int, chosen: CouplingSettings
) -> tuple[int, int] | None:
    """Return the time step after ``last`` and its iterations, if they ran out in it.

    preCICE lists no such step in its log of the iterations: it stops there. Its log of the
    residuals has a line for each iteration, written by the solver that measures them.
    """
    path = directory / f"precice-{participant}-convergence.log"
    if not path.is_file():
        return None
    rows = [line.split() for line in path.read_text("utf-8").splitlines() if line.strip()][1:]
    if not rows:
        return None
    step, iteration, *residuals = rows[-1]
    assert chosen.max_iterations is not None and chosen.relative_tolerance is not None
    agreed = all(float(r) <= chosen.relative_tolerance for r in residuals)
    if int(step) <= last or int(iteration) < chosen.max_iterations or agreed:
        return None
    return int(step), int(iteration)


def configuration(
    si: SICase,
    dimension: int,
    directory: Path,
    *,
    listener: str | None = None,
    port: int | None = None,
) -> str:
    """Return preCICE's configuration for the coupled case, as XML.

    ``dimension`` is the mesh's. In ``directory``, which exists, the two solvers leave
    each other their addresses. ``listener`` is the block whose solver waits for the
    other to connect, on ``port``; by default the first, on a port preCICE finds.
    """
    (coupling,) = (si.case.coupling or {}).values()
    chosen, fields = settings(si), exchanges(si)
    first, second = fields[0].sender, fields[0].receiver
    start, end, _ = _time(si)
    root = ET.Element("precice-configuration")
    log = ET.SubElement(root, "log")
    _add(log, "sink", filter="%Severity% > debug and %Rank% = 0", enabled="true",
         format="[precice] %Severity% %Message%")  # fmt: skip
    for item in fields:
        kind = "data:vector" if item.field in VECTORS else "data:scalar"
        _add(root, kind, name=DATA[item.field])
    for block in (first, second):
        for name, on_it in _meshes(block, fields).items():
            mesh = _add(root, "mesh", name=name, dimensions=str(dimension))
            for item in on_it:
                _add(mesh, "use-data", name=DATA[item.field])
    for block in (first, second):
        participant = _add(root, "participant", name=block)
        for name in _meshes(block, fields):
            _add(participant, "provide-mesh", name=name)
        for item in fields:
            if _maps(item) == block:
                other = item.receiver if item.sender == block else item.sender
                _add(participant, "receive-mesh",
                     attributes={"name": mesh_name(other, item.field), "from": other})  # fmt: skip
        for item in fields:
            kind = "write-data" if item.sender == block else "read-data"
            _add(participant, kind, name=DATA[item.field], mesh=mesh_name(block, item.field))
        for item in fields:
            if _maps(item) == block:
                _mapping(participant, item, chosen.mapping)
    waits = first if listener is None else listener
    # preCICE 3.5 has the participant it calls the connector listen. One connection, between
    # the first processes of the two solvers, also passes where others cannot.
    _add(root, "m2n:sockets", acceptor=second if waits == first else first, connector=waits,
         attributes={
             **({} if port is None else {"port": str(port)}),
             "exchange-directory": str(directory),
             "enforce-gather-scatter": "true",
         })  # fmt: skip

    kind = "implicit" if coupling.strength == "strong" else "explicit"
    scheme = _add(root, f"coupling-scheme:{chosen.scheme}-{kind}")
    _add(scheme, "participants", first=first, second=second)
    _add(scheme, "time-window-size", value=repr((end - start) / steps(si)))
    _add(scheme, "max-time-windows", value=str(steps(si)))
    for item in fields:
        # The one that goes first in a serial scheme gives its field before it is asked for.
        starts = chosen.scheme == "serial" and item.sender == first
        _add(scheme, "exchange",
             attributes={"data": DATA[item.field], "mesh": _sent_on(item),
                         "from": item.sender, "to": item.receiver,
                         "initialize": "false" if starts else "true"})  # fmt: skip
    if kind == "implicit":
        _iteration(scheme, chosen, fields)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def mesh_name(block: str, field: CouplingField | None = None) -> str:
    """Return what preCICE calls the points of ``block`` on the interface, for a field.

    A displacement has points of its own, since a flow does not know it where it knows the
    force.
    """
    return f"{block}-displacement-mesh" if field in APART else f"{block}-mesh"


def _meshes(block: str, fields: list[Exchange]) -> dict[str, list[Exchange]]:
    """Return a block's meshes, each with the fields exchanged on it."""
    found: dict[str, list[Exchange]] = {}
    for item in fields:
        found.setdefault(mesh_name(block, item.field), []).append(item)
    return found


def _maps(item: Exchange) -> str:
    """Return the block that maps a field from one mesh to the other.

    A force is shared out among the points of the receiver, which preCICE does in parallel only
    where it is written. Any other field is read from around each of them.
    """
    return item.sender if item.field == "force" else item.receiver


def _sent_on(item: Exchange) -> str:
    """Return the mesh a field passes between the blocks on."""
    return mesh_name(item.receiver if item.field == "force" else item.sender, item.field)


def _add(
    parent: ET.Element, tag: str, attributes: dict[str, str] | None = None, **more: str
) -> ET.Element:
    return ET.SubElement(parent, tag, {**more, **(attributes or {})})


def _mapping(participant: ET.Element, item: Exchange, mapping: str) -> None:
    attributes = {
        "direction": "write" if item.field == "force" else "read",
        "from": mesh_name(item.sender, item.field),
        "to": mesh_name(item.receiver, item.field),
        # A force is a sum over an area, and the sum has to stay; the others are values at a point.
        "constraint": "conservative" if item.field == "force" else "consistent",
    }
    if mapping == "nearest_neighbor":
        _add(participant, "mapping:nearest-neighbor", attributes)
        return
    # Thin-plate splines have no radius to choose, so the mapping does not depend on
    # how fine the meshes are; the partition of unity keeps its cost near linear.
    rbf = _add(participant, "mapping:rbf-pum-direct", attributes)
    _add(rbf, "basis-function:thin-plate-splines")


def _iteration(scheme: ET.Element, chosen: CouplingSettings, fields: list[Exchange]) -> None:
    """Add how a time step is repeated: until when, and from what guess."""
    _add(scheme, "max-iterations", value=str(chosen.max_iterations))
    _, last = fields
    (judged,) = (item for item in fields if item.field in ("temperature", "displacement"))
    _add(scheme, "relative-convergence-measure", limit=repr(chosen.relative_tolerance),
         data=DATA[judged.field], mesh=_sent_on(judged),
         strict="true")  # fmt: skip
    if chosen.acceleration == "none":
        return
    tag = {"constant": "constant", "aitken": "aitken", "quasi_newton": "IQN-ILS"}
    acceleration = _add(scheme, f"acceleration:{tag[str(chosen.acceleration)]}")
    if chosen.acceleration == "constant":
        _add(acceleration, "relaxation", value=repr(chosen.relaxation))
        return
    # In a parallel scheme both fields are accelerated; preCICE scales each by its residuals.
    both = chosen.scheme == "parallel"
    for item in fields if both else [last]:
        _add(acceleration, "data", mesh=_sent_on(item), name=DATA[item.field])
    _add(acceleration, "initial-relaxation", value=repr(chosen.relaxation))
