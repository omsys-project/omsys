"""The MFEM backend: steady heat conduction and static linear elasticity (ADR 0026, ADR 0070).

MFEM runs only in the ``mfem`` environment, through PyMFEM, on one process.
Importing this package does not import MFEM.
"""

from omsys.adapters.mfem.backend import (
    MFEM_BACKEND,
    MfemBackend,
    mfem_environment_python,
    mfem_environment_variables,
)

__all__ = [
    "MFEM_BACKEND",
    "MfemBackend",
    "mfem_environment_python",
    "mfem_environment_variables",
]
