"""The OpenFOAM backend: steady, laminar, incompressible flow in 2D (ADR 0084).

OpenFOAM runs only in its official container image. The adapter's Python runs outside
it, in the ``openfoam`` environment. Importing this package needs neither.
"""

from omsys.adapters.openfoam.backend import (
    OPENFOAM_BACKEND,
    OpenfoamBackend,
    openfoam_environment_python,
    openfoam_environment_variables,
)

__all__ = [
    "OPENFOAM_BACKEND",
    "OpenfoamBackend",
    "openfoam_environment_python",
    "openfoam_environment_variables",
]
