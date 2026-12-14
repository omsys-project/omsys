"""Internal implementation of the run steps.

Not part of the public surface: adapters must not import this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from omsys.model.errors import Issue
from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
    Analysis,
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
from omsys.pipeline.internal.limits import (
    Limits,
    TooManyJobs,
    check_disk,
    check_resources,
    job_slot,
)


def analysis_of(case: SICase) -> Analysis:
    """Return whether the case asks for a steady or a transient run (ADR 0055)."""
    solver = case.case.solver
    return "transient" if solver is not None and solver.time is not None else "steady"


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
    analysis = analysis_of(case)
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
            kind = condition.root.type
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


def check_mesh(manifest: Manifest, mesh: Mesh) -> list[Issue]:
    """Check that a backend can read a mesh before it is translated."""
    if mesh.format in manifest.mesh_formats:
        return []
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


def run_backend(
    backend: Backend,
    case: SICase,
    mesh: Mesh,
    directory: Path,
    *,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
    jobs_directory: Path | None = None,
) -> BackendRun:
    """Run the six backend steps in order, stopping at the first that fails.

    With ``limits``, the run is refused before anything runs if it asks for more
    than the limits allow, holds a job slot while it runs, and is stopped when it
    writes more than the disk limit (ADR 0028, ADR 0053).
    """
    checked = preflight(backend, case, limits=limits, requested_wall_time=requested_wall_time)
    run = BackendRun(issues=list(checked.issues))
    if not checked.ok:
        return run
    run.issues += check_mesh(checked.manifest, mesh)
    if not run.ok_so_far:
        return run
    if limits is None:
        return execute(backend, checked, case, mesh, directory, None, run)
    try:
        with job_slot(limits, jobs_directory):
            return execute(backend, checked, case, mesh, directory, limits, run)
    except TooManyJobs as err:
        run.issues.append(err.issue)
        return run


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
) -> BackendRun:
    """Run ``translate``, ``run``, ``collect`` and ``diagnostics`` after the checks passed.

    The caller holds the job slot when ``limits`` are given.
    """
    return _execute(
        backend, checked.manifest, case, mesh, directory, checked.resources, limits, run
    )


def _execute(
    backend: Backend,
    manifest: Manifest,
    case: SICase,
    mesh: Mesh,
    directory: Path,
    resources: Resources,
    limits: Limits | None,
    run: BackendRun,
) -> BackendRun:
    def over_disk() -> bool:
        if limits is not None:
            run.issues += check_disk(directory, limits)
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
