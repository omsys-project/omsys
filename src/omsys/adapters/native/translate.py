"""Translating the SI case into the shared native problem, and the checks that need no engine.

Every adapter whose solver reads ``PhysicsProblem`` uses these (ADR 0057, ADR 0069,
ADR 0070).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Literal

from omsys.model.errors import Issue
from omsys.model.generated import plain
from omsys.model.generated.omsys_v0_1 import (
    DisplacementCondition,
    HeatTransfer,
    Hyperelasticity,
    LinearElasticity,
    Material,
    Plasticity,
    PropertyTable,
    WeakForm,
)
from omsys.model.pointers import escape, tokens
from omsys.model.shapes import shape_dimension
from omsys.pipeline.interfaces import Mesh, SICase

from .problem import (
    AdaptiveSettings,
    Axis,
    Condition,
    Domain,
    ElasticCondition,
    Elasticity,
    FormCondition,
    FormIntegral,
    HeatBlock,
    LinearSolverSettings,
    NewtonSettings,
    PhysicsProblem,
    Property,
    Table,
    TimeSettings,
    Value,
    WeakProblem,
    sliding,
)

Preconditioner = Literal["none", "jacobi", "ilu", "amg"]
Scheme = Literal["implicit_euler", "bdf2", "crank_nicolson"]


# --- checks ---------------------------------------------------------------------------------


def physics_issues(case: SICase) -> list[Issue]:
    """Report what a linear solver of the native problem cannot use or determine.

    Nonlinear settings go unused; a body free to move, or a steady temperature fixed
    nowhere, has no unique solution.
    """
    issues: list[Issue] = []
    solver = case.case.solver
    nonlinear = any(_nonlinear(case, plain(name)) for name in case.case.physics)
    if solver is not None and solver.nonlinear is not None and not nonlinear:
        issues.append(
            Issue(
                "backend.setting_not_used",
                "/solver/nonlinear",
                "the problem is linear, so the nonlinear solver settings are not used",
                fix="remove `solver.nonlinear`",
            )
        )
    for name, block in case.case.physics.items():
        physics = block.root
        if isinstance(physics, LinearElasticity | Hyperelasticity | Plasticity):
            # in time, inertia holds a linear elastic body (ADR 0119)
            if case.analysis == "steady" or isinstance(physics, Plasticity):
                issues += _elasticity_issues(plain(name), physics, known_dimension(case))
            continue
        if not isinstance(physics, HeatTransfer):
            continue  # no native problem: refused by the manifest check
        together = [b.root for b in case.case.physics.values()] if case.monolithic else [physics]
        types = {plain(e).type for p in together for e in p.boundary_conditions or []}
        if case.analysis == "steady" and not types & {"temperature", "convection"}:
            issues.append(
                Issue(
                    "backend.not_well_posed",
                    f"/physics/{plain(name)}/boundary_conditions",
                    "a steady run needs a temperature or convection condition on some "
                    "boundary; with heat flux conditions only, the temperature is not "
                    "determined",
                    fix="add a temperature or convection condition, or run transient",
                )
            )
    return issues


def known_dimension(case: SICase) -> int | None:
    """Return the mesh's dimension when the geometry fixes it before meshing."""
    geometry = case.case.geometry
    return shape_dimension(geometry.model_dump(exclude_none=True)) if geometry else None


def _elasticity_issues(
    name: str, physics: LinearElasticity | Hyperelasticity | Plasticity, dimension: int | None
) -> list[Issue]:
    """Report an axis along which no displacement is prescribed: the body would slide.

    ``z`` is checked here only when the geometry is known to be three-dimensional;
    otherwise the core checks it on the mesh, as it does rigid rotations (ADR 0082), and
    the solver once it has read the mesh (``unheld_axes``).
    """
    if any(plain(entry).type == "symmetry" for entry in physics.boundary_conditions or []):
        return []  # which way a plane faces shows on the mesh only, where the core looks
    axes = ("x", "y", "z") if dimension == 3 else ("x", "y")
    held = {
        axis
        for entry in physics.boundary_conditions or []
        if isinstance(condition := plain(entry), DisplacementCondition)
        for axis in axes
        if getattr(condition, axis) is not None
    }
    free = [axis for axis in axes if axis not in held]
    return [sliding(f"/physics/{name}/boundary_conditions", free)] if free else []


