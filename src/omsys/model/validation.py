"""Validate a case file and report every problem with a stable code (ADR 0050).

Checks run in order, each only when the earlier ones pass: reading the file,
the schema version, the JSON Schema, then the rules that relate parts of the
file and the units. Every problem is an :class:`~omsys.model.errors.Issue` with
a registered code and a JSON pointer.
"""

import difflib
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal

import yaml
from jsonschema import ValidationError

from omsys.model.case_text import CaseTextError, parse_case_text
from omsys.model.catalog import CATALOG_KEY, catalog_entries, in_range, range_text
from omsys.model.dimensions import DIMENSIONS
from omsys.model.domains import domain_pointers, domains_of
from omsys.model.errors import Issue
from omsys.model.expressions import (
    PROPERTY_VARIABLES,
    VARIABLES,
    ExpressionError,
    ExpressionNode,
    in_kelvin,
    parse_expression,
    variables_of,
)
from omsys.model.material_files import MaterialFile, from_file, read_material_files
from omsys.model.parameters import (
    PARAMETERS_KEY,
    PLACEHOLDER,
    from_parameter,
    misplaced,
    substitute,
)
from omsys.model.pointers import escape, join, tokens
from omsys.model.schema import PROBLEM_KINDS, SCHEMA_VERSIONS, case_validator, load_schema
from omsys.model.shapes import DIMENSION, parts_of, shape_dimension, sides
from omsys.model.systems import KIND as DYNAMIC_SYSTEM
from omsys.model.systems import system_to_si
from omsys.model.units import ConvertedValue, UnitError, case_to_si, quantity_to_si, unit_to_si
from omsys.model.weak_forms import form_issues, size_issues

_UNIT_CODES = {
    "unknown_unit": "units.unknown_unit",
    "wrong_dimension": "units.wrong_dimension",
    "delta_for_absolute": "units.delta_for_absolute",
    "below_absolute_zero": "units.below_absolute_zero",
    "not_finite": "file.non_finite_number",
    "bare_number": "units.bare_number",
    "unknown_property": "material.unknown_property",
    "unused_material": "material.unused",
    "not_schema_valid": "schema.no_matching_form",
    "offset_unit": "units.offset_unit",
}

_FORMATS = {
    "quantity_string": 'a number followed by a unit, e.g. "2 mm" or "20 degC"',
    "geometry_file": "a file name ending in .step, .stp or .geo",
    "material_file": "a local path ending in .yaml, .yml or .json, not a URL and without #",
    "expression": "a formula of numbers, x, y, z, t, pi, + - * / ^, parentheses and functions",
}

ONE_OF_KEYS = "x-omsys-at-least-one-of"
"""Schema annotation naming the keys of which a `minProperties` object needs one."""


@dataclass
class ValidationResult:
    """The outcome of validating a case file."""

    issues: list[Issue] = field(default_factory=list)
    data: Any = None
    """The parsed case, when the file could be read; once it passes the schema as written,
    with its placeholders replaced and without ``parameters`` (ADR 0063)."""
    parameters: dict[str, Any] = field(default_factory=dict)
    """The case's ``parameters`` as written."""
    material_files: list[MaterialFile] = field(default_factory=list)
    """The material files read for the case (ADR 0064)."""
    si: Any = None
    """The case converted to SI, when it has no errors."""
    conversions: list[ConvertedValue] = field(default_factory=list)
    expressions: dict[str, ExpressionNode] = field(default_factory=dict)
    """The parsed tree of each expression, by the JSON pointer of the expression."""
    kind: str = "field"
    """The case's ``problem.kind``; ``si`` is then that kind's own form (ADR 0130)."""

    @property
    def ok(self) -> bool:
        """True when no issue is an error; warnings are allowed."""
        return not any(issue.severity == "error" for issue in self.issues)


def validate_case_text(
    text: str, *, strict: bool = False, directory: Path | None = None
) -> ValidationResult:
    """Read and validate the text of a case file (YAML or JSON).

    ``directory`` is the case file's folder, where its material files are found.
    """
    try:
        data = parse_case_text(text)
    except CaseTextError as err:
        line = err.problem_mark.line + 1 if err.problem_mark else None
        return ValidationResult(
            [Issue(err.code, "", err.problem, found=err.found or None, line=line)]
        )
    except yaml.YAMLError as err:
        mark = getattr(err, "problem_mark", None)
        line = mark.line + 1 if mark else None
        problem = getattr(err, "problem", None) or str(err)
        unquoted = _unquoted_placeholder(text, mark)
        return ValidationResult(
            [
                Issue(
                    "parameter.misplaced" if unquoted else "file.invalid_yaml",
                    "",
                    f"invalid YAML: {problem}"
                    + (": a placeholder inside { } or [ ] must be quoted" if unquoted else ""),
                    line=line,
                    fix='quote it: "${name}"' if unquoted else None,
                )
            ]
        )
    return validate_case(data, strict=strict, directory=directory)


def validate_case(
    data: Any, *, strict: bool = False, directory: Path | None = None
) -> ValidationResult:
    """Validate parsed case data and, when it is valid, convert it to SI.

    ``directory`` is the case file's folder, where its material files are found.
    """
    result = ValidationResult(data=data)
    if not isinstance(data, dict):
        result.issues.append(
            Issue("file.not_a_mapping", "", "the file must hold a mapping at the top level")
        )
        return result
    result.kind = problem_kind(data)
    if unknown := _unknown_kind(data):
        result.issues = unknown  # which other keys belong in the case depends on its kind
        return result
    if result.kind == DYNAMIC_SYSTEM:
        return _validate_system(data, result, strict)
    issues = _check_version(data)
    if not issues:
        issues = _misplaced(data, schema_issues(data))  # the file as written
    used: dict[str, str] = {}
    if not issues:
        result.parameters = dict(data.get(PARAMETERS_KEY) or {})
        substitution = substitute(data)
        issues, used = substitution.issues, substitution.used
        if not _has_errors(issues):
            materials = read_material_files(substitution.data, directory)
            issues += materials.issues
            result.material_files = materials.files
            if not _has_errors(issues):
                data = result.data = materials.data
                issues += [from_parameter(i, used) for i in schema_issues(data)]
    if not _has_errors(issues):
        issues += [from_parameter(i, used) for i in _non_finite(data, "") + _cross_field(data)]
    if not _has_errors(issues):
        units = case_to_si(data, strict=strict)
        for unit_issue in units.issues:
            issues.append(
                from_parameter(
                    Issue(
                        _UNIT_CODES[unit_issue.kind],
                        unit_issue.pointer,
                        unit_issue.message,
                        severity=unit_issue.severity,
                        expected=unit_issue.expected,
                        found=unit_issue.found,
                        alternatives=unit_issue.alternatives,
                    ),
                    used,
                )
            )
        result.conversions = units.conversions
        quantities = {c.pointer for c in units.conversions} | {i.pointer for i in units.issues}
        issues += misplaced(used, quantities)
        if units.ok and not _has_errors(issues):
            later = (
                _time_issues(units.data)
                + _shape_issues(units.data)
                + _range_issues(units.data)
                + _variation_issues(data)
                + _expression_issues(data, units.conversions, result)
                + [
                    issue
                    for name, block in data["physics"].items()
                    if block["type"] == "weak_form"
                    for issue in form_issues(block, f"/physics/{escape(name)}")
                ]
            )
            later = [from_parameter(i, used) for i in later]
            issues += later
            if not _has_errors(later):
                result.si = units.data
    issues = [from_file(i, result.material_files) for i in issues]
    result.issues = sorted(issues, key=lambda i: (i.severity != "error", i.pointer, i.code))
    return result


def problem_kind(data: Any) -> str:
    """Return the kind of problem a case states; ``field`` when it does not say a known one."""
    problem = data.get("problem") if isinstance(data, dict) else None
    kind = problem.get("kind") if isinstance(problem, dict) else None
    return kind if isinstance(kind, str) and kind in PROBLEM_KINDS else "field"


def _unknown_kind(data: dict[str, Any]) -> list[Issue]:
    """Return the issue of a ``problem.kind`` that is a name no problem has."""
    problem = data.get("problem")
    kind = problem.get("kind") if isinstance(problem, dict) else None
    if not isinstance(kind, str) or kind in PROBLEM_KINDS or _check_version(data):
        return []
    return [i for i in schema_issues(data) if i.pointer == "/problem/kind"]


