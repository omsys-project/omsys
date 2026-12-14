"""The FEniCSx backend: heat conduction on dolfinx 0.10 (ADR 0029, ADR 0057).

FEniCSx runs only in the ``fenicsx`` environment, through the isolated runner.
Importing this package does not import FEniCSx, MPI or PETSc.
"""

from omsys.adapters.fenicsx.backend import (
    FENICSX_BACKEND,
    FenicsxBackend,
    fenicsx_environment_python,
    fenicsx_environment_variables,
)

__all__ = [
    "FENICSX_BACKEND",
    "FenicsxBackend",
    "fenicsx_environment_python",
    "fenicsx_environment_variables",
]