def unheld_axes(problem: PhysicsProblem) -> Issue | None:
    """Return the issue of an elastic body free along an axis of its mesh, if it is."""
    assert problem.elasticity is not None
    if problem.time is not None and problem.elasticity.model == "linear":
        return None  # its inertia holds it (ADR 0119)
    if any(condition.type == "symmetry" for condition in problem.elasticity.conditions):
        return None  # the core has checked which way each plane faces (ADR 0118)
    held = {
        axis
        for condition in problem.elasticity.conditions
        if condition.type == "displacement"
        for axis in condition.components
    }
    free = [axis for axis in ("x", "y", "z")[: problem.dimension] if axis not in held]
    return sliding(f"{problem.physics}/boundary_conditions", free) if free else None


# --- translation ----------------------------------------------------------------------------


def value(case: SICase, pointer: str, given: Any) -> Value | None:
    """Return a value in SI, or the expression entry for its pointer."""
    if given is None:
        return None
    if pointer in case.expressions:
        return case.expressions[pointer]
    return float(plain(given))


def vector_components(case: SICase, pointer: str, vector: Any) -> dict[Axis, Value]:
    """Return the components a vector gives, by axis, in SI."""
    found: dict[Axis, Value] = {}
    for axis in ("x", "y", "z"):
        component = value(case, f"{pointer}/{axis}", getattr(vector, axis, None))
        if component is not None:
            found[axis] = component
    return found


def problem_fields(
    case: SICase, mesh: Mesh, default_preconditioner: Preconditioner
) -> dict[str, Any]:
    """Return the fields of ``PhysicsProblem`` for the case's physics on ``mesh``.

    That is one block, or two ``heat_transfer`` blocks to solve as one system (ADR 0124).

    ``default_preconditioner`` is the backend's choice for an iterative method when
    the case names none.
    """
    blocks = {plain(name): block for name, block in case.case.physics.items()}
    name, block = next(iter(blocks.items()))
    physics = block.root
    base = f"/physics/{name}"
    if not isinstance(
        physics, HeatTransfer | LinearElasticity | Hyperelasticity | Plasticity | WeakForm
    ):
        raise TypeError(f"no native problem for {physics.type!r}")
    fields: dict[str, Any] = {
        "mesh": "mesh.msh",
        "dimension": mesh.dimension,
        "physics": base,
        "domains": [
            Domain(
                region=region,
                tag=mesh.regions[region].tag,
                material=f"/materials/{escape(material)}",
                properties=properties(case, material, _names(physics)) if material else {},
            )
            for one in blocks
            for region, material in case.domains(one).items()
        ],
        "linear": linear_settings(case, default_preconditioner),
    }
    if isinstance(physics, WeakForm):
        return fields | {
            "weak": _weak(case, base, physics, mesh),
            "nonlinear": newton_settings(case, name),
        }
    if isinstance(physics, Hyperelasticity | Plasticity):
        return fields | {
            "elasticity": Elasticity(
                model="neo_hookean" if isinstance(physics, Hyperelasticity) else "von_mises",
                plane=plain(physics.plane),
                body_force=vector_components(case, f"{base}/body_force", physics.body_force),
                conditions=_elastic_conditions(case, base, physics, mesh),
            ),
            "nonlinear": newton_settings(case, name),
            "time": time_settings(case),
        }
    if isinstance(physics, LinearElasticity):
        return fields | {
            "elasticity": _elasticity(case, base, physics, mesh),
            "time": time_settings(case, "crank_nicolson"),
        }
    heat = [
        _heat(case, f"/physics/{n}", b.root, mesh)
        for n, b in blocks.items()
        if isinstance(b.root, HeatTransfer)
    ]
    return fields | {
        "nonlinear": newton_settings(case, *blocks),
        "blocks": [found for found, _ in heat],
        "conditions": [condition for _, conditions in heat for condition in conditions],
        "time": time_settings(case),
    }


