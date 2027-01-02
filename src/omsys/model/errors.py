"""Stable error codes and the issue type every check reports (ADR 0044, ADR 0050).

An error code is a dotted name, ``area.name``, and is part of the public,
versioned interface: agents act on the code and the structured fields of an
issue, never on its message text. Every code an omsys check can report is
registered here, with what it means and how to fix it, so ``omsys errors`` can
list them all. Outer layers register their own codes with :func:`register`.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Literal

Severity = Literal["error", "warning"]

_CODE = re.compile(r"^[a-z]+(?:_[a-z]+)*\.[a-z]+(?:_[a-z]+)*$")


@dataclass(frozen=True)
class ErrorCode:
    """A registered error code."""

    code: str
    severity: Severity
    summary: str
    """One line saying what is wrong."""
    fix: str
    """How to fix it, in general terms; issues may carry a specific fix."""


_REGISTRY: dict[str, ErrorCode] = {}


def register(*codes: ErrorCode) -> None:
    """Register error codes. A code may be registered once only."""
    for code in codes:
        if not _CODE.match(code.code):
            raise ValueError(f"error code {code.code!r} is not of the form area.name")
        if code.code in _REGISTRY and _REGISTRY[code.code] != code:
            raise ValueError(f"error code {code.code!r} is already registered")
        _REGISTRY[code.code] = code


def registered_codes() -> list[ErrorCode]:
    """Return every registered error code, sorted by code."""
    return [_REGISTRY[code] for code in sorted(_REGISTRY)]


def error_code(code: str) -> ErrorCode:
    """Return a registered error code; KeyError if it is not registered."""
    return _REGISTRY[code]


@dataclass(frozen=True)
class Issue:
    """One problem found in a case file, with everything a program needs to act on it."""

    code: str
    pointer: str
    """JSON pointer (RFC 6901) to the offending value; ``""`` is the whole file."""
    message: str
    """For people. Not part of the stable interface."""
    severity: Severity | None = None
    """Defaults to the severity registered for the code."""
    expected: str | None = None
    found: str | None = None
    alternatives: tuple[str, ...] = field(default=())
    """Values that would be accepted here, or likely intended names."""
    fix: str | None = None
    """A specific suggested fix, when one can be given."""
    line: int | None = None
    """1-based line in the case file, when known (parse errors)."""

    def __post_init__(self) -> None:
        """Check the code and fill in the default severity.

        A code registered in this process gives the default severity. A code that is
        not, such as one a backend registers in its own environment and returns
        across the contract, must be of the form ``area.name`` and carry its severity.
        """
        if self.severity not in (None, "error", "warning"):
            raise ValueError(f"severity {self.severity!r} is not error or warning")
        if self.severity is not None and self.code not in _REGISTRY:
            if not _CODE.match(self.code):
                raise ValueError(f"error code {self.code!r} is not of the form area.name")
            return
        registered = error_code(self.code)  # raises KeyError for unknown codes
        if self.severity is None:
            object.__setattr__(self, "severity", registered.severity)

    def to_dict(self) -> dict[str, Any]:
        """Return the issue as JSON-ready data, leaving out empty fields."""
        data: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "pointer": self.pointer,
            "message": self.message,
        }
        optional = {
            "expected": self.expected,
            "found": self.found,
            "alternatives": list(self.alternatives) or None,
            "fix": self.fix,
            "line": self.line,
        }
        data.update({key: value for key, value in optional.items() if value is not None})
        return data


def _e(code: str, summary: str, fix: str, severity: Severity = "error") -> ErrorCode:
    return ErrorCode(code, severity, summary, fix)


register(
    # Reading the file.
    _e(
        "file.invalid_yaml",
        "The file is not valid YAML or JSON.",
        "Fix the syntax at the line given.",
    ),
    _e(
        "file.duplicate_key",
        "A key appears twice in the same mapping; YAML would silently keep only the last.",
        "Remove or rename one of the two keys.",
    ),
    _e(
        "file.non_string_key",
        "A key is not text: YAML reads `on`, `yes`, `no` and numbers as booleans or numbers.",
        "Quote the key, e.g. `'on':`, or rename it.",
    ),
    _e(
        "file.alias_not_allowed",
        "The file uses a YAML alias (`*name`); case files may not, since aliases can expand "
        "without bound.",
        "Write the value out in full.",
    ),
    _e(
        "file.not_a_mapping",
        "The file does not hold a mapping of keys to values at the top level.",
        "Start the file with `schema: omsys/v0.1`.",
    ),
    _e(
        "file.non_finite_number",
        "A number is NaN or infinite.",
        "Give a finite number.",
    ),
    # Material files (ADR 0064).
    _e(
        "material.file_not_found",
        "A material's `$ref` names a file that does not exist or cannot be read.",
        "Give the path of a material file, relative to the case file.",
    ),
    _e(
        "material.invalid_file",
        "A material file is not valid YAML or JSON, is not a map of properties, or holds a "
        "`$ref` or placeholder of its own. Its properties are checked as an inline material's "
        "are, and those issues point at the case's `$ref`.",
        "Fix the material file at the place the message names.",
    ),
    # Parameters and placeholders (ADR 0063).
    _e(
        "parameter.undefined",
        "A placeholder `${name}` names no parameter under `parameters`.",
        "Define the parameter, or use one of the names in `alternatives`.",
    ),
    _e(
        "parameter.misplaced",
        "A placeholder is not a whole value, stands where no quantity goes, is unquoted "
        "inside `{ }` or `[ ]`, or is in a parameter's value.",
        'Write `${name}` as the whole value of a quantity, quoted in flow style: `size: "${h}"`.',
    ),
    _e(
        "parameter.unused",
        "A parameter is defined but no placeholder uses it.",
        "Remove it, or use it as `${name}`.",
        "warning",
    ),
    # The schema.
    _e(
        "schema.unsupported_version",
        "The `schema` key names a schema version this omsys cannot read.",
        "Use one of the versions listed in `alternatives`.",
    ),
    _e("schema.missing_key", "A required key is missing.", "Add the key named in `expected`."),
    _e(
        "schema.unknown_key",
        "A key is not part of the schema here; unknown keys are never ignored.",
        "Remove the key, or correct its spelling (see `alternatives`).",
    ),
    _e(
        "schema.wrong_type",
        "A value has the wrong type.",
        "Give a value of the type in `expected`.",
    ),
    _e(
        "schema.invalid_value",
        "A value is not one of those allowed here.",
        "Use one of the values listed in `alternatives`.",
    ),
    _e(
        "schema.invalid_format",
        "A string does not have the required form (a quantity, a file name, a formula).",
        "Rewrite the value in the form given in `expected`.",
    ),
    _e(
        "schema.invalid_name",
        "A name is not valid: names start with a letter or `_`, then letters, digits or `_`.",
        "Rename it, e.g. `hot_wall`.",
    ),
    _e(
        "schema.out_of_range",
        "A number, a list or a mapping is too small or too large.",
        "Bring it within the bound given in `expected`.",
    ),
    _e("schema.duplicate_items", "A list holds the same item twice.", "Remove the repeated items."),
    _e(
        "schema.conflicting_keys",
        "Keys that belong to different alternatives are used together.",
        "Keep only one of the keys listed in `alternatives`.",
    ),
    _e(
        "schema.no_matching_form",
        "A value matches none of the forms allowed here.",
        "Use one of the forms described in the schema (`omsys schema`).",
    ),
    # Rules relating parts of the file.
    _e(
        "expression.syntax_error",
        "An expression is not a valid formula.",
        "Fix the formula at the column given; see the expression grammar in the schema.",
    ),
    _e(
        "expression.unknown_name",
        "An expression uses a name that is not x, y, z, t or pi. In a material property, T takes "
        "the place of t.",
        "Use one of the names in `alternatives`; quantities cannot be referenced by name.",
    ),
    _e(
        "expression.unknown_function",
        "An expression calls a function omsys does not provide.",
        "Use one of the functions in `alternatives`.",
    ),
    _e(
        "expression.too_complex",
        "An expression is too long or nested too deeply.",
        "Simplify the formula.",
    ),
    _e(
        "expression.temperature_without_unit",
        "A material property's formula uses the temperature T and does not say in which unit.",
        "Add `temperature_unit`, such as degC or K: the unit T has in the formula.",
    ),
    _e(
        "expression.time_in_steady_run",
        "An expression uses the time t in a steady run.",
        "Add `solver.time` for a transient run, or remove t from the formula.",
    ),
    _e(
        "model.missing_parameter",
        "A physics block lacks a parameter the run needs, e.g. an initial value for a "
        "transient run.",
        "Add the parameter named in `expected`.",
    ),
    _e(
        "model.region_and_materials",
        "A physics gives `materials`, which names each domain and its material, and also "
        "`region` or `material`.",
        "Keep `materials` for several domains, or `region` and `material` for one.",
    ),
    _e(
        "model.parts_do_not_combine",
        "The parts of a combined shape do not fit together: the first one is not added, two have "
        "the same name, or some are in 2D and others in 3D.",
        "Begin with a part to `add`, name each part once, and use shapes of one dimension.",
    ),
    _e(
        "model.domain_left_out",
        "A domain is listed in `leave_out`, and a physics is solved on it.",
        "Remove it from `leave_out`, or from the physics.",
    ),
    _e(
        "model.unused_parameter",
        "A parameter has no effect without another one, which the physics block does not give.",
        "Add the other parameter, or remove this one.",
    ),
    _e(
        "reference.unknown_physics",
        "A field is taken from a physics block that does not exist, or that does not compute it.",
        "Use the name of a physics block listed in `alternatives`.",
    ),
    _e(
        "reference.different_region",
        "A field is taken from a physics block on another region.",
        "Give both blocks the same region.",
    ),
    _e(
        "model.unsupported_analysis",
        "The case asks for a transient run of a physics that has only a steady form, or the "
        "other way round.",
        "Remove `solver.time` for a steady run, or choose a physics with a transient form.",
    ),
    _e(
        "model.plane_required",
        "A two-dimensional mesh needs `plane`: plane stress or plane strain.",
        "Add `plane: stress` for a thin plate loaded in its plane, `plane: strain` for a long "
        "body.",
    ),
    _e(
        "model.plane_not_allowed",
        "`plane` is given, but the mesh is three-dimensional.",
        "Remove `plane`.",
    ),
    _e(
        "model.component_out_of_plane",
        "A vector has a z component, but the mesh is two-dimensional.",
        "Remove the `z` component.",
    ),
    _e(
        "model.conflicting_conditions",
        "Two boundary conditions fix the same quantity on the same boundary, so one of them "
        "would have no effect.",
        "Keep one of them, or put them on boundaries that share nothing.",
    ),
    _e(
        "model.boundary_without_condition",
        "A physics that needs a condition on every boundary has a boundary without one.",
        "Give each boundary a condition; a wall at rest is a `velocity` of 0 m/s.",
    ),
    _e(
        "coupling.required",
        "The case has two physics blocks and does not say how they act on each other.",
        "Add a `coupling` section, or run each block as a case of its own.",
    ),
    _e(
        "coupling.unknown_physics",
        "A coupling names a physics block that is not there, or not one it couples.",
        "Use a name from `alternatives`.",
    ),
    _e(
        "coupling.time_required",
        "A coupled case has no `solver.time`; a coupled run steps through time.",
        "Add `solver.time`. A steady state is where a long enough run ends.",
    ),
    _e(
        "coupling.several_domains",
        "A physics block of a coupled run is solved on several domains.",
        "Give each coupled block one domain with one material.",
    ),
    _e(
        "coupling.not_monolithic",
        "The coupling asks for one system for both blocks, which its strength or its physics "
        "does not allow.",
        "Use `strength: strong` with two `heat_transfer` blocks, or `strategy: partitioned`.",
    ),
    _e(
        "coupling.same_region",
        "The two coupled blocks are on the same region, so they share no interface.",
        "Give each block a region of its own.",
    ),
    _e(
        "coupling.invalid_exchange",
        "The fields exchanged do not fit the coupling's strength.",
        "Exchange one field for `one_way`, and two, one from each block, for `two_way` and "
        "`strong`.",
    ),
    _e(
        "coupling.unsupported_field",
        "A coupled block's physics does not have the field exchanged.",
        "Exchange a field both blocks' catalog entries list as a coupling field.",
    ),
    _e(
        "coupling.condition_on_interface",
        "A block has a boundary condition of its own where the coupling already gives it one.",
        "Remove it. A coupling of heat stands for a temperature, heat flux or convection; one of a "
        "flow and a solid for any condition.",
    ),
    _e(
        "coupling.closed_flow",
        "A flow beside a solid has no boundary with a `pressure` condition, so neither the "
        "level of its pressure nor the room for the solid to move is known.",
        "Give the flow an open boundary, with a `pressure` condition.",
    ),
    _e(
        "coupling.setting_not_used",
        "An advanced setting of a coupling would have no effect with its strategy, its "
        "strength or its acceleration.",
        "Remove the setting, or make the change `fix` names.",
    ),
    _e(
        "model.invalid_time_range",
        "The end time is not after the start time.",
        "Make `solver.time.end` greater than `solver.time.start`.",
    ),
    ErrorCode(
        "model.invalid_output_time",
        "error",
        "An output time or a checkpoint is outside the run, out of order, or not at the end of a "
        "time step.",
        "Give times within the run that the steps reach, or let the steps adapt.",
    ),
    ErrorCode(
        "model.template_parameter",
        "error",
        "The parameters of a geometry template do not make the part it describes.",
        "Give sizes within the limits the issue states.",
    ),
    ErrorCode(
        "model.scheme_not_available",
        "error",
        "The physics cannot be solved with the time scheme the case asks for.",
        "Use one of the schemes the issue lists, or leave `scheme` out.",
    ),
    ErrorCode(
        "model.scheme_needs_equal_steps",
        "error",
        "The time scheme needs steps of one length, and the case lets them adapt.",
        "Use `implicit_euler` or `crank_nicolson` with `solver.time.adaptive`.",
    ),
    _e(
        "model.invalid_time_step",
        "The time step is not positive or is longer than the whole run.",
        "Give a step between 0 and `end - start`.",
    ),
    _e(
        "model.conflicting_solver_settings",
        "Solver settings contradict each other, e.g. a preconditioner for a direct solver.",
        "Remove one of the two settings.",
    ),
    _e(
        "model.not_portable",
        "The case uses backend options, which other backends ignore or read differently.",
        "Keep them if the case is meant for that backend only; otherwise use the common "
        "`solver` settings.",
        "warning",
    ),
    _e(
        "model.geometry_required",
        "A generated mesh needs a `geometry` to mesh.",
        "Add `geometry`, or give an existing mesh with `mesh: {file: ...}`.",
    ),
    _e(
        "model.geometry_not_allowed",
        "`geometry` is given together with an existing mesh file.",
        "Remove `geometry`, or generate the mesh with `mesh: {generator: gmsh, size: ...}`.",
    ),
    _e(
        "mesh.empty_shape",
        "A built-in shape has no extent: `max` is not greater than `min` in every direction, or a "
        "radius or length is 0. Or nothing is left of the shapes combined.",
        "Correct the coordinates.",
    ),
    _e(
        "reference.unknown_region",
        "A region name is not defined.",
        "Use a defined region (see `alternatives`) or define it under `regions`.",
    ),
    _e(
        "reference.wrong_region_kind",
        "A boundary is used where a domain region is needed, or the reverse.",
        "Use a region of the kind given in `expected`.",
    ),
    _e(
        "reference.unknown_material",
        "A material name is not defined under `materials`.",
        "Use a defined material (see `alternatives`) or define it.",
    ),
    _e(
        "material.missing_property",
        "A material lacks a property its physics needs.",
        "Add the property named in `expected` to the material.",
    ),
    _e(
        "material.unsupported_variation",
        "A material property depends on the position or the temperature, which the physics that "
        "uses it does not take for this property.",
        "Give a constant, or what the physics catalog lists for the property.",
    ),
    _e(
        "material.invalid_table",
        "The temperatures of a property's table do not increase from row to row.",
        "Order the rows from the lowest temperature to the highest, each once.",
    ),
    _e(
        "material.out_of_range",
        "A material property is outside the range its physics allows, such as a Poisson's "
        "ratio of 0.5 or more.",
        "Correct the value; the allowed range is in `expected`.",
    ),
    _e(
        "material.unknown_property",
        "No physics using the material knows this property; often a typo.",
        "Remove the property or correct its spelling (see `alternatives`).",
    ),
    _e(
        "material.unused",
        "A material is not used by any physics, so its properties cannot be checked.",
        "Use it in a physics block or remove it.",
    ),
    # Weak forms (ADR 0129).
    _e(
        "weak_form.reserved_name",
        "A coefficient has a name that already means something in a weak form, such as "
        "`u` or `pi`.",
        "Give the coefficient another name.",
    ),
    _e(
        "weak_form.wrong_rank",
        "A vector stands where a scalar is needed or the other way round, or two vectors have "
        "different numbers of components.",
        "Use `dot(a, b)` for the product of two vectors; the integrand must be a scalar.",
    ),
    _e(
        "weak_form.wrong_dimension",
        "What is added up, or the integrals of a form, have different physical dimensions.",
        "Check the units of the coefficients, and that no factor is missing.",
    ),
    _e(
        "weak_form.not_linear_in_v",
        "The test function is missing from a term, stands in it twice, or is inside a function.",
        "Write every term with `v` or `grad(v)` once.",
    ),
    _e(
        "weak_form.no_unknown",
        "No integral over the block's region has the unknown.",
        "Add the integral that says what `u` does inside the region.",
    ),
    _e(
        "weak_form.not_determined",
        "The form and the conditions leave the unknown open up to a constant.",
        "Add a `value` condition on some boundary.",
    ),
    # Dynamic systems (ADR 0130).
    _e(
        "system.reserved_name",
        "A state or a constant has a name that already means something in a rate, such as `t` "
        "or `pi`, or that another one has.",
        "Give it another name.",
    ),
    _e(
        "system.wrong_dimension",
        "A rate does not have the dimension of its state over time, or adds up what has "
        "different dimensions.",
        "Check the units of the constants, and that no factor is missing.",
    ),
    _e(
        "system.no_scale",
        "A state starts from 0 and has no `scale`, so nothing says what size of error matters.",
        "Give `scale`, a typical size of the state.",
    ),
    # Units (ADR 0049).
    _e(
        "units.unknown_unit",
        "A unit is not known, or the value is not a number with a unit.",
        "Write a number followed by a unit, e.g. `2 mm`, `20 degC`, `45 W/(m*K)`.",
    ),
    _e(
        "units.wrong_dimension",
        "A unit has the wrong dimension for this quantity.",
        "Use a unit of the dimension in `expected`.",
    ),
    _e(
        "units.delta_for_absolute",
        "A temperature-difference unit is used for an absolute temperature.",
        "Use K, degC or degF.",
    ),
    _e(
        "units.below_absolute_zero",
        "An absolute temperature is below 0 K.",
        "Give a temperature of at least 0 K.",
    ),
    _e(
        "units.offset_unit",
        "A coefficient of a weak form is in a unit whose zero is not zero, such as degC, and "
        "nothing says whether it is a temperature or a difference of two.",
        "Give it in K.",
    ),
    _e(
        "units.bare_number",
        "A plain number, read as SI (reported in strict mode only).",
        "Give the value with a unit to make it explicit.",
        "warning",
    ),
)


def render_errors_markdown() -> str:
    """Render the reference page listing every registered error code."""
    out = [
        "# Error codes",
        "",
        "<!-- Generated from the error-code registry; do not edit. See ADR 0050. -->",
        "",
        "Every problem omsys reports has one of these stable codes, a JSON pointer to the",
        "offending value and, where it can, the accepted alternatives and a fix. Programs",
        "act on the code and those fields, never on the message text. `omsys errors --json`",
        "returns this list.",
        "",
        "| Code | Severity | Meaning | Fix |",
        "|---|---|---|---|",
    ]
    for code in registered_codes():
        out.append(f"| `{code.code}` | {code.severity} | {code.summary} | {code.fix} |")
    return "\n".join(out) + "\n"
