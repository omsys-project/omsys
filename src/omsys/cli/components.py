"""The backends and the mesher the commands can use, and where each one runs (ADR 0060).

Backends are found through the ``omsys.backends`` entry-point group. A backend
that omsys knows runs in its own environment; any other runs in a separate
process of omsys's own Python.
"""

from __future__ import annotations

from collections.abc import Callable
from importlib.metadata import entry_points

from omsys.adapters.fenicsx import FENICSX_BACKEND, fenicsx_environment_python
from omsys.adapters.gmsh import GMSH_MESHER, gmsh_environment_python
from omsys.pipeline.interfaces import BACKENDS_ENTRY_POINT_GROUP
from omsys.pipeline.internal.run import Component
from omsys.pipeline.internal.runner import Environment

_KNOWN: dict[str, tuple[str, Callable[[], list[str]]]] = {
    "fenicsx": (FENICSX_BACKEND, fenicsx_environment_python),
}
"""Backends with an environment of their own: factory and the command starting its Python."""


def backends() -> dict[str, Component]:
    """Return every installed backend by name, sorted by name."""
    found: dict[str, Component] = {}
    for point in entry_points(group=BACKENDS_ENTRY_POINT_GROUP):
        if point.name in _KNOWN:
            factory, python = _KNOWN[point.name]
            found[point.name] = Component(factory, Environment(point.name, python=tuple(python())))
        else:
            found[point.name] = Component(point.value, Environment(point.name))
    for name, (factory, python) in _KNOWN.items():  # a source checkout without metadata
        if name not in found:
            found[name] = Component(factory, Environment(name, python=tuple(python())))
    return dict(sorted(found.items()))


def mesher() -> Component:
    """Return the mesher: Gmsh, in its own environment."""
    return Component(GMSH_MESHER, Environment("gmsh", python=tuple(gmsh_environment_python())))