def _weak(case: SICase, base: str, physics: WeakForm, mesh: Mesh) -> WeakProblem:
    """Translate a ``weak_form`` block (ADR 0129)."""

    def placed(pointer: str, region: str) -> dict[str, Any]:
        return {"pointer": pointer, "region": region, "tag": mesh.regions[region].tag}

    conditions = []
    for i, entry in enumerate(physics.boundary_conditions or []):
        condition, pointer = entry.root, f"{base}/boundary_conditions/{i}"
        given = value(case, f"{pointer}/value", condition.value)
        assert given is not None
        conditions.append(FormCondition(value=given, **placed(pointer, plain(condition.boundary))))
    return WeakProblem(
        coefficients={plain(k): float(plain(v)) for k, v in (physics.coefficients or {}).items()},
        integrals=[
            FormIntegral(
                boundary=plain(integral.over) != plain(physics.region),
                integrand=integral.integrand,
                **placed(f"{base}/integrals/{i}", plain(integral.over)),
            )
            for i, integral in enumerate(physics.integrals)
        ],
        initial_guess=value(case, f"{base}/initial_guess", physics.initial_guess),
        conditions=conditions,
    )


def _names(
    physics: HeatTransfer | LinearElasticity | Hyperelasticity | Plasticity | WeakForm,
) -> tuple[str, ...]:
    """Return the material properties the physics uses, as the case states it."""
    if isinstance(physics, WeakForm):
        return ()
    if isinstance(physics, HeatTransfer):
        return ("conductivity", "density", "specific_heat")
    elastic = ("youngs_modulus", "poisson_ratio")
    if isinstance(physics, Hyperelasticity):
        return elastic
    if isinstance(physics, Plasticity):
        return (*elastic, "yield_strength", "hardening_modulus")
    expands = ("thermal_expansion",) if physics.temperature is not None else ()
    return (*elastic, "density", *expands)


def properties(case: SICase, name: str, wanted: Sequence[str]) -> dict[str, Property]:
    """Return those of the ``wanted`` properties that a material gives, in SI."""
    given = (case.case.materials or {})[name]
    if not isinstance(given, Material):  # material files are read before any backend runs
        raise TypeError(f"material {name!r} was not read from its file (ADR 0064)")
    material = {plain(k): plain(v) for k, v in given.root.items()}
    found = {prop: property_value(case, name, material, prop) for prop in wanted}
    return {prop: value for prop, value in found.items() if value is not None}


def _heat(
    case: SICase, base: str, physics: HeatTransfer, mesh: Mesh
) -> tuple[HeatBlock, list[Condition]]:
    """Translate a ``heat_transfer`` block and its conditions (ADR 0047)."""
    conditions = []
    for i, entry in enumerate(physics.boundary_conditions or []):
        condition = entry.root
        pointer = f"{base}/boundary_conditions/{i}"
        boundary = plain(condition.boundary)
        conditions.append(
            Condition(
                pointer=pointer,
                region=boundary,
                tag=mesh.regions[boundary].tag,
                type=condition.type,
                value=value(case, f"{pointer}/value", getattr(condition, "value", None)),
                coefficient=(
                    float(plain(condition.coefficient)) if condition.type == "convection" else None
                ),
                ambient=value(case, f"{pointer}/ambient", getattr(condition, "ambient", None)),
            )
        )
    block = HeatBlock(
        physics=base,
        tags=[mesh.regions[region].tag for region in case.domains(tokens(base)[-1])],
        source=value(case, f"{base}/source", physics.source),
        initial_temperature=value(case, f"{base}/initial_temperature", physics.initial_temperature),
    )
    return block, conditions


def property_value(case: SICase, name: str, material: dict[str, Any], prop: str) -> Property | None:
    """Return a material property in SI, in the form the case gives it (ADR 0110)."""
    given = plain(material.get(prop))
    if given is None:
        return None
    if isinstance(given, PropertyTable):
        rows = [[float(plain(cell)) for cell in row.root] for row in given.table]
        return Table(temperatures=[r[0] for r in rows], values=[r[1] for r in rows])
    return value(case, f"/materials/{escape(name)}/{escape(prop)}", given)


