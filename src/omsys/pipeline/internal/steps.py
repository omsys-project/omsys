"""Internal implementation of the run steps.

Not part of the public surface: adapters must not import this module.
"""

from __future__ import annotations

import platform
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from omsys.model.catalog import CATALOG_KEY, catalog_entries
from omsys.model.errors import Issue
from omsys.model.generated import plain
from omsys.model.pointers import escape
from omsys.model.validation import (
    SOLIDS,
    conflicting_condition_issues,
    mesh_dimension_issues,
    replaced_by,
)
from omsys.pipeline.interfaces import (
    CONTRACT_VERSION,
    Backend,
    CouplingPart,
    CouplingSupport,
    Diagnostics,
    Manifest,
    Mesh,
    NativeCase,
    PhysicsSupport,
    Resources,
    Results,
    RunOutcome,
    SICase,
    SISystem,
)
from omsys.pipeline.internal.boundaries import (
    inner_boundary_issues,
    joined_block_issues,
    uncovered_boundary_issues,
)
from omsys.pipeline.internal.limits import Limits, check_disk, check_resources
from omsys.pipeline.internal.supports import support_issues


def resources_of(case: SICase | SISystem) -> Resources:
    """Return the resources a case asks for."""
    if isinstance(case, SISystem):
        return Resources()
    hints = case.case.resources
    if hints is None:
        return Resources()
    return Resources(ranks=hints.ranks, gpu=hints.gpu)


