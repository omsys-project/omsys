"""Internal implementation of the run steps.

Not part of the public surface: adapters must not import this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from omsys.model.errors import Issue
from omsys.model.generated import plain
from omsys.model.validation import mesh_dimension_issues
from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
    Backend,
    Diagnostics,
    Manifest,
    Mesh,
    NativeCase,
    Resources,
    Results,
    RunOutcome,
    SICase,
)
from omsys.pipeline.internal.limits import Limits, check_disk, check_resources


def resources_of(case: SICase) -> Resources:
    """Return the resources a case asks for."""
    hints = case.case.resources
    if hints is None:
        return Resources()
    return Resources(ranks=hints.ranks, gpu=hints.gpu)


def check_capabilities(manifest: Manifest, case: SICase) -> list[Issue]:
    """Check a case against a backend's manifest before anything runs (ADR 0008)."""
    if manifest.contract != CONTRACT_VERSION:
        return [
            Issue(
                "backend.contract_mismatch",
                "",
                f"backend {manifest.name!r} implements {manifest.contract!r}; "
                f"omsys needs {CONTRACT_VERSION!r}",
                expected=CONTRACT_VERSION,
                found=manifest.contract,
            )
        ]
    issues: list[Issue] = []
    analysis = case.analysis
    for name, block in case.case.physics.items():
        physics = block.root
        pointer = f"/physics/{name}"
        support = manifest.physics.get(physics.type)
        if support is None:
            issues.append(
                Issue(
                    "backend.unsupported_physics",
                    f"{pointer}/type",
                    f"backend {manifest.name!r} cannot solve {physics.type!r}",
                    found=physics.type,
                    alternatives=tuple(sorted(manifest.physics)),
                )
            )
            continue
        if analysis not in support.analyses:
            issues.append(
                Issue(
                    "backend.unsupported_analysis",
                    pointer,
                    f"backend {manifest.name!r} cannot run {physics.type!r} {analysis}",
                    found=analysis,
                    alternatives=tuple(support.analyses),
                )
            )
        for i, condition in enumerate(physics.boundary_conditions or []):
            kind = plain(condition).type
            if kind not in support.boundary_conditions:
                issues.append(
                    Issue(
                        "backend.unsupported_boundary_condition",
                        f"{pointer}/boundary_conditions/{i}/type",
                        f"backend {manifest.name!r} has no {kind!r} condition for {physics.type!r}",
                        found=kind,
                        alternatives=tuple(support.boundary_conditions),
                    )
                )
    resources = resources_of(case)
    if resources.ranks > 1 and not manifest.parallel:
        issues.append(
            Issue(
                "backend.unsupported_resources",
                "/resources/ranks",
                f"backend {manifest.name!r} runs on one MPI rank only",
                expected="1",
                found=str(resources.ranks),
            )
        )
    if resources.gpu and not manifest.gpu:
        issues.append(
            Issue(
                "backend.unsupported_resources",
                "/resources/gpu",
                f"backend {manifest.name!r} cannot use a GPU",
                expected="false",
                found="true",
            )
        )
    return issues


def check_mesh(manifest: Manifest, case: SICase, mesh: Mesh) -> list[Issue]:
    """Check that a backend can read a mesh, and that the case fits its dimension."""
    if mesh.format in manifest.mesh_formats:
        data = case.case.model_dump(mode="json", by_alias=True, exclude_unset=True)
        return mesh_dimension_issues(data, mesh.dimension)
    return [
        Issue(
            "backend.unsupported_mesh_format",
            "/mesh",
            f"backend {manifest.name!r} cannot read {mesh.format} meshes",
            found=mesh.format,
            alternatives=tuple(manifest.mesh_formats),
        )
    ]


@dataclass
class BackendRun:
    """What running the backend steps produced, step by step."""

    issues: list[Issue] = field(default_factory=list)
    native: NativeCase | None = None
    outcome: RunOutcome | None = None
    results: Results | None = None
    diagnostics: Diagnostics | None = None

    @property
    def ok(self) -> bool:
        """True when every step ran and no step reported an error."""
        return self.results is not None and self.ok_so_far

    @property
    def ok_so_far(self) -> bool:
        """True when no step has reported an error yet."""
        return not any(issue.severity == "error" for issue in self.issues)


@dataclass
class Preflight:
    """The checks made before anything runs: the manifest, the resources granted, issues."""

    manifest: Manifest
    resources: Resources
    issues: list[Issue]

    @property
    def ok(self) -> bool:
        """True when no check found an error."""
        return not any(issue.severity == "error" for issue in self.issues)


def preflight(
    backend: Backend,
    case: SICase,
    *,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
) -> Preflight:
    """Check a case against the limits, the backend's manifest and its ``validate``.

    Needs no mesh, so a run is refused before meshing (ADR 0008, ADR 0053).
    """
    resources = resources_of(case)
    issues: list[Issue] = []
    if limits is not None:
        resources, issues = check_resources(
            resources, limits, requested_wall_time=requested_wall_time
        )
    manifest = backend.capabilities()
    issues += check_capabilities(manifest, case)
    checked = Preflight(manifest, resources, issues)
    if checked.ok:
        checked.issues += backend.validate(case).issues
    return checked


def execute(
    backend: Backend,
    checked: Preflight,
    case: SICase,
    mesh: Mesh,
    directory: Path,
    limits: Limits | None,
    run: BackendRun,
    *,
    disk_root: Path | None = None,
) -> BackendRun:
    """Run ``translate``, ``run``, ``collect`` and ``diagnostics`` after the checks passed.

    With ``limits``, what was written under ``disk_root`` (by default ``directory``) is
    checked against the disk limit after each step that writes. The caller holds the
    job slot (ADR 0053).
    """
    manifest, resources = checked.manifest, checked.resources

    def over_disk() -> bool:
        if limits is not None:
            run.issues += check_disk(disk_root or directory, limits)
        return any(issue.severity == "error" for issue in run.issues)

    run.native = backend.translate(case, mesh, directory)
    if over_disk():
        return run
    run.outcome = backend.run(run.native, resources)
    run.diagnostics = backend.diagnostics(run.native, run.outcome)
    run.issues += run.diagnostics.issues
    if not run.outcome.succeeded:
        if any(issue.severity == "error" for issue in run.diagnostics.issues):
            return run
        run.issues.append(
            Issue(
                "backend.run_failed",
                "",
                f"{manifest.name} exited with status {run.outcome.exit_code}",
                found=str(run.outcome.exit_code),
                fix=f"read the log {run.outcome.log}" if run.outcome.log else None,
            )
        )
        return run
    if over_disk():
        return run
    run.results = backend.collect(run.native, run.outcome)
    over_disk()
    return run