def _validate_system(
    data: dict[str, Any], result: ValidationResult, strict: bool
) -> ValidationResult:
    """Validate a dynamic system, in the same order as a field problem (ADR 0130)."""
    issues = _check_version(data)
    if not issues:
        issues = _misplaced(data, schema_issues(data, DYNAMIC_SYSTEM))
    used: dict[str, str] = {}
    if not issues:
        result.parameters = dict(data.get(PARAMETERS_KEY) or {})
        substitution = substitute(data)
        issues, used = substitution.issues, substitution.used
        if not _has_errors(issues):
            data = result.data = substitution.data
            issues += [from_parameter(i, used) for i in schema_issues(data, DYNAMIC_SYSTEM)]
    if not _has_errors(issues):
        issues += [from_parameter(i, used) for i in _non_finite(data, "")]
    if not _has_errors(issues):
        made = system_to_si(data, strict=strict)
        issues += [from_parameter(i, used) for i in made.issues]
        result.conversions = made.conversions
        known = {c.pointer for c in made.conversions} | {i.pointer for i in made.issues}
        issues += misplaced(used, known)
        if not _has_errors(issues):
            result.si = made.data
    result.issues = sorted(issues, key=lambda i: (i.severity != "error", i.pointer, i.code))
    return result


def _unquoted_placeholder(text: str, mark: Any) -> bool:
    """Whether YAML stopped at the brace of an unquoted ``${`` inside ``{ }`` or ``[ ]``."""
    if mark is None:
        return False
    lines = text.splitlines()
    if mark.line >= len(lines):
        return False
    line = lines[mark.line]
    column = int(mark.column)
    return column >= 1 and line[column - 1 : column + 1] == "${"


def _value_at(data: Any, pointer: str) -> Any:
    node = data
    for part in tokens(pointer):
        if isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node


def _misplaced(data: Any, issues: list[Issue]) -> list[Issue]:
    """Report a placeholder the schema refused as misplaced, not as a schema mismatch."""
    result: list[Issue] = []
    seen: set[str] = set()
    for issue in issues:
        value = _value_at(data, issue.pointer)
        if not (isinstance(value, str) and "${" in value):
            result.append(issue)
            continue
        if issue.pointer in seen:
            continue
        seen.add(issue.pointer)
        whole = PLACEHOLDER.match(value) is not None
        if issue.pointer.startswith(f"/{PARAMETERS_KEY}/"):
            message = "a parameter's value holds no placeholder; write the value out"
        elif whole:
            message = "a placeholder may stand only where a quantity goes"
        else:
            message = "a placeholder must be the whole value, such as `${size}`"
        result.append(
            Issue(
                "parameter.misplaced",
                issue.pointer,
                message,
                found=value,
                fix="placeholders stand only for whole quantities, such as sizes, "
                "coordinates, material properties, boundary values and times",
            )
        )
    return result


def _has_errors(issues: list[Issue]) -> bool:
    return any(issue.severity == "error" for issue in issues)


# --- Version ----------------------------------------------------------------------


def _check_version(data: dict[str, Any]) -> list[Issue]:
    version = data.get("schema")
    if version is None or version in SCHEMA_VERSIONS:
        return []  # a missing key is reported by the schema
    return [
        Issue(
            "schema.unsupported_version",
            "/schema",
            f"schema version {version!r} is not supported",
            found=str(version),
            alternatives=SCHEMA_VERSIONS,
        )
    ]


# --- JSON Schema ------------------------------------------------------------------


def _resolve(node: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    ref = node.get("$ref")
    if ref is None:
        return None, node
    name = ref.removeprefix("#/$defs/")
    resolved: dict[str, Any] = load_schema()["$defs"][name]
    return name, resolved


def schema_issues(data: Any, kind: str = "field") -> list[Issue]:
    """Return coded issues for every violation in ``data`` of the schema of its problem kind."""
    issues: list[Issue] = []
    for error in case_validator(kind).iter_errors(data):
        issues.extend(_from_error(error, ""))
    return [  # the schema of fields knows its own kind only
        replace(i, alternatives=PROBLEM_KINDS)
        if i.pointer == "/problem/kind" and i.code == "schema.invalid_value"
        else i
        for i in issues
    ]


def _from_error(error: ValidationError, base: str) -> list[Issue]:
    """Translate one jsonschema error, found under ``base``, into coded issues."""
    pointer = join(base, error.absolute_path)
    keyword = error.validator
    schema: dict[str, Any] = error.schema if isinstance(error.schema, dict) else {}
    value: Any = error.validator_value  # set on every error jsonschema yields
    instance: Any = error.instance

    if keyword == "oneOf":
        return _from_one_of(instance, value, pointer)
    if keyword == "required":
        # jsonschema reports each missing key as its own error; name only that key.
        missing = [key for key in value if key not in instance and repr(key) in error.message]
        return [
            Issue(
                "schema.missing_key",
                pointer,
                f"missing key {key!r}",
                expected=key,
                fix=f"add `{key}`",
            )
            for key in missing
        ]
    if keyword == "additionalProperties":
        known = sorted(schema.get("properties", {}))
        extra = [key for key in instance if key not in schema.get("properties", {})]
        issues = []
        for key in extra:
            close = tuple(difflib.get_close_matches(key, known, n=3))
            fix = f"did you mean `{close[0]}`?" if close else None
            issues.append(
                Issue(
                    "schema.unknown_key",
                    f"{pointer}/{escape(key)}",
                    f"unknown key {key!r}",
                    found=key,
                    alternatives=close or tuple(known),
                    fix=fix,
                )
            )
        return issues
    if keyword in ("const", "enum"):
        allowed = [value] if keyword == "const" else list(value)
        return [
            Issue(
                "schema.invalid_value",
                pointer,
                f"{instance!r} is not allowed here",
                found=repr(instance),
                alternatives=tuple(str(a) for a in allowed),
            )
        ]
    if keyword == "type":
        return [
            Issue(
                "schema.wrong_type",
                pointer,
                f"expected {value}, found {type(instance).__name__}",
                expected=str(value),
                found=repr(instance),
            )
        ]
    if keyword == "pattern" and "propertyNames" in error.absolute_schema_path:
        return [
            Issue(
                "schema.invalid_name",
                f"{pointer}/{escape(str(instance))}",
                f"{instance!r} is not a valid name",
                found=str(instance),
            )
        ]
    if keyword == "pattern":
        expected = _FORMATS.get(_format_name(error), f"text matching {value}")
        return [
            Issue(
                "schema.invalid_format",
                pointer,
                f"{instance!r} is not {expected}",
                expected=expected,
                found=str(instance),
            )
        ]
    one_of_keys = error.schema.get(ONE_OF_KEYS) if isinstance(error.schema, dict) else None
    if keyword == "minProperties" and isinstance(one_of_keys, list):
        named = ", ".join(f"`{k}`" for k in one_of_keys)
        return [
            Issue(
                "schema.out_of_range",
                pointer,
                f"needs at least one of {named}",
                expected=f"at least one of {', '.join(one_of_keys)}",
                found=_short(instance),
            )
        ]
    if keyword in (
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minItems",
        "maxItems",
        "minLength",
        "minProperties",
        "maxProperties",
    ):
        bound = {
            "minimum": f"at least {value}",
            "maximum": f"at most {value}",
            "exclusiveMinimum": f"more than {value}",
            "exclusiveMaximum": f"less than {value}",
            "minItems": f"at least {value} items",
            "maxItems": f"at most {value} items",
            "minLength": f"at least {value} characters",
            "minProperties": f"at least {value} entries",
            "maxProperties": f"at most {value} entries",
        }[keyword]
        return [
            Issue(
                "schema.out_of_range",
                pointer,
                f"must be {bound}" if keyword in _VALUE_BOUNDS else f"must have {bound}",
                expected=bound,
                found=_short(instance),
                # A count of entries says little; the schema's description says which.
            )
        ]
    if keyword == "uniqueItems":
        return [
            Issue(
                "schema.duplicate_items",
                pointer,
                "items must not repeat",
                found=_short(instance),
            )
        ]
    return [Issue("schema.no_matching_form", pointer, error.message)]


_VALUE_BOUNDS = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}


