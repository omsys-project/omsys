"""The backends and the mesher the commands can use, and where each one runs (ADR 0060).

Backends are found through the ``omsys.backends`` entry-point group. A backend
that omsys knows runs in its own environment; any other runs in a separate
process of omsys's own Python.
"""

from __future__ import annotations

from collections.abc import Callable
from importlib.metadata import entry_points

from omsys.adapters.fenicsx import (
    FENICSX_BACKEND,
    fenicsx_environment_python,
    fenicsx_environment_variables,
)
from omsys.adapters.gmsh import GMSH_MESHER, gmsh_environment_python
from omsys.adapters.mfem import MFEM_BACKEND, mfem_environment_python, mfem_environment_variables
from omsys.adapters.openfoam import (
    OPENFOAM_BACKEND,
    openfoam_environment_python,
    openfoam_environment_variables,
)
from omsys.pipeline.interfaces import BACKENDS_ENTRY_POINT_GROUP
from omsys.pipeline.internal.run import Component
from omsys.pipeline.internal.runner import Environment

_KNOWN: dict[str, tuple[str, Callable[[], list[str]], Callable[[], dict[str, str]]]] = {
    "fenicsx": (FENICSX_BACKEND, fenicsx_environment_python, fenicsx_environment_variables),
    "mfem": (MFEM_BACKEND, mfem_environment_python, mfem_environment_variables),
    "openfoam": (OPENFOAM_BACKEND, openfoam_environment_python, openfoam_environment_variables),
}
"""Backends with an environment of their own: factory, the command starting its Python, and
the variables it needs."""


def backends() -> dict[str, Component]:
    """Return every installed backend by name, sorted by name."""
    found: dict[str, Component] = {}
    for point in entry_points(group=BACKENDS_ENTRY_POINT_GROUP):
        if point.name in _KNOWN:
            found[point.name] = _known(point.name)
        else:
            found[point.name] = Component(point.value, Environment(point.name))
    for name in _KNOWN:  # a source checkout without metadata
        if name not in found:
            found[name] = _known(name)
    return dict(sorted(found.items()))


def _known(name: str) -> Component:
    factory, python, variables = _KNOWN[name]
    return Component(factory, Environment(name, python=tuple(python()), variables=variables()))


def mesher() -> Component:
    """Return the mesher: Gmsh, in its own environment."""
    return Component(GMSH_MESHER, Environment("gmsh", python=tuple(gmsh_environment_python())))
