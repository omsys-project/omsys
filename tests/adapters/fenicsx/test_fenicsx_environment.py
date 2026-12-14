"""The FEniCSx environment's MPI settings (ADR 0057)."""

import pytest

from omsys.adapters.fenicsx import fenicsx_environment_variables


def test_mpich_uses_ofi_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MPIR_CVAR_CH4_NETMOD", raising=False)
    assert fenicsx_environment_variables() == {"MPIR_CVAR_CH4_NETMOD": "ofi"}


def test_a_value_already_set_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MPIR_CVAR_CH4_NETMOD", "ucx")
    assert fenicsx_environment_variables() == {}