@cache
def _pattern_owners() -> dict[str, str]:
    """Map each pattern in the schema to the definition that holds it."""
    owners: dict[str, str] = {}
    for definition, node in load_schema()["$defs"].items():
        for candidate in (node, *node.get("properties", {}).values()):
            if isinstance(candidate, dict) and "pattern" in candidate:
                owners.setdefault(candidate["pattern"], definition)
    return owners


def _format_name(error: ValidationError) -> str:
    """Name the schema definition whose pattern failed."""
    return _pattern_owners().get(str(error.validator_value), "")


def _short(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 80 else text[:77] + "..."


def _from_one_of(instance: Any, branches: list[dict[str, Any]], pointer: str) -> list[Issue]:
    """Report a value that matches no alternative, against the alternative it was meant to be."""
    resolved = [(_resolve(branch), branch) for branch in _flatten(branches)]

    # 1. A discriminator: a key whose value selects the alternative (`type`, `shape`, ...).
    if isinstance(instance, dict):
        discriminators: dict[str, list[Any]] = {}
        for (_, node), _ in resolved:
            for key, prop in node.get("properties", {}).items():
                if "const" in prop:
                    discriminators.setdefault(key, []).append(prop["const"])
        for key, values in discriminators.items():
            if key not in instance:
                continue
            for (_, node), branch in resolved:
                if node.get("properties", {}).get(key, {}).get("const") == instance[key]:
                    return _against(instance, branch, pointer)
            # A value for the discriminator that no alternative has.
            if not any(
                key in node.get("properties", {}) and "const" not in node["properties"][key]
                for (_, node), _ in resolved
            ):
                return [
                    Issue(
                        "schema.invalid_value",
                        f"{pointer}/{escape(key)}",
                        f"{instance[key]!r} is not allowed here",
                        found=repr(instance[key]),
                        alternatives=tuple(str(v) for v in values),
                    )
                ]

    # 2. The JSON type: only one alternative accepts it.
    def accepts_type(node: dict[str, Any]) -> bool:
        kind = node.get("type")
        if kind is None:
            return True
        names = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}
        if kind == "number":
            return isinstance(instance, int | float) and not isinstance(instance, bool)
        return isinstance(instance, names[kind])

    typed = [(n, b) for (n, b) in resolved if accepts_type(n[1])]
    if len(typed) == 1:
        return _against(instance, typed[0][1], pointer)
    if not typed:
        kinds = sorted({str(n[1].get("type")) for n, _ in resolved if n[1].get("type")})
        return [
            Issue(
                "schema.wrong_type",
                pointer,
                f"expected one of {', '.join(kinds)}, found {type(instance).__name__}",
                expected=" or ".join(kinds),
                found=_short(instance),
            )
        ]

    # 3. Keys: the alternative whose keys the value uses.
    if isinstance(instance, dict):
        overlaps = []
        for (_, node), branch in typed:
            own = set(node.get("properties", {}))
            overlaps.append((len(own & set(instance)), own, branch))
        best = max(score for score, _, _ in overlaps)
        winners = [o for o in overlaps if o[0] == best]
        if best > 0 and len(winners) == 1:
            return _against(instance, winners[0][2], pointer)
        # No named key used: the one alternative that is a free map, such as an inline
        # material beside `{$ref: file}`.
        maps = [b for (_, node), b in typed if isinstance(node.get("additionalProperties"), dict)]
        if best == 0 and len(maps) == 1:
            return _against(instance, maps[0], pointer)
        # Tied alternatives told apart by a key the value lacks (`type`, `shape`).
        tied = [_resolve(branch)[1] for _, _, branch in winners]
        candidates = [_resolve(branch)[1] for _, branch in typed]
        for key in sorted(
            {k for node in tied for k, p in node.get("properties", {}).items() if "const" in p}
        ):
            values = [
                n["properties"][key]["const"] for n in candidates if key in n.get("properties", {})
            ]
            if key not in instance and len(values) > 1:
                return [
                    Issue(
                        "schema.missing_key",
                        pointer,
                        f"missing key {key!r}, which says which form this is",
                        expected=key,
                        alternatives=tuple(str(v) for v in values),
                        fix=f"add `{key}: {values[0]}` (or another value in `alternatives`)",
                    )
                ]
        shared = set.intersection(*(own & set(instance) for _, own, _ in winners))
        if best > 0 and all(own & set(instance) == shared for _, own, _ in winners):
            # The keys used are shared by the tied alternatives: a deciding key is missing.
            missing = sorted({k for n in tied for k in n.get("required", []) if k not in instance})
            return [
                Issue(
                    "schema.missing_key",
                    pointer,
                    f"missing one of the keys {', '.join(missing)}",
                    expected=" or ".join(missing),
                    alternatives=tuple(missing),
                )
            ]
        if best > 0:
            used = sorted({key for _, own, _ in winners for key in own & set(instance)})
            return [
                Issue(
                    "schema.conflicting_keys",
                    pointer,
                    f"use only one of {', '.join(used)}",
                    found=", ".join(used),
                    alternatives=tuple(used),
                )
            ]
        options = sorted({next(iter(n[1].get("required", [])), "") for n, _ in typed} - {""})
        return [
            Issue(
                "schema.missing_key",
                pointer,
                f"expected one of the keys {', '.join(options)}",
                expected=" or ".join(options),
                alternatives=tuple(options),
            )
        ]

    # 4. Arrays and anything else: the first alternative, for its specific errors.
    return _against(instance, typed[0][1], pointer)