def _nonlinear(case: SICase, block: str) -> bool:
    """Return whether a physics block needs Newton's iteration, as its character says."""
    character = case.character(block)
    return character is not None and character["linearity"] == "nonlinear"


def newton_settings(case: SICase, *blocks: str) -> NewtonSettings | None:
    """Return when Newton's iteration stops; None when every block is linear."""
    if not any(_nonlinear(case, block) for block in blocks):
        return None
    given = case.case.solver.nonlinear if case.case.solver else None
    asked = given.model_dump(exclude_none=True) if given is not None else {}
    return NewtonSettings.model_validate(asked)


def time_settings(case: SICase, default: Scheme = "implicit_euler") -> TimeSettings | None:
    """Return the time stepping, with who chose the scheme; None for a steady run."""
    solver = case.case.solver
    if solver is None or solver.time is None:
        return None
    t = solver.time
    # The schema's default fills `scheme` too: only one the case wrote is the case's.
    scheme: Scheme | None = None
    if "scheme" in t.model_fields_set:
        scheme = plain(t.scheme)
    scheme_by: Literal["case", "default", "character", "retry"] = "case"
    if scheme is None and case.choices is not None and case.choices.time_scheme:
        scheme, scheme_by = case.choices.time_scheme, case.choices.chosen_by
    elif scheme is None:
        scheme, scheme_by = default, "default"
    start = float(plain(t.start)) if t.start is not None else 0.0
    end = float(plain(t.end))
    adaptive = None
    if t.adaptive is not None:
        given = t.adaptive
        adaptive = AdaptiveSettings(
            tolerance=float(plain(given.tolerance)),
            min_step=float(plain(given.min_step or 1e-6 * (end - start))),
            max_step=float(plain(given.max_step or end - start)),
        )
    return TimeSettings(
        start=start,
        end=end,
        step=float(plain(t.step)),
        scheme=scheme,
        chosen_by=scheme_by,
        written=None if t.output is None else written_times(t.output, start, end),
        checkpoints=(
            None if t.checkpoints is None else written_times(t.checkpoints, start, end)[1:]
        ),
        resume=None if case.continued is None else case.continued.time,
        adaptive=adaptive,
    )


def written_times(output: Any, start: float, end: float) -> list[float]:
    """Return when to write: at the start, when the case asks for it, and at the end."""
    if output.every is not None:
        every = float(plain(output.every))
        asked = [start + n * every for n in range(1, math.ceil((end - start) / every))]
    else:
        asked = [float(plain(at)) for at in output.times]
    near = 1e-9 * (end - start)
    return [start, *(at for at in asked if start + near < at < end - near), end]


def _elastic_conditions(
    case: SICase, base: str, physics: LinearElasticity | Hyperelasticity | Plasticity, mesh: Mesh
) -> list[ElasticCondition]:
    """Translate the boundary conditions of an elastic body."""
    conditions = []
    for i, entry in enumerate(physics.boundary_conditions or []):
        condition = plain(entry)
        pointer = f"{base}/boundary_conditions/{i}"
        boundary = plain(condition.boundary)
        common = {"pointer": pointer, "region": boundary, "tag": mesh.regions[boundary].tag}
        if isinstance(condition, DisplacementCondition):
            components = vector_components(case, pointer, condition)
            conditions.append(
                ElasticCondition(type="displacement", components=components, **common)
            )
        elif condition.type == "symmetry":
            conditions.append(ElasticCondition(type="symmetry", **common))
        elif condition.type == "traction":
            components = vector_components(case, f"{pointer}/value", condition.value)
            conditions.append(ElasticCondition(type="traction", components=components, **common))
        else:
            pressure = value(case, f"{pointer}/value", condition.value)
            conditions.append(ElasticCondition(type="pressure", pressure=pressure, **common))
    return conditions


