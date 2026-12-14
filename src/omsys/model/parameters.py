"""Parameters and ``${name}`` placeholders in case files (ADR 0063).

A case may name values once, under ``parameters``, and use them as placeholders: a
string that is exactly ``${name}`` stands for the whole value of parameter ``name``.
Placeholders stand only where the schema expects a quantity. They are replaced
after the file as written passes the schema and before everything else is checked,
so the rest of omsys sees only the resolved case, without ``parameters``.
"""

from __future__ import annotations

import copy
import dataclasses
import re
from dataclasses import dataclass, field
from typing import Any

from omsys.model.errors import Issue
from omsys.model.pointers import escape

PLACEHOLDER = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
"""A whole placeholder; anything else holding ``${`` is refused."""

PARAMETERS_KEY = "parameters"


@dataclass
class Substitution:
    """The case with its placeholders replaced, and what was replaced where."""

    data: Any
    """The resolved case, without ``parameters``."""
    issues: list[Issue] = field(default_factory=list)
    used: dict[str, str] = field(default_factory=dict)
    """The parameter name each replaced value came from, by JSON pointer."""


def substitute(case: dict[str, Any]) -> Substitution:
    """Replace every placeholder in a case that passed the schema as written."""
    parameters: dict[str, Any] = case.get(PARAMETERS_KEY) or {}
    result = Substitution(None)

    def walk(node: Any, pointer: str) -> Any:
        if isinstance(node, dict):
            return {k: walk(v, f"{pointer}/{escape(k)}") for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v, f"{pointer}/{i}") for i, v in enumerate(node)]
        if not isinstance(node, str) or "${" not in node:
            return node
        match = PLACEHOLDER.match(node)
        if match is None:
            result.issues.append(
                Issue(
                    "parameter.misplaced",
                    pointer,
                    "a placeholder must be the whole value, such as `${size}`",
                    found=node,
                    fix="give the whole value as a parameter: `${name}`, with the unit in it",
                )
            )
            return node
        name = match.group(1)
        if name not in parameters:
            result.issues.append(
                Issue(
                    "parameter.undefined",
                    pointer,
                    f"no parameter is named {name!r}",
                    found=name,
                    alternatives=tuple(sorted(parameters)),
                    fix=f"define it under `parameters`, e.g. `{name}: 1 m`"
                    if not parameters
                    else "define it under `parameters`, or use one of: "
                    + ", ".join(sorted(parameters)),
                )
            )
            return node
        result.used[pointer] = name
        return copy.deepcopy(parameters[name])

    # walk builds new mappings and lists, so the result shares nothing with ``case``.
    result.data = {k: walk(v, f"/{escape(k)}") for k, v in case.items() if k != PARAMETERS_KEY}
    for name in sorted(set(parameters) - set(result.used.values())):
        result.issues.append(
            Issue(
                "parameter.unused",
                f"/{PARAMETERS_KEY}/{escape(name)}",
                f"parameter {name!r} is not used",
                severity="warning",
                fix="remove it, or use it as `${" + name + "}`",
            )
        )
    return result


def misplaced(used: dict[str, str], quantities: set[str]) -> list[Issue]:
    """Refuse placeholders that stood anywhere but where a quantity goes."""
    return [
        Issue(
            "parameter.misplaced",
            pointer,
            f"the placeholder `${{{name}}}` stands where no quantity goes",
            found="${" + name + "}",
            fix="placeholders stand only for quantities, such as sizes, coordinates, "
            "material properties, boundary values and times",
        )
        for pointer, name in sorted(used.items())
        if pointer not in quantities
    ]


def from_parameter(issue: Issue, used: dict[str, str]) -> Issue:
    """Name the parameter behind a value an issue points at, since the file shows ``${name}``."""
    name = used.get(issue.pointer)
    if name is None or issue.code.startswith("parameter."):  # those name it already
        return issue
    return dataclasses.replace(issue, message=f"{issue.message} (from parameter {name!r})")
