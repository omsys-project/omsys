"""What a run in time keeps for a later one to go on from, and how that one reads it (ADR 0134).

A checkpoint is a NumPy archive with the time, the digest of the mesh file, and each field at
the nodes in the order of that file. So it does not depend on how the mesh is divided over the
MPI ranks.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from omsys.adapters.native.outputs import CaseIssue
from omsys.model.errors import Issue
from omsys.pipeline.interfaces import CHECKPOINT_FILE, Checkpoint

RESUME = "resume.npz"
"""The checkpoint a run starts from, in its native case."""


class Checkpoints:
    """Keeps some fields at the times the case chooses, and starts from those of another run."""

    def __init__(self, solver: Any, fields: Mapping[str, Any]) -> None:
        """Keep ``fields``, which hold all that the next time step needs."""
        self.solver, self.fields = solver, fields
        settings = solver.problem.time
        self.resumed: float | None = settings.resume
        self.due = [
            t for t in settings.checkpoints or [] if self.resumed is None or t > self.resumed
        ]
        self.near = 1e-6 * settings.step
        self.before: Path | None = None
        self.mesh = ""
        if solver.comm.rank == 0 and (self.due or self.resumed is not None):
            content = (solver.directory / solver.problem.mesh).read_bytes()
            self.mesh = hashlib.sha256(content).hexdigest()

    def resume(self) -> None:
        """Give the fields the values of the checkpoint the run starts from."""
        comm = self.solver.comm
        found: Any = None
        if comm.rank == 0:
            with np.load(self.solver.directory / RESUME, allow_pickle=False) as kept:
                same = str(kept["mesh"]) == self.mesh and set(kept["names"]) == set(self.fields)
                found = {name: kept[f"field_{name}"] for name in self.fields} if same else None
        found = comm.bcast(found, root=0)
        if found is None:
            raise CaseIssue(
                Issue(
                    "backend.checkpoint_mismatch",
                    "",
                    "the checkpoint was kept on another mesh, or for another problem",
                    fix="continue the run with the case and the mesh it had",
                )
            )
        geometry = self.solver.mesh.geometry
        for name, field in self.fields.items():
            space = field.function_space
            values = field.x.array.reshape(-1, space.dofmap.index_map_bs)
            nodes = found[name][geometry.input_global_indices]
            values[space.dofmap.list.ravel()] = nodes[geometry.dofmap.ravel()]

    def keep(self, t: float) -> None:
        """Keep the fields when a checkpoint is due at the time ``t``, in place of the last."""
        if not self.due or t < self.due[0] - self.near:
            return
        self.due = [later for later in self.due if later > t + self.near]
        whole = {name: self._gathered(field) for name, field in self.fields.items()}
        if self.solver.comm.rank != 0:
            return
        directory: Path = self.solver.directory
        folder = directory / "checkpoint"
        folder.mkdir(exist_ok=True)
        file = folder / f"at-{t:.12g}-s.npz"
        arrays: dict[str, Any] = {f"field_{name}": values for name, values in whole.items()}
        np.savez(file, time=t, mesh=self.mesh, names=list(self.fields), **arrays)
        listed = directory / f"{CHECKPOINT_FILE}.tmp"
        listed.write_text(
            Checkpoint(time=t, file=file.relative_to(directory)).to_json(), encoding="utf-8"
        )
        os.replace(listed, directory / CHECKPOINT_FILE)  # a run stopped here still has a whole one
        if self.before is not None and self.before != file:
            self.before.unlink()
        self.before = file

    def _gathered(self, field: Any) -> np.ndarray | None:
        """Return a field at every node of the mesh file, on the first rank."""
        geometry, space = self.solver.mesh.geometry, field.function_space
        values = field.x.array.reshape(-1, space.dofmap.index_map_bs)
        nodes = np.zeros((geometry.x.shape[0], values.shape[1]))
        nodes[geometry.dofmap.ravel()] = values[space.dofmap.list.ravel()]
        local = geometry.index_map().size_local
        parts = self.solver.comm.gather(
            (geometry.input_global_indices[:local], nodes[:local]), root=0
        )
        if parts is None:
            return None
        whole = np.zeros((geometry.index_map().size_global, values.shape[1]))
        for where, part in parts:
            whole[where] = part
        return whole