def _flatten(branches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Replace an alternative that is itself a choice of alternatives by those alternatives."""
    flat: list[dict[str, Any]] = []
    for branch in branches:
        _, node = _resolve(branch)
        if "oneOf" in node and "type" not in node and "properties" not in node:
            flat.extend(_flatten(node["oneOf"]))
        else:
            flat.append(branch)
    return flat


def _against(instance: Any, branch: dict[str, Any], pointer: str) -> list[Issue]:
    issues: list[Issue] = []
    for error in case_validator().evolve(schema=branch).iter_errors(instance):
        issues.extend(_from_error(error, pointer))
    return issues or [Issue("schema.no_matching_form", pointer, "value matches no allowed form")]


# --- Finite numbers ---------------------------------------------------------------


def _is_finite(number: int | float) -> bool:
    try:
        return math.isfinite(number)
    except OverflowError:  # an integer no float can hold
        return False


def _non_finite(node: Any, pointer: str) -> list[Issue]:
    if isinstance(node, int | float) and not _is_finite(node):
        # Python refuses to write out a very long integer, so its text is not shown.
        shown = repr(node) if isinstance(node, float) else "an integer too large for a float"
        return [
            Issue(
                "file.non_finite_number",
                pointer,
                f"{shown} is not a finite number"
                if isinstance(node, float)
                else f"{shown} is not a usable number",
                found=shown,
            )
        ]
    if isinstance(node, dict):
        return [i for k, v in node.items() for i in _non_finite(v, f"{pointer}/{escape(str(k))}")]
    if isinstance(node, list):
        return [i for n, v in enumerate(node) for i in _non_finite(v, f"{pointer}/{n}")]
    return []


# --- Rules relating parts of the file -----------------------------------------------


def _known_regions(data: dict[str, Any]) -> tuple[dict[str, str], bool]:
    """Return region names with their kind, and whether that list is complete.

    Built-in shapes name their parts (ADR 0046) and the `regions` section adds
    names. Physical groups in a `.geo` or mesh file are only known once Gmsh has
    read it, so with those files the list is incomplete.
    """
    regions: dict[str, str] = {}
    complete = True
    geometry = data.get("geometry")
    if named := sides(geometry):
        regions["domain"] = "domain"
        regions.update(dict.fromkeys(named, "boundary"))
    elif geometry is None or str(geometry.get("file", "")).lower().endswith(".geo"):
        complete = False
    if "file" in data.get("mesh", {}):
        complete = False
    for name, region in data.get("regions", {}).items():
        regions[name] = region["dim"]
    return regions, complete


def _cross_field(data: dict[str, Any]) -> list[Issue]:
    issues: list[Issue] = []
    generated = "generator" in data["mesh"]
    if generated and "geometry" not in data:
        issues.append(
            Issue(
                "model.geometry_required",
                "",
                "a generated mesh needs a geometry",
                expected="geometry",
            )
        )
    if not generated and "geometry" in data:
        issues.append(
            Issue("model.geometry_not_allowed", "/geometry", "geometry is given with a mesh file")
        )

    issues += _part_issues(data.get("geometry"))

    regions, complete = _known_regions(data)
    materials = data.get("materials", {})
    entries = catalog_entries()

    def region(name: str, kind: str | None, pointer: str) -> None:
        """Check that a region exists and is of the kind, or of either kind for None."""
        if name in regions:
            if kind is not None and regions[name] != kind:
                issues.append(
                    Issue(
                        "reference.wrong_region_kind",
                        pointer,
                        f"region {name!r} is a {regions[name]}, but a {kind} is needed here",
                        expected=kind,
                        found=regions[name],
                    )
                )
        elif complete:
            same_kind = sorted(n for n, k in regions.items() if kind in (None, k))
            close = tuple(difflib.get_close_matches(name, same_kind, n=3))
            issues.append(
                Issue(
                    "reference.unknown_region",
                    pointer,
                    f"no region named {name!r}",
                    found=name,
                    alternatives=close or tuple(same_kind),
                    fix=f"did you mean `{close[0]}`?" if close else None,
                )
            )

    for i, refinement in enumerate(data["mesh"].get("refine", [])):
        region(refinement["near"], None, f"/mesh/refine/{i}/near")
    solved = {d for block in data["physics"].values() for d in domains_of(block)}
    for i, name in enumerate(data["mesh"].get("leave_out", [])):
        region(name, "domain", f"/mesh/leave_out/{i}")
        if name in solved:
            issues.append(
                Issue(
                    "model.domain_left_out",
                    f"/mesh/leave_out/{i}",
                    f"a physics is solved on {name!r}, so it cannot be left out",
                    found=name,
                )
            )

    analysis = analysis_of(data)
    dimension = _geometry_dimension(data)
    if dimension is not None:
        issues += mesh_dimension_issues(data, dimension)
    issues += conflicting_condition_issues(data)
    issues += _uncovered_face_issues(data)
    for name, block in data["physics"].items():
        base = f"/physics/{escape(name)}"
        character = entries[block["type"]][CATALOG_KEY]["character"]
        if analysis not in character:
            issues.append(
                Issue(
                    "model.unsupported_analysis",
                    "/solver/time"
                    if analysis == "transient"
                    else "/solver"
                    if "solver" in data
                    else f"/physics/{escape(name)}",
                    f"{block['type']} has no {analysis} form in this schema version",
                    expected=", ".join(character),
                    found=analysis,
                    fix="remove `solver.time` for a steady run"
                    if analysis == "transient"
                    else "add `solver.time` for a transient run",
                )
            )
        if "materials" in block and ("region" in block or "material" in block):
            both = [key for key in ("region", "material") if key in block]
            issues.append(
                Issue(
                    "model.region_and_materials",
                    f"{base}/{both[0]}",
                    f"`materials` names every domain and its material, and `{'` and `'.join(both)}`"
                    " would name another",
                    found=both[0],
                    fix=f"remove `{'` and `'.join(both)}`, or `materials`",
                )
            )
        pointers = domain_pointers(base, block)
        for domain in domains_of(block):
            region(domain, "domain", pointers[domain][0])
        for n, bc in enumerate(block.get("boundary_conditions", [])):
            region(bc["boundary"], "boundary", f"{base}/boundary_conditions/{n}/boundary")
        for parameter in entries[block["type"]][CATALOG_KEY]["parameters"]:
            if analysis in parameter["required_for"] and parameter["name"] not in block:
                issues.append(
                    Issue(
                        "model.missing_parameter",
                        base,
                        f"a {analysis} {block['type']} run needs {parameter['name']!r}",
                        expected=parameter["name"],
                    )
                )
        for feature in entries[block["type"]][CATALOG_KEY].get("features", []):
            issues += _feature_issues(base, block, feature, materials)
            issues += _source_issues(base, block, feature, data["physics"], analysis)
        for n, integral in enumerate(block.get("integrals", [])):
            if integral["over"] != block["region"]:
                region(integral["over"], "boundary", f"{base}/integrals/{n}/over")
        if block["type"] == "weak_form":
            continue  # its coefficients are its own, and it has no material (ADR 0129)
        needed = {m: pointers[d][1] for d, m in domains_of(block).items()}
        for domain, material in domains_of(block).items():
            if material in materials:
                continue
            del needed[material]
            close = tuple(difflib.get_close_matches(material, sorted(materials), n=3))
            issues.append(
                Issue(
                    "reference.unknown_material",
                    pointers[domain][1],
                    f"no material named {material!r}",
                    found=material,
                    alternatives=close or tuple(sorted(materials)),
                    fix=f"did you mean `{close[0]}`?" if close else None,
                )
            )
        for material, prop in [
            (m, p)
            for m in needed
            for p in entries[block["type"]][CATALOG_KEY]["material_properties"]
        ]:
            if analysis in prop["required_for"] and prop["name"] not in materials[material]:
                near = difflib.get_close_matches(prop["name"], sorted(materials[material]), n=1)
                issues.append(
                    Issue(
                        "material.missing_property",
                        f"/materials/{escape(material)}",
                        f"material {material!r} needs {prop['name']!r} for a {analysis} "
                        f"{block['type']} run",
                        expected=prop["name"],
                        found=near[0] if near else None,
                        fix=f"rename `{near[0]}` to `{prop['name']}`" if near else None,
                    )
                )

    issues += _coupling_issues(data)
    for name, coupling in data.get("coupling", {}).items():
        region(coupling["interface"], "boundary", f"/coupling/{escape(name)}/interface")

    linear = data.get("solver", {}).get("linear", {})
    if linear.get("method") == "direct" and "preconditioner" in linear:
        issues.append(
            Issue(
                "model.conflicting_solver_settings",
                "/solver/linear/preconditioner",
                "a direct solver takes no preconditioner",
                fix="remove `preconditioner`, or set `method: iterative`",
            )
        )
    if "backend_options" in data.get("solver", {}):
        issues.append(
            Issue(
                "model.not_portable",
                "/solver/backend_options",
                "the case uses backend options, so other backends may not run it the same way",
                found=", ".join(sorted(data["solver"]["backend_options"])),
            )
        )
    return issues


THERMAL_CONDITIONS = frozenset({"temperature", "heat_flux", "convection"})
"""The boundary conditions that say what the heat does, which a thermal coupling replaces.
A flow through the same interface keeps its conditions on the velocity."""

MECHANICAL_FIELDS = frozenset({"force", "displacement"})
"""The fields a flow and a solid exchange (ADR 0125)."""

_ITERATED = ("relative_tolerance", "max_iterations", "acceleration", "relaxation")
"""The advanced settings of a coupling that only a repeated time step uses."""


def _coupling_issues(data: dict[str, Any]) -> list[Issue]:
    """Check that two physics blocks are coupled, and that the coupling can be posed (ADR 0089)."""
    blocks = data["physics"]
    couplings = data.get("coupling", {})
    taken = {name: set(blocks_taken_from(block).values()) for name, block in blocks.items()}
    sources = {source for found in taken.values() for source in found}
    linked = sources | {name for name, found in taken.items() if found}
    unknown = sources - set(blocks)  # reported where the field is taken
    if len(blocks) > 1 and not couplings and not unknown and not set(blocks) <= linked:
        return [
            Issue(
                "coupling.required",
                "/physics",
                "physics blocks need a `coupling` section, or to take a field from each other: how "
                "they act on each other",
                expected="coupling",
                found=", ".join(blocks),
                fix="add `coupling`, or run each block as a case of its own",
            )
        ]
    issues: list[Issue] = []
    for name, coupling in couplings.items():
        issues += _one_coupling(f"/coupling/{escape(name)}", coupling, data)
    return issues


def _one_coupling(base: str, coupling: dict[str, Any], data: dict[str, Any]) -> list[Issue]:
    blocks, between = data["physics"], coupling["between"]
    issues: list[Issue] = []
    unknown = [(f"{base}/between/{n}", b, blocks) for n, b in enumerate(between)]
    unknown += [
        (f"{base}/exchange/{n}/from", e["from"], between)
        for n, e in enumerate(coupling["exchange"])
    ]
    for pointer, block, known in unknown:
        if block not in known:
            issues.append(
                Issue(
                    "coupling.unknown_physics",
                    pointer,
                    f"{block!r} is not "
                    + ("a physics block" if known is blocks else "one of the blocks in `between`"),
                    found=block,
                    alternatives=tuple(known),
                )
            )
    if issues:
        return issues
    monolithic = coupling.get("strategy") == "monolithic"
    if monolithic:
        issues += _monolithic_issues(base, coupling, blocks)
    elif analysis_of(data) == "steady":
        issues.append(
            Issue(
                "coupling.time_required",
                base,
                "a coupled run steps through time, and the case has no `solver.time`",
                expected="solver.time",
                fix="add `solver.time`; a steady state is where a long enough run ends. Two "
                "`heat_transfer` blocks can also be solved at once with `strategy: monolithic`",
            )
        )
    first, second = between
    for name in between:
        if len(domains_of(blocks[name])) > 1:
            return [
                *issues,
                Issue(
                    "coupling.several_domains",
                    f"/physics/{escape(name)}/materials",
                    f"{name!r} is solved on several domains, and a coupled block on one only",
                    found=", ".join(domains_of(blocks[name])),
                ),
            ]
    regions = [next(iter(domains_of(blocks[name]))) for name in between]
    if regions[0] == regions[1]:
        issues.append(
            Issue(
                "coupling.same_region",
                f"{base}/between",
                f"{first!r} and {second!r} are on the same region, so they share no interface",
                found=regions[0],
                fix="give each block a region of its own, with the interface between them",
            )
        )
    issues += _exchange_issues(base, coupling, data)
    advanced = coupling.get("advanced", {})
    unused = [k for k in _ITERATED if k in advanced]
    if monolithic:
        issues += [
            Issue(
                "coupling.setting_not_used",
                f"{base}/advanced/{key}",
                f"`{key}` is about two solvers that exchange fields, and a monolithic coupling "
                "has one",
                found="monolithic",
                fix="remove `advanced`",
            )
            for key in advanced
        ]
    elif coupling["strength"] != "strong":
        issues += [
            Issue(
                "coupling.setting_not_used",
                f"{base}/advanced/{key}",
                f"`{key}` is about repeating a time step, and a {coupling['strength']} "
                "coupling computes each once",
                found=coupling["strength"],
                fix=f"remove `{key}`, or set `strength: strong`",
            )
            for key in unused
        ]
    elif "relaxation" in advanced and advanced.get("acceleration") == "none":
        issues.append(
            Issue(
                "coupling.setting_not_used",
                f"{base}/advanced/relaxation",
                "`relaxation` is the share of a new value taken into the next guess, and "
                "`acceleration: none` takes all of it",
                found="none",
                fix="remove `relaxation`, or choose an `acceleration`",
            )
        )
    return issues


def is_monolithic(data: dict[str, Any]) -> bool:
    """Return whether the case's coupled blocks are solved as one system (ADR 0124)."""
    return any(c.get("strategy") == "monolithic" for c in (data.get("coupling") or {}).values())


def _monolithic_issues(base: str, coupling: dict[str, Any], blocks: dict[str, Any]) -> list[Issue]:
    """Check that the coupling can be stated as one system (ADR 0124)."""
    issues = []
    if coupling["strength"] != "strong":
        issues.append(
            Issue(
                "coupling.not_monolithic",
                f"{base}/strength",
                "blocks solved as one system always act on each other fully, which is `strong`",
                expected="strong",
                found=coupling["strength"],
                fix="set `strength: strong`, or `strategy: partitioned`",
            )
        )
    others = [b for b in coupling["between"] if blocks[b]["type"] != "heat_transfer"]
    if others:
        issues.append(
            Issue(
                "coupling.not_monolithic",
                f"{base}/strategy",
                "only two `heat_transfer` blocks can be solved as one system",
                expected="heat_transfer",
                found=", ".join(f"{b}: {blocks[b]['type']}" for b in others),
                fix="set `strategy: partitioned`",
            )
        )
    return issues


def _exchange_issues(base: str, coupling: dict[str, Any], data: dict[str, Any]) -> list[Issue]:
    """Check what is exchanged, and that no block has a condition of its own in its place."""
    blocks, between = data["physics"], coupling["between"]
    exchange, strength = coupling["exchange"], coupling["strength"]
    entries = catalog_entries()
    issues: list[Issue] = []
    senders, fields = {e["from"] for e in exchange}, {e["field"] for e in exchange}
    if strength == "one_way" and len(exchange) != 1:
        expected = "one field"
    elif strength != "one_way" and (len(senders) != 2 or len(fields) != 2):
        expected = "two fields, one from each block"
    else:
        expected = ""
    if expected:
        issues.append(
            Issue(
                "coupling.invalid_exchange",
                f"{base}/exchange",
                f"a {strength} coupling exchanges {expected}",
                expected=expected,
                found=", ".join(f"{e['field']} from {e['from']}" for e in exchange),
            )
        )
    for n, item in enumerate(exchange):
        for block in between:
            kind = blocks[block]["type"]
            able = entries[kind][CATALOG_KEY]["coupling_fields"]
            if item["field"] not in able:
                issues.append(
                    Issue(
                        "coupling.unsupported_field",
                        f"{base}/exchange/{n}/field",
                        f"{block!r} is {kind}, which has no {item['field']} to exchange",
                        found=item["field"],
                        alternatives=tuple(able),
                    )
                )
    receivers = [b for b in between if senders - {b}]
    for block in receivers:
        for n, condition in enumerate(blocks[block].get("boundary_conditions", [])):
            on_it = condition["boundary"] == coupling["interface"]
            if on_it and replaced_by(fields, condition["type"]):
                issues.append(
                    Issue(
                        "coupling.condition_on_interface",
                        f"/physics/{escape(block)}/boundary_conditions/{n}",
                        f"the coupling gives {block!r} its "
                        f"{'' if fields & MECHANICAL_FIELDS else 'thermal '}condition on "
                        f"{coupling['interface']!r}, so it can have no other there",
                        found=condition["type"],
                        fix="remove the condition",
                    )
                )
    if fields & MECHANICAL_FIELDS:
        issues += _open_flow_issues(between, blocks)
    return issues


def _open_flow_issues(between: list[str], blocks: dict[str, Any]) -> list[Issue]:
    """Refuse a flow with no open boundary beside a solid (ADR 0125).

    Its pressure is known up to a constant only, and so is the force; and the solid could not
    move without changing the volume of a fluid that has none to give.
    """
    return [
        Issue(
            "coupling.closed_flow",
            f"/physics/{escape(name)}/boundary_conditions",
            f"{name!r} has no boundary with a `pressure`, so the force it exerts on a solid is "
            "known up to a constant pressure only, and the solid has no room to move",
            expected="pressure",
            fix="give one boundary a `pressure` condition",
        )
        for name in between
        if blocks[name]["type"] in FLOWS
        and all(c["type"] != "pressure" for c in blocks[name]["boundary_conditions"])
    ]


def replaced_by(fields: Iterable[str], condition: str) -> bool:
    """Return whether a field taken on the interface stands for a condition of this type."""
    return not MECHANICAL_FIELDS.isdisjoint(fields) or condition in THERMAL_CONDITIONS


def moving_interfaces(data: dict[str, Any]) -> dict[str, str]:
    """Return the interface of each block that another block moves, by the block's name."""
    return {
        block: coupling["interface"]
        for coupling in (data.get("coupling") or {}).values()
        for item in coupling["exchange"]
        for block in coupling["between"]
        if item["field"] == "displacement" and block != item["from"]
    }


def blocks_taken_from(block: dict[str, Any]) -> dict[str, str]:
    """Return the fields a physics block takes from others: the other block's name by field."""
    return {
        key: str(value["from"])
        for key, value in block.items()
        if isinstance(value, dict) and set(value) == {"from"}
    }


def _source_issues(
    base: str, block: dict[str, Any], feature: dict[str, Any], blocks: dict[str, Any], analysis: str
) -> list[Issue]:
    """Check the physics block that an optional part takes its field from (ADR 0109)."""
    name = feature["input"]
    source = blocks_taken_from(block).get(name)
    if source is None:
        return []
    pointer = f"{base}/{name}/from"
    able = [n for n, b in blocks.items() if b["type"] in feature.get("from", [])]
    if source not in able:
        kinds = " or ".join(feature.get("from", []))
        return [
            Issue(
                "reference.unknown_physics",
                pointer,
                f"{source!r} is not a {kinds} block, which computes the {name}",
                found=source,
                alternatives=tuple(able),
            )
        ]
    if analysis == "transient":
        return [
            Issue(
                "model.unsupported_analysis",
                pointer,
                f"a {block['type']} block takes the {name} of another block in a steady run only",
                expected="steady",
                found=analysis,
                fix=f"remove `solver.time`, or give the {name} as an expression in x, y, z and t",
            )
        ]
    there, here = (sorted(domains_of(b)) for b in (blocks[source], block))
    if there != here:
        return [
            Issue(
                "reference.different_region",
                pointer,
                f"{source!r} computes the {name} on another region",
                expected=", ".join(here),
                found=", ".join(there),
            )
        ]
    return []


def _feature_issues(
    base: str, block: dict[str, Any], feature: dict[str, Any], materials: dict[str, Any]
) -> list[Issue]:
    """Return what an optional part of a physics lacks: its other inputs and properties."""
    name = feature["input"]
    if name not in block:
        return [
            Issue(
                "model.unused_parameter",
                f"{base}/{other}",
                f"`{other}` has no effect without `{name}`",
                fix=f"add `{name}`, or remove `{other}`",
            )
            for other in feature["needs"]
            if other in block
        ]
    issues = [
        Issue(
            "model.missing_parameter",
            base,
            f"`{name}` needs `{other}`",
            expected=other,
        )
        for other in feature["needs"]
        if other not in block
    ]
    issues += [
        Issue(
            "material.missing_property",
            f"/materials/{escape(material)}",
            f"material {material!r} needs {prop!r}, since the case gives `{name}`",
            expected=prop,
        )
        for material in dict.fromkeys(domains_of(block).values())
        for prop in feature["material_properties"]
        if material in materials and prop not in materials[material]
    ]
    return issues


def _part_issues(geometry: Any) -> list[Issue]:
    """Check how the parts of a combined shape fit together (ADR 0117)."""
    parts = parts_of(geometry)
    issues: list[Issue] = []
    if not parts:
        return issues

    def wrong(pointer: str, message: str, expected: str, found: str, fix: str) -> None:
        issues.append(
            Issue(
                "model.parts_do_not_combine",
                f"/geometry/parts/{pointer}",
                message,
                expected=expected,
                found=found,
                fix=fix,
            )
        )

    first, operation, shape = parts[0]
    if operation != "add":
        wrong(
            f"0/{operation}",
            f"there is nothing before {first!r} to {operation} it from or with",
            "add",
            operation,
            "begin with the part the others change",
        )
    dimension = DIMENSION[shape["shape"]]
    seen: set[str] = set()
    for i, (name, operation, one) in enumerate(parts):
        if DIMENSION[one["shape"]] != dimension:
            wrong(
                f"{i}/{operation}/shape",
                f"{one['shape']} {name!r} is {DIMENSION[one['shape']]}D, and {first!r} is "
                f"{dimension}D",
                f"a {dimension}D shape",
                one["shape"],
                "use rectangles and disks, or boxes and cylinders",
            )
        if name in seen:
            wrong(
                f"{i}/name",
                f"another part is called {name!r} too",
                "a name of its own",
                name,
                "the boundaries get their names from the parts: give each part its own",
            )
        seen.add(name)
    return issues


def _extent_issues(shape: dict[str, Any], pointer: str) -> list[Issue]:
    """Check that a built-in shape, in SI, has an extent."""
    if "min" in shape:
        low, high = shape["min"], shape["max"]
        empty = [a for a, lo, hi in zip("xyz", low, high, strict=False) if not hi > lo]
        if not empty:
            return []
        found = ", ".join(empty)
        message = f"every coordinate of `max` must be greater than that of `min`; not in {found}"
    elif not float(shape["radius"]) > 0:
        found = f"{float(shape['radius']):g} m"
        message = f"the radius must be more than 0; it is {found}"
    elif shape["shape"] == "cylinder" and shape["start"] == shape["end"]:
        found = "a length of 0 m"
        message = "`start` and `end` of a cylinder must be different points"
    else:
        return []
    return [Issue("mesh.empty_shape", pointer, message, found=found)]


def _template_issues(given: dict[str, Any]) -> list[Issue]:
    """Check that the parameters of a template, in SI, make the part it describes (ADR 0123)."""
    size = {k: float(v) for k, v in given.items() if k not in ("template", "part")}
    limits: dict[str, tuple[float, str]] = {}
    if given["template"] == "plate_with_hole":
        limits["hole_radius"] = (
            min(size["width"], size["height"]) / 2,
            "half the smaller of `width` and `height`",
        )
    elif given["template"] == "l_bracket":
        shorter = min(size["height"], size["length"])
        limits["thickness"] = (shorter, "the smaller of `height` and `length`")
        limits["fillet_radius"] = (
            shorter - size["thickness"],
            "what the shorter leg has beyond the thickness",
        )
    else:
        limits["inner_radius"] = (size["outer_radius"], "`outer_radius`")
        limits["angle"] = (2 * math.pi * (1 - 1e-9), "a full turn")
    for name, value in size.items():
        unit = "rad" if name == "angle" else "m"
        below, what = limits.get(name, (math.inf, ""))
        if not 0 < value < below:
            return [
                Issue(
                    "model.template_parameter",
                    f"/geometry/{name}",
                    f"`{name}` must be more than 0" + (f" and less than {what}" if what else ""),
                    expected=f"0 < {name} < {below:g} {unit}" if what else "> 0 m",
                    found=f"{value:g} {unit}",
                )
            ]
    return []


def _geometry_dimension(data: dict[str, Any]) -> int | None:
    """Return the dimension of the mesh a case will get, when it is known before meshing."""
    return shape_dimension(data.get("geometry"))


def _z_components(node: Any, pointer: str) -> list[str]:
    """Return the pointers of the ``z`` components of the vectors in ``node``."""
    if isinstance(node, list):
        return [p for i, item in enumerate(node) for p in _z_components(item, f"{pointer}/{i}")]
    if not isinstance(node, dict) or "expression" in node:
        return []
    found = [f"{pointer}/z"] if "z" in node else []
    for key, item in node.items():
        found += _z_components(item, f"{pointer}/{escape(key)}")
    return found


def mesh_dimension_issues(data: dict[str, Any], dimension: int) -> list[Issue]:
    """Return what in a schema-valid case does not fit a mesh of ``dimension`` (2 or 3).

    A two-dimensional mesh needs ``plane`` where the physics has that option and takes
    no ``z`` components; a three-dimensional one takes no ``plane``. Checked during
    validation when the geometry fixes the dimension, and after meshing otherwise.
    """
    issues: list[Issue] = []
    entries = catalog_entries()
    for name, block in data["physics"].items():
        base = f"/physics/{escape(name)}"
        options = {o["name"] for o in entries[block["type"]][CATALOG_KEY].get("options", [])}
        if "plane" in options and dimension == 2 and "plane" not in block:
            issues.append(
                Issue(
                    "model.plane_required",
                    base,
                    f"{block['type']} on a two-dimensional mesh needs `plane`: "
                    "`stress` for a thin plate, `strain` for a long body",
                    expected="plane",
                    alternatives=("stress", "strain"),
                )
            )
        if dimension == 3 and "plane" in block:
            issues.append(
                Issue(
                    "model.plane_not_allowed",
                    f"{base}/plane",
                    "`plane` applies to two-dimensional meshes only, and the mesh is "
                    "three-dimensional",
                    fix="remove `plane`",
                )
            )
        if block["type"] == "weak_form":
            issues += size_issues(block, base, dimension)
        if dimension == 2:
            issues += [
                Issue(
                    "model.component_out_of_plane",
                    pointer,
                    "the mesh is two-dimensional, so a vector has no z component",
                    fix="remove `z`",
                )
                for pointer in _z_components(block, base)
            ]
    return issues


def conflicting_condition_issues(
    data: dict[str, Any], group: Callable[[str], object] = str
) -> list[Issue]:
    """Return the boundary conditions that fix what an earlier one fixes on the same boundary.

    A solver keeps one of two such values, so the other would be dropped silently. Loads
    on a solid are not compared: they add up. In a flow, a boundary has one
    condition on the flow and one on the heat at most. ``group`` says which names are one
    boundary: during validation the name itself, and after meshing the mesh tag, which two
    names may share.
    """
    issues: list[Issue] = []
    for name, block in data["physics"].items():
        held: dict[tuple[object, str], tuple[int, str]] = {}
        for n, condition in enumerate(block.get("boundary_conditions", [])):
            if block["type"] in FLOWS:
                on_flow = condition["type"] in FLOW_CONDITIONS
                fixed = {"flow" if on_flow else "heat"}
            elif condition["type"] in ("temperature", "value"):
                fixed = {condition["type"]}
            elif condition["type"] == "displacement":
                fixed = {"x", "y", "z"} & set(condition)
            elif condition["type"] == "symmetry":
                fixed = {"x", "y", "z"}  # its plane may hold any of them
            else:
                continue
            boundary = condition["boundary"]
            for quantity in sorted(fixed):
                first = held.setdefault((group(boundary), quantity), (n, boundary))
                if first[0] == n:
                    continue
                what = f"{quantity} displacement" if quantity in ("x", "y", "z") else quantity
                what = {"heat": "temperature or heat flux"}.get(quantity, what)
                issues.append(
                    Issue(
                        "model.conflicting_conditions",
                        f"/physics/{escape(name)}/boundary_conditions/{n}",
                        f"the {what} on {boundary!r} is already fixed by condition {first[0]}"
                        + (f", on the same boundary {first[1]!r}" if first[1] != boundary else ""),
                        found=boundary,
                        fix="keep one of the two conditions",
                    )
                )
    return issues


SOLIDS = ("linear_elasticity", "hyperelasticity", "plasticity")
"""The physics whose unknown is the displacement of a body."""

FLOWS = ("incompressible_flow", "thermal_flow")
"""Physics whose every boundary needs a condition on the flow (ADR 0083, ADR 0093)."""
FLOW_CONDITIONS = ("velocity", "slip", "pressure")


def flow_boundaries(block: dict[str, Any]) -> set[str]:
    """Return the boundaries of a flow block that have a condition on the flow."""
    conditions = block["boundary_conditions"]
    return {c["boundary"] for c in conditions if c["type"] in FLOW_CONDITIONS}


def _uncovered_face_issues(data: dict[str, Any]) -> list[Issue]:
    """Return the flow blocks that leave a face of a built-in shape without a condition.

    Flow has no default condition (ADR 0083). A region of another name may cover a face,
    which only the mesh tells, so nothing is reported when a condition uses one.
    """
    geometry = data.get("geometry")
    faces = () if parts_of(geometry) else sides(geometry)  # a part's side may be cut away
    if not faces:
        return []
    issues: list[Issue] = []
    for name, block in data["physics"].items():
        if block["type"] not in FLOWS:
            continue
        named = {c["boundary"] for c in block["boundary_conditions"]}
        covered = flow_boundaries(block) | {moving_interfaces(data).get(name, "")} - {""}
        missing = [face for face in faces if face not in covered]
        if missing and named <= set(faces):
            issues.append(
                Issue(
                    "model.boundary_without_condition",
                    f"/physics/{escape(name)}/boundary_conditions",
                    f"{block['type']} needs a condition on the flow on every boundary; "
                    "without one: " + ", ".join(missing),
                    expected=", ".join(faces),
                    found=", ".join(sorted(covered)),
                    fix=f"add a `velocity` condition on {', '.join(missing)}; "
                    "a wall at rest is `value: { x: 0 m/s }`",
                )
            )
    return issues


def _range_issues(si: dict[str, Any]) -> list[Issue]:
    """Check material properties in SI against the ranges the catalog gives them."""
    issues: list[Issue] = []
    entries = catalog_entries()
    materials = si.get("materials", {})
    checked: set[tuple[str, str]] = set()
    for block in si["physics"].values():
        for of, prop in [
            (m, p)
            for m in domains_of(block).values()
            for p in entries[block["type"]][CATALOG_KEY]["material_properties"]
        ]:
            material = materials.get(of, {})
            name, limits = prop["name"], prop.get("range")
            key = (of, name)
            if limits is None or name not in material or key in checked:
                continue
            checked.add(key)
            pointer, given = (
                f"/materials/{escape(of)}/{escape(name)}",
                material[name],
            )
            values = {pointer: given}
            if isinstance(given, dict):  # a formula is checked where it is solved
                rows = given.get("table", [])
                values = {f"{pointer}/table/{i}/1": row[1] for i, row in enumerate(rows)}
            issues += [
                out_of_range(at, prop, float(value))
                for at, value in values.items()
                if not in_range(float(value), limits)
            ]
    return issues


def out_of_range(pointer: str, prop: dict[str, Any], value: float, where: str = "") -> Issue:
    """Return the issue of a material property with a value the catalog does not allow."""
    limits = prop.get("range")
    unit = DIMENSIONS[prop["dimension"]].si_unit
    return Issue(
        "material.out_of_range",
        pointer,
        f"{prop['name']} must be {range_text(limits)}; it is {value:g}"
        + (f" {unit}" if prop["dimension"] != "dimensionless" else "")
        + where,
        expected=range_text(limits),
        found=f"{value:g}",
    )


def _variation_issues(data: dict[str, Any]) -> list[Issue]:
    """Check that each property varies only as every physics that uses it allows (ADR 0110)."""
    issues: list[Issue] = []
    entries = catalog_entries()
    allowed: dict[tuple[str, str], set[str]] = {}
    for block in data["physics"].values():
        for prop in entries[block["type"]][CATALOG_KEY]["material_properties"]:
            varies = set(prop.get("varies_with", []))
            for material in domains_of(block).values():
                key = (material, prop["name"])
                allowed[key] = allowed.get(key, varies) & varies
    for (material, name), varies in allowed.items():
        given = data.get("materials", {}).get(material, {}).get(name)
        if not isinstance(given, dict) or "value" in given:
            continue
        pointer = f"/materials/{escape(material)}/{escape(name)}"
        table = given.get("table")
        if not (varies if table is None else "temperature" in varies):
            issues.append(
                Issue(
                    "material.unsupported_variation",
                    pointer,
                    f"{name} cannot be given by a {'formula' if table is None else 'table'} here",
                    expected="a constant"
                    if not varies
                    else f"a constant, or one that varies with {' or '.join(sorted(varies))}",
                )
            )
        elif table is not None:
            try:
                temperatures = [quantity_to_si(row[0], "temperature") for row in table]
            except UnitError:
                continue  # reported with its unit
            for i, (low, high) in enumerate(pairwise(temperatures), start=1):
                if not high > low:
                    issues.append(
                        Issue(
                            "material.invalid_table",
                            f"{pointer}/table/{i}/0",
                            f"{high:g} K is not above the {low:g} K of the row before",
                            found=f"{high:g} K",
                        )
                    )
    return issues


def analysis_of(data: dict[str, Any]) -> Literal["steady", "transient"]:
    """Return whether a schema-valid case is a steady or a transient run (ADR 0055)."""
    return "transient" if "time" in data.get("solver", {}) else "steady"


def _property_variables(data: dict[str, Any], pointer: str) -> tuple[str, ...]:
    """Return the names the formula of a material property may use, by what uses it."""
    _, _, material, name = ("", *tokens(pointer))
    varies = {"position", "temperature"}
    for block in data["physics"].values():
        if material in domains_of(block).values():
            for prop in catalog_entries()[block["type"]][CATALOG_KEY]["material_properties"]:
                if prop["name"] == name:
                    varies &= set(prop.get("varies_with", []))
    return PROPERTY_VARIABLES if "temperature" in varies else PROPERTY_VARIABLES[:3]


def _expression_issues(
    data: dict[str, Any], conversions: list[ConvertedValue], result: ValidationResult
) -> list[Issue]:
    """Parse every expression; keep the trees in ``result.expressions`` (ADR 0056)."""
    issues: list[Issue] = []
    steady = analysis_of(data) == "steady"
    for conversion in conversions:
        if conversion.si_value is not None:
            continue
        pointer = conversion.pointer + "/expression"
        formula = conversion.original["expression"]
        of_material = conversion.pointer.startswith("/materials/")
        allowed = _property_variables(data, conversion.pointer) if of_material else VARIABLES
        try:
            tree = parse_expression(formula, allowed)
        except ExpressionError as err:
            issues.append(
                Issue(
                    err.code,
                    pointer,
                    f"{err.message} at column {err.column} of {formula!r}",
                    found=err.found,
                    alternatives=err.alternatives,
                )
            )
            continue
        if of_material:
            unit = conversion.original.get("temperature_unit")
            if ("T" in variables_of(tree)) != (unit is not None):
                issues.append(
                    Issue(
                        "expression.temperature_without_unit",
                        pointer,
                        f"{formula!r} uses the temperature T, and nothing says in which unit",
                        fix="add `temperature_unit`, such as degC",
                    )
                    if unit is None
                    else Issue(
                        "model.unused_parameter",
                        f"{conversion.pointer}/temperature_unit",
                        f"`temperature_unit` has no effect, since {formula!r} does not use T",
                        fix="remove `temperature_unit`",
                    )
                )
                continue
            if unit is not None:
                kelvin = unit_to_si(unit, "temperature")
                tree = in_kelvin(tree, kelvin.scale, kelvin.offset)
        if steady and "t" in variables_of(tree):
            issues.append(
                Issue(
                    "expression.time_in_steady_run",
                    pointer,
                    f"{formula!r} uses the time t, but the run is steady",
                    found="t",
                    fix="add `solver.time` for a transient run, or remove t",
                )
            )
            continue
        result.expressions[conversion.pointer] = tree
    return issues


def _shape_issues(si: dict[str, Any]) -> list[Issue]:
    """Check in SI that the mesh size is positive and a built-in shape has an extent."""
    issues: list[Issue] = []
    size = si["mesh"].get("size")
    if size is not None and not float(size) > 0:
        issues.append(
            Issue(
                "schema.out_of_range",
                "/mesh/size",
                f"the mesh size must be more than 0; it is {float(size):g} m",
                expected="more than 0",
                found=f"{float(size):g} m",
            )
        )
    for i, refinement in enumerate(si["mesh"].get("refine", [])):
        for key in ("size", "distance"):
            if not float(refinement[key]) > 0:
                issues.append(
                    Issue(
                        "schema.out_of_range",
                        f"/mesh/refine/{i}/{key}",
                        f"the {key} must be more than 0; it is {float(refinement[key]):g} m",
                        expected="more than 0",
                        found=f"{float(refinement[key]):g} m",
                    )
                )
        if float(refinement["size"]) > float(size):
            issues.append(
                Issue(
                    "schema.out_of_range",
                    f"/mesh/refine/{i}/size",
                    f"the size near {refinement['near']!r} is {float(refinement['size']):g} m, "
                    f"more than the mesh size of {float(size):g} m",
                    expected=f"at most {float(size):g} m",
                    found=f"{float(refinement['size']):g} m",
                    fix="`refine` makes elements smaller: give `mesh.size` the largest size",
                )
            )
    geometry = si.get("geometry")
    if isinstance(geometry, dict) and "shape" in geometry:
        issues += _extent_issues(geometry, "/geometry")
    if isinstance(geometry, dict) and "template" in geometry:
        issues += _template_issues(geometry)
    for i, (_, operation, shape) in enumerate(parts_of(geometry)):
        issues += _extent_issues(shape, f"/geometry/parts/{i}/{operation}")
    return issues


def _time_issues(si: dict[str, Any]) -> list[Issue]:
    """Check the time range of a case in SI."""
    time = si.get("solver", {}).get("time")
    if time is None:
        return []
    start, end, step = float(time.get("start", 0.0)), float(time["end"]), float(time["step"])
    if end <= start:
        return [
            Issue(
                "model.invalid_time_range",
                "/solver/time/end",
                f"the end time ({end:g} s) must be after the start ({start:g} s)",
                expected=f"> {start:g} s",
                found=f"{end:g} s",
            )
        ]
    if not 0 < step <= end - start:
        return [
            Issue(
                "model.invalid_time_step",
                "/solver/time/step",
                f"the time step must be positive and at most end - start ({end - start:g} s)",
                expected=f"0 < step <= {end - start:g} s",
                found=f"{step:g} s",
            )
        ]
    issues = _output_issues(time, start, end)
    yields = [n for n, b in si.get("physics", {}).items() if b["type"] == "plasticity"]
    if yields and time.get("scheme", "implicit_euler") != "implicit_euler":
        issues.append(
            Issue(
                "model.scheme_not_available",
                "/solver/time/scheme",
                "a body that yields is solved with implicit_euler only, which ends each step "
                "within the yield stress",
                found=str(time["scheme"]),
                alternatives=("implicit_euler",),
            )
        )
    if "adaptive" in time:
        return issues + _adaptive_issues(time, end - start)
    steps = (end - start) / step
    if abs(steps - round(steps)) > 1e-9 * max(1.0, steps):
        return [
            Issue(
                "model.invalid_time_step",
                "/solver/time/step",
                f"the time step ({step:g} s) does not divide the run ({end - start:g} s) "
                "into whole steps",
                expected=f"(end - start) / step a whole number; {round(steps) or 1} steps "
                f"would be {(end - start) / (round(steps) or 1):g} s",
                found=f"{steps:g} steps",
            )
        ]
    for pointer, at in _asked_times(time, start):
        steps = (at - start) / step
        if not issues and abs(steps - round(steps)) > 1e-6:
            return [
                Issue(
                    "model.invalid_output_time",
                    pointer,
                    f"no time step ends at {at:g} s: it is {steps:g} steps of {step:g} s after "
                    "the start",
                    expected="a whole number of steps",
                    found=f"{steps:g} steps",
                    fix="choose a step that reaches it, or steps that adapt (`adaptive`)",
                )
            ]
    return issues


def _asked_times(time: dict[str, Any], start: float) -> list[tuple[str, float]]:
    """Return the output and checkpoint times of a case, or the first of those at an interval."""
    found = []
    for key in TIMES:
        asked = time.get(key, {})
        if "every" in asked:
            found.append((f"/solver/time/{key}/every", start + float(asked["every"])))
        for i, at in enumerate(asked.get("times", [])):
            found.append((f"/solver/time/{key}/times/{i}", float(at)))
    return found


TIMES = {"output": "output", "checkpoints": "checkpoint"}
"""The keys of `solver.time` that choose times, and what one of theirs is called."""


def _output_issues(time: dict[str, Any], start: float, end: float) -> list[Issue]:
    """Check that the output and checkpoint times lie in the run, in order (ADR 0120)."""
    issues = []
    for key, what in TIMES.items():
        asked = time.get(key, {})
        every = asked.get("every")
        if every is not None and not 0 < float(every) <= end - start:
            issues.append(
                Issue(
                    "model.invalid_output_time",
                    f"/solver/time/{key}/every",
                    f"the time between {what}s must be positive and at most {end - start:g} s",
                    found=f"{float(every):g} s",
                )
            )
        before = -math.inf
        for i, at in enumerate(float(t) for t in asked.get("times", [])):
            if not (start <= at <= end and before < at):
                issues.append(
                    Issue(
                        "model.invalid_output_time",
                        f"/solver/time/{key}/times/{i}",
                        f"the {what} times must increase, and lie between {start:g} s and "
                        f"{end:g} s",
                        found=f"{at:g} s",
                    )
                )
                break
            before = at
    return issues


def _adaptive_issues(time: dict[str, Any], span: float) -> list[Issue]:
    """Check the limits of steps that adapt, and that the scheme allows them (ADR 0120)."""
    adaptive, step = time["adaptive"], float(time["step"])
    issues = []
    if time.get("scheme") == "bdf2":
        issues.append(
            Issue(
                "model.scheme_needs_equal_steps",
                "/solver/time/scheme",
                "bdf2 uses the two steps before, which must be as long as the new one, so its "
                "steps cannot adapt",
                found="bdf2",
                alternatives=("implicit_euler", "crank_nicolson"),
            )
        )
    if not float(adaptive["tolerance"]) > 0:
        issues.append(
            Issue(
                "schema.out_of_range",
                "/solver/time/adaptive/tolerance",
                "the tolerance must be positive",
                expected="> 0 K",
                found=f"{float(adaptive['tolerance']):g} K",
            )
        )
    shortest = float(adaptive.get("min_step", 1e-6 * span))
    longest = float(adaptive.get("max_step", span))
    if not 0 < shortest <= step <= longest:
        issues.append(
            Issue(
                "model.invalid_time_step",
                "/solver/time/step",
                f"the first step ({step:g} s) must be between the shortest ({shortest:g} s) and "
                f"the longest ({longest:g} s)",
                expected=f"{shortest:g} s <= step <= {longest:g} s",
                found=f"{step:g} s",
            )
        )
    return issues
