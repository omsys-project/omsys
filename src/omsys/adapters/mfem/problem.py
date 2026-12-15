"""The native case of the MFEM backend: ``problem.json`` (ADR 0070).

The shared problem (``omsys.adapters.native.problem``); the solver reads it, and no
source code is generated.
"""

from __future__ import annotations

from typing import Literal

from omsys.adapters.native.problem import PhysicsProblem


class MfemProblem(PhysicsProblem):
    """The problem as the MFEM solver reads it."""

    format: Literal["omsys-mfem/v1"] = "omsys-mfem/v1"