def _translated() -> bool:
    """Return whether this process runs translated by Rosetta."""
    try:
        found = subprocess.run(
            ["sysctl", "-n", "sysctl.proc_translated"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return found.stdout.strip() == "1"


def current_platform() -> str:
    """Return this machine's platform as conda names it, such as ``linux-64``."""
    system = {"linux": "linux", "darwin": "osx", "win32": "win"}.get(sys.platform, sys.platform)
    machine = platform.machine().lower()
    if system == "osx" and machine == "x86_64" and _translated():
        machine = "arm64"  # an x86_64 Python under Rosetta on Apple silicon
    arch = {"x86_64": "64", "amd64": "64", "arm64": "arm64", "aarch64": "aarch64"}
    if system == "linux" and machine == "arm64":
        machine = "aarch64"
    return f"{system}-{arch.get(machine, machine)}"


def check_capabilities(manifest: Manifest, case: SICase | SISystem) -> list[Issue]:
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
    here = current_platform()
    if here not in manifest.platforms:
        issues.append(
            Issue(
                "backend.unsupported_platform",
                "",
                f"backend {manifest.name!r} does not run on {here}",
                found=here,
                alternatives=tuple(manifest.platforms),
            )
        )
    kind = "dynamic_system" if isinstance(case, SISystem) else "field"
    if kind not in manifest.kinds:
        issues.append(
            Issue(
                "backend.unsupported_kind",
                "/problem/kind",
                f"backend {manifest.name!r} does not solve problems of the kind {kind!r}",
                found=kind,
                alternatives=tuple(manifest.kinds),
            )
        )
        return issues
    if isinstance(case, SISystem):
        return issues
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
        if case.coupling is not None:
            issues += _coupling_issues(manifest.name, support.coupling, case.coupling)
        if case.monolithic and not support.monolithic:
            found = next(iter(case.case.coupling or {}))
            issues.append(
                Issue(
                    "backend.unsupported_coupling",
                    f"/coupling/{escape(plain(found))}/strategy",
                    f"backend {manifest.name!r} cannot solve two {physics.type!r} blocks as one "
                    "system",
                    found="monolithic",
                )
            )
        issues += _time_stepping_issues(manifest.name, case, support)
        character = case.character(plain(name))
        if analysis not in support.analyses:
            character = None  # one problem, reported once
            issues.append(
                Issue(
                    "backend.unsupported_analysis",
                    pointer,
                    f"backend {manifest.name!r} cannot run {physics.type!r} {analysis}",
                    found=analysis,
                    alternatives=tuple(support.analyses),
                )
            )
        if character is not None:
            for key, supported in (
                ("linearity", manifest.characters.linearity),
                ("type", manifest.characters.types),
            ):
                if character[key] not in supported:
                    issues.append(
                        Issue(
                            "backend.unsupported_character",
                            pointer,
                            f"backend {manifest.name!r} cannot solve {character[key]} "
                            f"problems, and {analysis} {physics.type!r} is one",
                            found=character[key],
                            alternatives=tuple(supported),
                        )
                    )
        domains = case.domains(plain(name))
        if len(domains) > 1 and not support.several_domains:
            issues.append(
                Issue(
                    "backend.unsupported_domains",
                    f"{pointer}/materials",
                    f"backend {manifest.name!r} solves {physics.type!r} on one domain only",
                    expected="1",
                    found=str(len(domains)),
                )
            )
        elif physics.type in SOLIDS and len(set(domains.values())) > 1:
            issues.append(
                Issue(
                    "backend.stress_smoothed",
                    f"{pointer}/materials",
                    f"the stress of {plain(name)!r} jumps where its materials meet, and its values "
                    "at the nodes there are averages of both sides",
                )
            )
        for material in dict.fromkeys(domains.values()):
            issues += _property_issues(manifest, case, physics.type, material)
        for feature in catalog_entries()[physics.type][CATALOG_KEY].get("features", []):
            used = getattr(physics, feature["input"], None) is not None
            if used and feature["name"] not in support.features:
                issues.append(
                    Issue(
                        "backend.unsupported_feature",
                        f"{pointer}/{feature['input']}",
                        f"backend {manifest.name!r} has no {feature['name']} for {physics.type!r}",
                        found=feature["name"],
                        alternatives=tuple(support.features),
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


def _time_stepping_issues(backend: str, case: SICase, support: PhysicsSupport) -> list[Issue]:
    """Report output times and adaptive steps that a backend does not offer (ADR 0120).

    No coupled run has them: its solvers meet at every step, which is the same for both.
    """
    time = case.case.solver.time if case.case.solver else None
    offered = support.time_stepping if case.coupling is None else []
    issues = [
        Issue(
            "backend.unsupported_time_stepping",
            f"/solver/time/{option}",
            f"backend {backend!r} cannot take `{option}` from `solver.time`"
            + (" in a coupled run" if case.coupling is not None else ""),
            found=option,
            fix=f"remove `{option}`",
        )
        for option in ("output", "adaptive", "checkpoints")
        if time is not None and getattr(time, option) is not None and option not in offered
    ]
    if not issues and time is not None and None not in (time.adaptive, time.checkpoints):
        issues.append(
            Issue(
                "backend.unsupported_time_stepping",
                "/solver/time/checkpoints",
                "a run whose steps adapt keeps no checkpoints",
                found="checkpoints",
                fix="remove `checkpoints`, or `adaptive`",
            )
        )
    return issues


def _property_issues(manifest: Manifest, case: SICase, physics: str, material: str) -> list[Issue]:
    """Refuse a material property that depends on what the backend does not take (ADR 0110)."""
    taken = manifest.physics[physics].properties
    issues = []
    for prop in catalog_entries()[physics][CATALOG_KEY]["material_properties"]:
        form = case.property_form(material, prop["name"])
        pointer = f"/materials/{escape(material)}/{escape(prop['name'])}"
        if form not in taken:
            why = f"backend {manifest.name!r} takes no {prop['name']} that depends on the {form}"
        elif form == "temperature" and case.coupling is not None:
            why = "a coupled run takes no property that depends on the temperature"
        else:
            continue
        issues.append(
            Issue(
                "backend.unsupported_property",
                pointer,
                why,
                found=form,
                alternatives=tuple(taken),
            )
        )
    return issues


def _moving(part: CouplingPart | None) -> str | None:
    """Return the boundary that the other block of a coupled run moves, if it does."""
    return part.interface if part is not None and "displacement" in part.takes else None


def _own_condition_issues(
    data: dict[str, Any], part: CouplingPart | None, mesh: Mesh
) -> list[Issue]:
    """Refuse a condition on the interface under another name of the same boundary."""
    if part is None or part.interface not in mesh.regions:
        return []
    (block,) = data["physics"].values()
    interface = mesh.regions[part.interface]
    return [
        Issue(
            "coupling.condition_on_interface",
            f"/physics/{escape(part.participant)}/boundary_conditions/{n}",
            f"{condition['boundary']!r} is the interface {part.interface!r} by another name, "
            f"where the coupling gives {part.participant!r} its condition",
            found=condition["type"],
            fix="remove the condition",
        )
        for n, condition in enumerate(block.get("boundary_conditions", []))
        if part.takes
        and replaced_by(part.takes, condition["type"])
        and mesh.regions.get(condition["boundary"]) == interface
    ]


def _coupling_issues(name: str, support: CouplingSupport | None, part: CouplingPart) -> list[Issue]:
    """Check that a backend can play its block's part in the coupling (ADR 0091)."""
    if support is None:
        return [
            Issue(
                "backend.unsupported_coupling",
                part.pointer,
                f"backend {name!r} cannot solve {part.participant!r} in a coupled run",
            )
        ]
    return [
        Issue(
            "backend.unsupported_coupling",
            part.pointer,
            f"backend {name!r} cannot {verb} {field} on the interface, as the coupling asks "
            f"of {part.participant!r}",
            found=field,
            alternatives=tuple(able),
        )
        for verb, asked, able in (
            ("take", part.takes, support.takes),
            ("give", part.gives, support.gives),
        )
        for field in asked
        if field not in able
    ]


def check_mesh(manifest: Manifest, case: SICase, mesh: Mesh) -> list[Issue]:
    """Check that a backend can read a mesh, and that the case fits its dimension and regions.

    Two names may be one boundary, which only the mesh tells, so conflicting conditions
    are looked for again by tag. The mesh also tells whether the supports of an elastic
    body hold it against every rigid motion (ADR 0082), and whether every boundary of a
    flow has a condition (ADR 0084).
    """
    if mesh.format in manifest.mesh_formats:
        data = case.case.model_dump(mode="json", by_alias=True, exclude_unset=True)
        return (
            mesh_dimension_issues(data, mesh.dimension)
            + conflicting_condition_issues(
                data, lambda name: mesh.regions[name].tag if name in mesh.regions else name
            )
            + support_issues(data, mesh)
            + uncovered_boundary_issues(data, mesh, _moving(case.coupling))
            + inner_boundary_issues(data, mesh)
            + joined_block_issues(data, mesh)
            + _own_condition_issues(data, case.coupling, mesh)
        )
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


@dataclass(frozen=True)
class Alternatives:
    """The other installed backends, asked for their manifests only after a refusal."""

    chosen: str
    """The chosen backend, by the name it was selected with (``--backend``)."""
    manifests: Callable[[float | None], Mapping[str, Manifest]]
    """Returns the other backends' manifests by name; its argument is the deadline as a
    ``time.monotonic()`` value, or None. A backend that cannot describe itself is left out."""


def capable_backends(manifests: Mapping[str, Manifest], case: SICase | SISystem) -> list[str]:
    """Return the names of the backends whose manifest accepts the case, sorted."""
    return sorted(
        name
        for name, manifest in manifests.items()
        if not any(issue.severity == "error" for issue in check_capabilities(manifest, case))
    )


def cannot_run(name: str, capable: list[str]) -> Issue:
    """Return the issue that sums up a refusal and names the backends that can run the case."""
    if capable:
        listed = ", ".join(capable)
        return Issue(
            "backend.cannot_run",
            "",
            f"backend {name!r} cannot run this case; installed backends that can: {listed}",
            found=name,
            alternatives=tuple(capable),
            fix=f"choose the backend `{capable[0]}`",
        )
    return Issue(
        "backend.cannot_run",
        "",
        f"backend {name!r} cannot run this case, and no other installed backend can",
        found=name,
        fix="change what the other issues name, or install a backend that supports it",
    )


def preflight(
    backend: Backend,
    case: SICase | SISystem,
    *,
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
    alternatives: Alternatives | None = None,
    deadline: float | None = None,
) -> Preflight:
    """Check a case against the limits, the backend's manifest and its ``validate``.

    Needs no mesh, so a run is refused before meshing (ADR 0008, ADR 0053). When the
    manifest refuses the case, the refusal names the ``alternatives`` that accept it
    (``backend.cannot_run``, ADR 0068), asked before ``deadline``.
    """
    resources = resources_of(case)
    issues: list[Issue] = []
    if limits is not None:
        resources, issues = check_resources(
            resources,
            limits,
            requested_wall_time=requested_wall_time,
            solvers=1 if isinstance(case, SISystem) or case.coupling is None else 2,
        )
    manifest = backend.capabilities()
    refused = check_capabilities(manifest, case)
    issues += refused
    if alternatives is not None and any(issue.severity == "error" for issue in refused):
        capable = capable_backends(alternatives.manifests(deadline), case)
        issues.append(cannot_run(alternatives.chosen, capable))
    checked = Preflight(manifest, resources, issues)
    if checked.ok and isinstance(case, SICase):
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
    if over_disk() or resources.count_only:  # a dry run writes no results (ADR 0078)
        return run
    run.results = backend.collect(run.native, run.outcome)
    over_disk()
    return run
