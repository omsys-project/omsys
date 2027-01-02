"""Read the physical groups of a Gmsh mesh file, format 4.1 in ASCII (ADR 0075).

``omsys query`` uses it to find the cells of a region and the facets of a boundary:
result files hold the field but not the regions, and the run directory keeps the mesh
the backend solved on. Only what a query needs is read: the nodes, and the elements of
the entities that belong to a physical group. The check of an elastic body's supports
needs less, the nodes of each boundary (ADR 0082).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from omsys.pipeline.internal.elements import BY_GMSH


class MeshUnreadable(Exception):
    """The file is not an ASCII Gmsh mesh of format 4.1, or it is malformed."""


@dataclass(frozen=True)
class GroupElements:
    """The elements of one physical group: their Gmsh type and nodes, by node tag."""

    dimension: int
    elements: list[tuple[int, tuple[int, ...]]] = field(default_factory=list)
    """``(gmsh element type, node tags)`` per element."""


@dataclass(frozen=True)
class GmshMesh:
    """The nodes of a mesh and the elements of each physical group."""

    nodes: dict[int, tuple[float, float, float]]
    groups: dict[tuple[int, int], GroupElements]
    """By ``(dimension, physical tag)``."""


def _sections(text: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    rest = text
    while True:
        start = rest.find("$")
        if start < 0:
            return sections
        end_of_name = rest.find("\n", start)
        if end_of_name < 0:
            return sections
        name = rest[start + 1 : end_of_name].strip()
        closing = rest.find(f"$End{name}", end_of_name)
        if closing < 0:
            raise MeshUnreadable(f"section ${name} is not closed")
        sections[name] = rest[end_of_name + 1 : closing]
        rest = rest[closing + len(name) + 4 :]


class _Tokens:
    def __init__(self, text: str) -> None:
        self._items: Iterator[str] = iter(text.split())

    def int(self) -> int:
        return int(next(self._items))

    def float(self) -> float:
        return float(next(self._items))


def _read(path: Path) -> dict[str, str]:
    """Return the sections of an ASCII MSH 4.1 file."""
    try:
        raw = path.read_bytes()
    except OSError as err:
        raise MeshUnreadable(f"it cannot be read ({err})") from err
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as err:
        raise MeshUnreadable("it is not an ASCII mesh file") from err
    sections = _sections(text)
    header = sections.get("MeshFormat", "").split()
    if len(header) < 2 or header[0] != "4.1" or header[1] != "0":
        raise MeshUnreadable("it is not in Gmsh's format 4.1 in ASCII")
    return sections


def read_gmsh(path: Path) -> GmshMesh:
    """Read the nodes and physical groups of an ASCII MSH 4.1 file."""
    sections = _read(path)
    try:
        physical = _entity_groups(sections.get("Entities", ""))
        nodes = _nodes(sections["Nodes"])
        groups = _elements(sections["Elements"], physical)
    except (KeyError, StopIteration, ValueError) as err:
        raise MeshUnreadable(f"its sections are malformed ({err})") from err
    return GmshMesh(nodes=nodes, groups=groups)


def read_boundaries(
    path: Path, dimension: int
) -> tuple[dict[int, tuple[float, float, float]], dict[int, set[int]]]:
    """Read the nodes, and the node tags on each physical group of ``dimension``, by its tag.

    Elements of any type are read, and those of other dimensions skipped.
    """
    sections = _read(path)
    try:
        physical = _entity_groups(sections.get("Entities", ""))
        nodes = _nodes(sections["Nodes"])
        boundaries: dict[int, set[int]] = {}
        lines = iter(sections["Elements"].strip().splitlines())
        blocks = int(next(lines).split()[0])
        for _ in range(blocks):
            of, entity, _, count = (int(v) for v in next(lines).split())
            groups = physical.get((of, entity), []) if of == dimension else []
            on: set[int] = set()
            for _ in range(count):
                element = next(lines)
                if groups:
                    on.update(int(v) for v in element.split()[1:])
            for tag in groups:
                boundaries.setdefault(tag, set()).update(on)
        if not all(on <= nodes.keys() for on in boundaries.values()):
            raise ValueError("an element has a node that is not listed")
    except (KeyError, IndexError, StopIteration, ValueError) as err:
        raise MeshUnreadable(f"its sections are malformed ({err})") from err
    return nodes, boundaries


def _entity_groups(text: str) -> dict[tuple[int, int], list[int]]:
    """Return the physical tags of each entity, by ``(dimension, entity tag)``."""
    groups: dict[tuple[int, int], list[int]] = {}
    if not text.strip():
        return groups
    tokens = _Tokens(text)
    counts = [tokens.int() for _ in range(4)]
    for dimension, count in enumerate(counts):
        for _ in range(count):
            tag = tokens.int()
            for _ in range(3 if dimension == 0 else 6):
                tokens.float()
            groups[(dimension, tag)] = [tokens.int() for _ in range(tokens.int())]
            if dimension > 0:
                for _ in range(tokens.int()):
                    tokens.int()
    return groups


def _nodes(text: str) -> dict[int, tuple[float, float, float]]:
    tokens = _Tokens(text)
    blocks = tokens.int()
    tokens.int()
    tokens.int()
    tokens.int()
    nodes: dict[int, tuple[float, float, float]] = {}
    for _ in range(blocks):
        dimension = tokens.int()
        tokens.int()
        parametric = tokens.int()
        count = tokens.int()
        tags = [tokens.int() for _ in range(count)]
        extra = dimension if parametric else 0
        for tag in tags:
            nodes[tag] = (tokens.float(), tokens.float(), tokens.float())
            for _ in range(extra):
                tokens.float()
    return nodes


NODES_PER_TYPE = {15: 1, **{of: kind.nodes for of, kind in BY_GMSH.items()}}
"""Nodes of the Gmsh element types a query reads: points and the kinds in ``elements``."""


def _elements(
    text: str, physical: dict[tuple[int, int], list[int]]
) -> dict[tuple[int, int], GroupElements]:
    tokens = _Tokens(text)
    blocks = tokens.int()
    tokens.int()
    tokens.int()
    tokens.int()
    groups: dict[tuple[int, int], GroupElements] = {}
    for _ in range(blocks):
        dimension = tokens.int()
        entity = tokens.int()
        kind = tokens.int()
        count = tokens.int()
        if kind not in NODES_PER_TYPE:
            raise MeshUnreadable(
                f"it has elements of Gmsh type {kind}, which a query does not read"
            )
        per = NODES_PER_TYPE[kind]
        elements = []
        for _ in range(count):
            tokens.int()
            elements.append((kind, tuple(tokens.int() for _ in range(per))))
        for tag in physical.get((dimension, entity), []):
            group = groups.setdefault((dimension, tag), GroupElements(dimension))
            group.elements.extend(elements)
    return groups
