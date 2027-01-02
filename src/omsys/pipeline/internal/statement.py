"""The problem a run solves, in plain words, with the total of each load (ADR 0104).

Everything comes from the case, the physics catalog and the mesh made: a load on the
wrong face, or a traction given where a force was meant, shows as a wrong number here
before anything is solved. No text is written by a language model (ADR 0038).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from omsys.model.catalog import CATALOG_KEY, catalog_entries
from omsys.model.domains import domains_of
from omsys.model.pointers import escape
from omsys.model.validation import SOLIDS, blocks_taken_from

from ..interfaces import SICase
from .checks import Balance, NotChecked, Points
from .elements import BY_GMSH
from .fields import ReaderUnavailable, modules
from .msh import MeshUnreadable, read_gmsh
from .query import Cells, QueryError, Read

UNITS = {"force": "N", "heat": "W"}
"""What the total of a load is, and its unit in 3D; per metre of thickness in 2D."""

GMSH_MIDDLES = {
    11: ((0, 1), (1, 2), (0, 2), (0, 3), (2, 3), (1, 3)),
    12: (
        *((0, 1), (0, 3), (0, 4), (1, 2), (1, 5), (2, 3)),
        *((2, 6), (3, 7), (4, 5), (4, 7), (5, 6), (6, 7)),
        *((0, 1, 2, 3), (0, 1, 4, 5), (0, 3, 4, 7), (1, 2, 5, 6), (2, 3, 6, 7), (4, 5, 6, 7)),
        tuple(range(8)),
    ),
}
"""The corners each further node lies between, in Gmsh's order, where it is not VTK's: the
tetrahedron and the hexahedron of order 2."""

NAMES = {"youngs_modulus": "Young's modulus", "poisson_ratio": "Poisson's ratio"}
"""Material properties whose names are not their words."""

Case = dict[str, Any]


def problem(directory: Path, si: SICase, mesh: Case, values: list[Case]) -> Case:
    """Return the statement of the problem, a list of sentences, and its loads.

    ``mesh`` and ``values`` are the run record's: the mesh made, and every quantity of the
    case as written and in SI.
    """
    case = si.model_dump(mode="json")["case"]
    words = _Words(case, mesh, {v["pointer"]: v for v in values})
    totals = _Totals(directory, si, case, mesh)
    sentences = [words.domain()]
    loads: list[Case] = []
    for name, block in case["physics"].items():
        sentences += words.block(name, block)
        for load in _loads(name, block):
            totals.add(load)
            sentences.append(words.load(load))
            loads.append({k: v for k, v in load.items() if not k.startswith("_")})
        sentences += words.conditions(name, block)
        sentences += words.rest(name, block, si)
    return {"statement": [s for s in sentences if s], "loads": loads}


def together(problems: list[Case | None]) -> Case | None:
    """Return the statements of the blocks of a coupled run as one, once all have a mesh."""
    found = [p for p in problems if p is not None]
    if len(found) < len(problems):
        return None
    return {key: [item for p in found for item in p[key]] for key in ("statement", "loads")}


# --- the loads ---------------------------------------------------------------------------


def _loads(name: str, block: Case) -> Iterator[Case]:
    """Yield each load whose total is known before the solve."""
    at = f"/physics/{name}"
    kind = block["type"]
    given: list[tuple[str, str, str, Any, str]] = []
    if kind == "heat_transfer" and block.get("source") is not None:
        given += [
            ("source", f"{at}/source", region, block["source"], "heat")
            for region in domains_of(block)
        ]
    if kind in SOLIDS and block.get("body_force") is not None:
        given += [
            ("body_force", f"{at}/body_force", region, block["body_force"], "force")
            for region in domains_of(block)
        ]
    for i, condition in enumerate(block.get("boundary_conditions") or []):
        pointer, where = f"{at}/boundary_conditions/{i}", condition["boundary"]
        if condition["type"] == "heat_flux":
            given.append(("heat_flux", pointer, where, condition["value"], "heat"))
        elif kind in SOLIDS and condition["type"] in ("traction", "pressure"):
            given.append((condition["type"], pointer, where, condition["value"], "force"))
    for load, pointer, region, value, quantity in given:
        yield {
            "load": load,
            "condition": pointer,
            "physics": name,
            "region": region,
            "quantity": quantity,
            "_value": value,
            "_at": pointer if load in ("source", "body_force") else f"{pointer}/value",
        }


class _Totals:
    """Integrates the loads over the mesh."""

    def __init__(self, directory: Path, si: SICase, case: Case, mesh: Case) -> None:
        self.directory, self.si, self.case, self.mesh = directory, si, case, mesh
        self.axes = "xyz"[: mesh["dimension"]]
        time = (case.get("solver") or {}).get("time")
        self.start = None if time is None else float(time.get("start") or 0.0)
        self.found: Balance | None = None

    def add(self, load: Case) -> None:
        """Give a load its ``resultant``, or the ``reason`` there is none."""
        load["unit"] = UNITS[load["quantity"]] + ("/m" if len(self.axes) == 2 else "")
        load["time"] = None
        load["resultant"] = load["reason"] = None
        varies = any(p.startswith(load["_at"]) for p in self.si.expressions)
        if varies:
            load["time"] = self.start
        region = self.mesh["regions"][load["region"]]
        try:
            if load["load"] == "pressure" or varies or region["measure"] is None:
                total = self.integrate(load)
            else:
                total = [v * region["measure"] for v in self.constant(load)]
            if not all(math.isfinite(v) for v in total):
                raise NotChecked("it is not a finite number")
            load["resultant"] = total
        except NotChecked as err:
            load["reason"] = str(err)
        except MeshUnreadable as err:
            load["reason"] = f"the mesh cannot be read: {err}"
        except (QueryError, ReaderUnavailable) as err:
            load["reason"] = err.issue.message

    def constant(self, load: Case) -> list[float]:
        value = load["_value"]
        if load["quantity"] == "heat":
            return [float(value)]
        return [float(value.get(axis) or 0.0) for axis in self.axes]

    def integrate(self, load: Case) -> list[float]:
        np, _ = modules()
        b, at, value = self.balance(), load["_at"], load["_value"]
        t = self.start or 0.0
        integrand: Callable[[Points], Any]
        if load["load"] == "pressure":

            def integrand(w: Points) -> Any:
                assert w.normals is not None
                p = b.value(at, value, w.x, t)
                return -p[:, :, None] * w.normals[:, :, : len(self.axes)]

        elif load["quantity"] == "heat":

            def integrand(w: Points) -> Any:
                return b.value(at, value, w.x, t)

        else:

            def integrand(w: Points) -> Any:
                parts = [b.value(f"{at}/{a}", value.get(a), w.x, t) for a in self.axes]
                return np.stack(parts, axis=-1)

        return b.term(
            load["load"], None, load["region"], integrand, normals=load["load"] == "pressure"
        ).values

    def balance(self) -> Balance:
        """Return what integrates over the mesh itself, read once."""
        if self.found is None:
            last = _as_read(self.directory / self.mesh["file"], self.mesh["dimension"])
            record = {"mesh": self.mesh}
            self.found = Balance(self.directory, self.si, self.case, record, {}, last)
        return self.found


def _vtk_order(kind: int) -> list[int]:
    """Return where each node of VTK's element is in Gmsh's."""
    found = BY_GMSH[kind]
    places = {frozenset(m): found.corners + i for i, m in enumerate(GMSH_MIDDLES[kind])}
    return [*range(found.corners), *(places[frozenset(m)] for m in found.middles)]


def _as_read(path: Path, dimension: int) -> Read:
    """Return the mesh as a result without a field: its points and its cells."""
    np, _ = modules()
    mesh = read_gmsh(path)
    index = {tag: i for i, tag in enumerate(mesh.nodes)}
    by_kind: dict[int, list[list[int]]] = {}
    for (d, _tag), group in mesh.groups.items():
        for kind, nodes in group.elements if d == dimension else ():
            if kind not in BY_GMSH:
                raise NotChecked(f"omsys does not read Gmsh's elements of type {kind}")
            by_kind.setdefault(kind, []).append([index[n] for n in nodes])
    cells = []
    for kind, rows in by_kind.items():
        found = BY_GMSH[kind]
        nodes = np.asarray(rows, dtype=np.int64)
        if kind in GMSH_MIDDLES:
            nodes = nodes[:, _vtk_order(kind)]
        cells.append(Cells(found.dimension, nodes))
    points = np.asarray(list(mesh.nodes.values()), dtype=float)
    return Read(points, np.zeros((len(points), 1)), 0.0, cells, dimension)


# --- the words ---------------------------------------------------------------------------


class _Words:
    """Writes the sentences."""

    def __init__(self, case: Case, mesh: Case, values: dict[str, Case]) -> None:
        self.case, self.mesh, self.values = case, mesh, values
        self.dimension: int = mesh["dimension"]

    def domain(self) -> str:
        regions = self.mesh["regions"]
        names = sorted({d for b in self.case["physics"].values() for d in domains_of(b)})
        parts = []
        for name in names:
            region = regions[name]
            extent = ""
            if region["low"] is not None:
                sides = zip(region["low"], region["high"], strict=True)
                extent = (
                    ", within " + " × ".join(f"{_n(h - lo)} m" for lo, h in sides)  # noqa: RUF001
                )
            parts.append(f"`{name}`{self.size(name)}{extent}")
        time = (self.case.get("solver") or {}).get("time")
        when = "A steady problem"
        if time is not None:
            steps = f"in steps of {_n(time['step'])} s,"
            if time.get("adaptive") is not None:
                error = _n(time["adaptive"]["tolerance"])
                steps = f"in steps that adapt to an error of at most {error} K each,"
            when = (
                f"A problem in time, from {_n(time.get('start') or 0.0)} s to {_n(time['end'])} s "
                f"{steps}"
            )
        return f"{when} in {self.dimension}D on {' and '.join(parts)}."

    def block(self, name: str, block: Case) -> list[str]:
        entry = catalog_entries()[block["type"]][CATALOG_KEY]
        plane = f" In plane {block['plane']}." if block.get("plane") else ""
        sentences = [f"`{name}`: {entry['summary']}{plane}"]
        if block["type"] == "weak_form":
            return sentences + self.form(name, block)
        for region, of in domains_of(block).items():
            at, material = f"/materials/{of}", self.case["materials"][of]
            needed = [p["name"] for p in entry["material_properties"] if p["name"] in material]
            properties = ", ".join(
                f"{NAMES.get(p, p.replace('_', ' '))} {self.written(f'{at}/{p}', material[p])}"
                for p in needed
            )
            sentences.append(f"`{region}` is made of `{of}`: {properties}.")
        if block.get("gravity") is not None:
            at = f"/physics/{name}"
            reference = self.written(f"{at}/reference_temperature", block["reference_temperature"])
            sentences.append(
                f"Gravity acts with {self.vector(f'{at}/gravity', block['gravity'])}, and the "
                f"fluid's weight changes with its temperature above {reference}."
            )
        if block["type"] == "linear_elasticity" and block.get("temperature") is not None:
            at, source = f"/physics/{name}", blocks_taken_from(block).get("temperature")
            written = (
                f"the one `{source}` has"
                if source
                else self.vector(f"{at}/temperature", block["temperature"])
            )
            reference = self.vector(f"{at}/reference_temperature", block["reference_temperature"])
            sentences.append(
                f"Its temperature is {written}; it expands from its shape at {reference}."
            )
        for key in ("initial_temperature", "initial_displacement", "initial_velocity"):
            if block.get(key) is not None:
                written = self.vector(f"/physics/{name}/{key}", block[key])
                sentences.append(f"At the start the {key.removeprefix('initial_')} is {written}.")
        return sentences

    def form(self, name: str, block: Case) -> list[str]:
        """Say a weak form of the user's own (ADR 0129)."""
        at = f"/physics/{name}"
        given = block.get("coefficients") or {}
        sentences = [f"The unknown `u` is a {block['quantity'].replace('_', ' ')}."]
        if given:
            written = ", ".join(
                f"`{c}` = {self.written(f'{at}/coefficients/{escape(c)}', v)}"
                for c, v in given.items()
            )
            sentences.append(f"With {written}.")
        integrals = " + ".join(
            f"∫ `{i['integrand']}` over `{i['over']}`" for i in block["integrals"]
        )
        return [*sentences, f"For every test function `v`, {integrals} = 0."]

    def load(self, load: Case) -> str:
        written = self.vector(load["_at"], load["_value"])
        what = {
            "source": f"heat source of {written}",
            "body_force": f"body force of {written}",
            "heat_flux": f"heat flux of {written} into the body",
            "traction": f"force per area of {written}",
            "pressure": f"pressure of {written}, pushing on the body",
        }[load["load"]]
        sentence = f"{self.where(load['region'])}: {what}"
        if load["resultant"] is None:
            return f"{sentence}. Its total is not known: {load['reason']}."
        unit = UNITS[load["quantity"]] + (
            " per metre of thickness" if load["unit"].endswith("/m") else ""
        )
        numbers = [_n(v) for v in _tidy(load["resultant"])]
        total = f"({', '.join(numbers)})" if load["quantity"] == "force" else numbers[0]
        moment = "" if load["time"] is None else f" at t = {_n(load['time'])} s"
        return f"{sentence}. In total a {_kind(load)} of {total} {unit}{moment}."

    def conditions(self, name: str, block: Case) -> list[str]:
        """Say the conditions that are not loads."""
        sentences = []
        for i, c in enumerate(block.get("boundary_conditions") or []):
            at = f"/physics/{name}/boundary_conditions/{i}"
            kind, where = c["type"], self.where(c["boundary"])
            if kind == "temperature":
                text = f"temperature held at {self.vector(f'{at}/value', c['value'])}"
            elif kind == "convection":
                ambient = self.vector(f"{at}/ambient", c["ambient"])
                coefficient = self.vector(f"{at}/coefficient", c["coefficient"])
                text = (
                    f"heat exchanged with surroundings at {ambient}, "
                    f"with a coefficient of {coefficient}"
                )
            elif kind == "displacement":
                axes = "xyz"[: self.dimension]
                fixed = [a for a in axes if c.get(a) is not None]
                free = [a for a in axes if c.get(a) is None]
                text = "displacement held at " + self.vector(at, {a: c[a] for a in fixed})
                text += f"; free in {' and '.join(free)}" if free else ""
            elif kind == "symmetry":
                text = "a plane of symmetry: free along it, held from moving through it"
            elif kind == "velocity":
                given = {a: c["value"].get(a) for a in "xyz"[: self.dimension]}
                zero = all(v in (None, 0) for v in given.values())
                text = (
                    "the fluid is at rest, as at a wall"
                    if zero
                    else f"velocity of {self.vector(f'{at}/value', given)}"
                )
            elif kind == "value":
                text = f"`u` held at {self.vector(f'{at}/value', c['value'])}"
            elif kind == "slip":
                text = "nothing flows through, and nothing holds the fluid back along it"
            elif kind == "pressure" and block["type"] not in SOLIDS:
                text = f"open, at a pressure of {self.vector(f'{at}/value', c['value'])}"
            else:
                continue  # a load
            sentences.append(f"{where}: {text}.")
        return sentences

    def rest(self, name: str, block: Case, si: SICase) -> list[str]:
        """Say what the boundaries without a condition are, and what comes from a coupling."""
        sentences = []
        given = {c["boundary"] for c in block.get("boundary_conditions") or []}
        if si.coupling is not None and si.coupling.participant == name:
            part = si.coupling
            given.add(part.interface)
            takes, gives = (
                " and ".join(f.replace("_", " ") for f in sorted(fields)) or "nothing"
                for fields in (part.takes, part.gives)
            )
            sentences.append(
                f"{self.where(part.interface)}: coupled with the other physics; it takes the "
                f"{takes} from there and gives the {gives}."
            )
        if si.monolithic:
            ((_, coupling),) = self.case["coupling"].items()
            if name != coupling["between"][-1]:
                return []  # both blocks share the boundary that is left: said once
            given |= {
                c["boundary"]
                for b in self.case["physics"].values()
                for c in b.get("boundary_conditions") or []
            } | {coupling["interface"]}
            both = " and ".join(f"`{b}`" for b in coupling["between"])
            sentences.append(
                f"{self.where(coupling['interface'])}: {both} are joined, with the same "
                "temperature and heat flux on both sides, and solved as one system."
            )
        regions = self.mesh["regions"]
        tags = {regions[n]["tag"] for n in given if n in regions}
        bare = sorted(
            n for n, r in regions.items() if r["kind"] == "boundary" and r["tag"] not in tags
        )
        default = {
            "heat_transfer": "insulated",
            "linear_elasticity": "free",
            "hyperelasticity": "free",
            "plasticity": "free",
            "thermal_flow": "without heat conducted through it",
        }.get(block["type"])
        if default is None:
            return sentences
        if block["type"] == "thermal_flow":
            thermal = {
                c["boundary"]
                for c in block.get("boundary_conditions") or []
                if c["type"] in ("temperature", "heat_flux")
            }
            if si.coupling is not None:
                thermal.add(si.coupling.interface)
            bare = sorted({*bare, *(given - thermal)})
        named = f", such as {', '.join(f'`{n}`' for n in bare)}," if bare else ""
        sentences.append(f"Any other part of the boundary{named} is {default}.")
        return sentences

    def where(self, region: str) -> str:
        inside = self.mesh["regions"][region]["kind"] == "domain"
        return f"{'In' if inside else 'On'} `{region}`{self.size(region)}"

    def size(self, region: str) -> str:
        found = self.mesh["regions"][region]
        if found["measure"] is None:
            return ""
        power = self.dimension - (found["kind"] == "boundary")
        word, unit = {1: ("length", "m"), 2: ("area", "m²"), 3: ("volume", "m³")}[power]
        return f" ({word} {_n(found['measure'])} {unit})"

    def vector(self, pointer: str, value: Any) -> str:
        """Return a value as written; for a vector, with the name of each component given."""
        if not isinstance(value, dict) or pointer in self.values or "expression" in value:
            return self.written(pointer, value)
        parts = [
            f"{axis} = {self.written(f'{pointer}/{axis}', value[axis])}"
            for axis in "xyz"
            if value.get(axis) is not None
        ]
        return ", ".join(parts) or "0"

    def written(self, pointer: str, value: Any) -> str:
        """Return a quantity as the case writes it, with its unit."""
        found = self.values.get(pointer)
        if found is None and isinstance(value, dict) and "table" in value:
            ends = [
                [self.written(f"{pointer}/table/{i}/{j}", None) for j in (0, 1)]
                for i in (0, len(value["table"]) - 1)
            ]
            between = " to ".join(f"{property} at {at}" for at, property in ends)
            return f"from a table in the temperature, {between}"
        if found is None:
            return str(value)
        original, unit = found["as_written"], found["si_unit"]
        if isinstance(original, dict):
            unit = original.get("unit", unit)
            if "expression" in original:
                of = original.get("temperature_unit")
                return f"`{original['expression']}` {unit}" + (f" with T in {of}" if of else "")
            return f"{original['value']} {unit}"
        if isinstance(original, int | float):
            return f"{original} {unit}" if unit not in ("", "1") else f"{original}"
        return str(original)


def _kind(load: Case) -> str:
    return "force" if load["quantity"] == "force" else "heat flow"


def _n(value: float) -> str:
    return f"{value:.6g}"


def _tidy(values: list[float]) -> list[float]:
    """Return 0 for components that only round-off keeps from it."""
    largest = max((abs(v) for v in values), default=0.0)
    return [0.0 if abs(v) <= 1e-12 * largest else v for v in values]