def _elasticity(case: SICase, base: str, physics: LinearElasticity, mesh: Mesh) -> Elasticity:
    """Translate a ``linear_elasticity`` block (ADR 0066)."""
    return Elasticity(
        plane=plain(physics.plane),
        body_force=vector_components(case, f"{base}/body_force", physics.body_force),
        initial_displacement=vector_components(
            case, f"{base}/initial_displacement", physics.initial_displacement
        ),
        initial_velocity=vector_components(
            case, f"{base}/initial_velocity", physics.initial_velocity
        ),
        **_thermal(case, base, physics),
        conditions=_elastic_conditions(case, base, physics, mesh),
    )


def _thermal(case: SICase, base: str, physics: LinearElasticity) -> dict[str, Any]:
    """Translate the temperature that makes an elastic body expand (ADR 0108)."""
    if physics.temperature is None:
        return {}
    pointer = f"{base}/temperature"
    given = case.given.get(pointer)
    return {
        "temperature": None if given else value(case, pointer, physics.temperature),
        "temperature_file": given.file if given else None,
        "reference_temperature": float(plain(physics.reference_temperature)),
    }


def linear_settings(case: SICase, default_preconditioner: Preconditioner) -> LinearSolverSettings:
    """Apply omsys's defaults to the case's linear solver settings (ADR 0057).

    The case's method wins; then omsys's choice (``case.choices``, ADR 0080); then a
    direct factorisation. An iterative method defaults to the backend's preconditioner.
    """
    linear = case.case.solver.linear if case.case.solver else None
    given = linear.method if linear is not None else None
    preconditioner = linear.preconditioner if linear is not None else None
    chosen_by: Literal["case", "default", "character", "retry"] = "case"
    method: Literal["direct", "iterative"]
    if given is not None:
        method = given
    elif case.choices is not None and case.choices.linear_method is not None:
        method, chosen_by = case.choices.linear_method, case.choices.chosen_by
    else:
        method, chosen_by = "direct", "default"
    if method == "iterative" and preconditioner is None:
        preconditioner = default_preconditioner
    return LinearSolverSettings(
        method=method,
        preconditioner=preconditioner if method == "iterative" else None,
        relative_tolerance=(
            float(linear.relative_tolerance)
            if linear is not None and linear.relative_tolerance is not None
            else 1e-10
        ),
        max_iterations=(
            int(linear.max_iterations)
            if linear is not None and linear.max_iterations is not None
            else 1000
        ),
        chosen_by=chosen_by,
    )


def physics_settings(problem: PhysicsProblem) -> dict[str, Any]:
    """Return the settings every solver of the native problem applies, for the run record."""
    linear = problem.linear
    settings: dict[str, Any] = {
        "element": "Lagrange",
        "degree": "mesh order",
        "linear_solver": {
            "method": linear.method,
            "preconditioner": linear.preconditioner,
            "relative_tolerance": linear.relative_tolerance,
            "max_iterations": linear.max_iterations,
            "chosen_by": linear.chosen_by,
        },
    }
    if problem.nonlinear is not None:
        settings["nonlinear_solver"] = {
            "method": "newton",
            **problem.nonlinear.model_dump(mode="json"),
        }
    if problem.elasticity is not None:
        settings["element"] = "vector Lagrange"
        settings["plane"] = problem.elasticity.plane
        settings["stress"] = "L2 projection onto Lagrange elements of the mesh order"
    if problem.time is not None:
        t = problem.time
        settings["time"] = {
            "scheme": t.scheme,
            "start": t.start,
            "end": t.end,
            "step": t.step,
            "steps": round((t.end - t.start) / t.step) if t.adaptive is None else None,
            "first_step": "implicit_euler" if t.scheme == "bdf2" else t.scheme,
            "chosen_by": t.chosen_by,
        }
        if t.written is not None:
            settings["time"]["written"] = t.written
        if t.checkpoints is not None:
            settings["time"]["checkpoints"] = t.checkpoints
        if t.resume is not None:
            settings["time"]["continued_from"] = t.resume
        if t.adaptive is not None:
            settings["time"]["adaptive"] = t.adaptive.model_dump(mode="json")
    return settings
