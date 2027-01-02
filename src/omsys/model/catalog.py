"""The physics catalog, read from the schema (ADR 0011, ADR 0047).

Each catalog entry is a schema definition carrying an ``x-omsys-catalog``
annotation. This module reads those entries and renders their documentation, so
the schema stays the single source of both.
"""

from collections.abc import Sequence
from typing import Any

import yaml

from omsys.model.dimensions import DIMENSIONS, OF_THE_UNKNOWN
from omsys.model.schema import load_schema

CATALOG_KEY = "x-omsys-catalog"


def catalog_entries(schema: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Return the catalog entries by name, each the schema definition of its physics block."""
    schema = load_schema() if schema is None else schema
    entries: dict[str, dict[str, Any]] = {}
    for definition in schema["$defs"].values():
        if CATALOG_KEY in definition:
            entries[definition[CATALOG_KEY]["name"]] = definition
    return dict(sorted(entries.items()))


def character_of(
    physics: str, analysis: str, changing: Sequence[str] = ()
) -> dict[str, Any] | None:
    """Return a catalog entry's mathematical character for an analysis, None if it has none.

    ``changing`` names the material properties that depend on the temperature the physics
    solves for, which makes it nonlinear (ADR 0110).
    """
    found: dict[str, Any] | None = catalog_entries()[physics][CATALOG_KEY]["character"].get(
        analysis
    )
    if found is None or not changing:
        return found
    named = " and ".join(name.replace("_", " ") for name in changing)
    return found | {
        "linearity": "nonlinear",
        "symmetric": False,
        "definiteness": "indefinite",
        "notes": f"Nonlinear, since the {named} depends on the temperature. Each step of a "
        "Newton iteration solves a system that is not symmetric.",
    }


def _unit(dimension: str) -> str:
    if dimension == OF_THE_UNKNOWN:
        return "that of `quantity`"
    return f"`{DIMENSIONS[dimension].si_unit}`"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def _options(options: list[dict[str, Any]]) -> list[str]:
    """Render the options of an entry: keys taking one of a few words, not a quantity."""
    if not options:
        return []
    rows = [
        [f"`{o['name']}`", ", ".join(f"`{v}`" for v in o["values"]), o["description"]]
        for o in options
    ]
    return ["## Options", "", *_table(["Key", "Values", "Description"], rows), ""]


def _parameters(parameters: list[dict[str, Any]]) -> list[str]:
    """Render the parameters of an entry: keys of the physics block that are quantities."""
    if not parameters:
        return []
    rows = [
        [
            f"`{p['name']}`",
            p["symbol"],
            _unit(p["dimension"]),
            ", ".join(p["required_for"]) or "optional",
            p["description"],
        ]
        for p in parameters
    ]
    header = ["Key", "Symbol", "SI unit", "Needed for", "Description"]
    return ["## Parameters", "", *_table(header, rows), ""]


def _assumption_checks(checks: list[dict[str, Any]]) -> list[str]:
    """Render what of the assumptions is checked in the results (ADR 0105)."""
    if not checks:
        return []
    rows = [
        [
            f"`{c['name']}`",
            c["assumption"],
            c["measure"],
            ("at most " if c["bound"] == "at_most" else "at least ")
            + (f"{c['limit']}" if "limit" in c else f"the material's `{c['property']}`"),
            c["source"],
        ]
        for c in checks
    ]
    return [
        "Checked in the results of every run; a warning says when one may not hold:",
        "",
        *_table(["Check", "Assumption", "Measured", "Holds for", "Source of the limit"], rows),
        "",
    ]


def range_text(limits: dict[str, float] | None) -> str:
    """Render the range a material property must lie in, as in ``-1 < value < 0.5``."""
    if not limits:
        return "any"
    if "minimum" in limits:
        return f"≥ {limits['minimum']:g}"
    low, high = limits.get("exclusive_minimum"), limits.get("exclusive_maximum")
    if low is not None and high is not None:
        return f"{low:g} < value < {high:g}"
    return f"> {low:g}" if low is not None else f"< {high:g}"


def in_range(value: float, limits: dict[str, float] | None) -> bool:
    """Return whether ``value`` lies in a property's range (``minimum`` included)."""
    limits = limits or {}
    if value < limits.get("minimum", value):
        return False
    low, high = limits.get("exclusive_minimum"), limits.get("exclusive_maximum")
    return (low is None or value > low) and (high is None or value < high)


def render_entry_markdown(definition: dict[str, Any]) -> str:
    """Render the documentation page of one catalog entry as Markdown."""
    entry: dict[str, Any] = definition[CATALOG_KEY]
    name = entry["name"]
    out = [
        f"# `{name}`",
        "",
        "<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->",
        "",
        entry["summary"],
        "",
        "## Equation",
        "",
        "```text",
        entry["equation"],
        "```",
        "",
        "## Assumptions",
        "",
        *[f"- {a}" for a in entry["assumptions"]],
        "",
        *_assumption_checks(entry.get("assumption_checks", [])),
        "## Example",
        "",
        "```yaml",
        yaml.safe_dump(
            {"physics": {"body": definition["examples"][0]}},
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=None,
        ).rstrip(),
        "```",
        "",
        *_options(entry.get("options", [])),
        "## Material properties",
        "",
        *_table(
            ["Property", "Symbol", "SI unit", "Needed for", "Allowed values", "May vary with"],
            [
                [
                    f"`{p['name']}`",
                    p["symbol"],
                    _unit(p["dimension"]),
                    ", ".join(p["required_for"]) or "optional",
                    range_text(p.get("range")),
                    ", ".join(p.get("varies_with", [])) or "—",
                ]
                for p in entry["material_properties"]
            ],
        ),
        "",
        *_parameters(entry["parameters"]),
        *_features(entry.get("features", [])),
        "## Boundary conditions",
        "",
        *_table(
            ["`type`", "Condition", "Description"],
            [
                [f"`{bc['type']}`", f"`{bc['condition']}`", bc["description"]]
                for bc in entry["boundary_conditions"]
            ],
        ),
        "",
        "## Result fields",
        "",
        *_table(
            ["Field", "Symbol", "Rank", "SI unit", "Description"],
            [
                [f"`{f['name']}`", f["symbol"], f["rank"], _unit(f["dimension"]), f["description"]]
                for f in entry["fields"]
            ],
        ),
        "",
        "## Coupling fields",
        "",
        ", ".join(f"`{f}`" for f in entry["coupling_fields"]),
        "",
        "## Mathematical character",
        "",
    ]
    character: dict[str, dict[str, Any]] = entry["character"]
    rows = []
    for run, props in character.items():
        cells = [run, props["type"], props["linearity"]]
        cells.append("yes" if props["symmetric"] else "no")
        cells.append(props["definiteness"].replace("_", " "))
        cells.append(props.get("notes", ""))
        rows.append(cells)
    out += _table(["Run", "Type", "Linearity", "Symmetric", "Definiteness", "Notes"], rows)
    if balances := entry.get("balances") or [b for b in [entry.get("balance")] if b]:
        out += ["", "## Balance", ""]
    for n, balance in enumerate(balances):
        out += [
            *([""] if n else []),
            f"Checked after every run ({balance['name']} balance, in `{balance['unit']}`; "
            f"per metre of thickness in 2D): {balance['statement']}",
            "",
            "Terms: " + ", ".join(f"`{t}`" for t in balance["terms"]) + ".",
        ]
    return "\n".join(out) + "\n"


def render_catalog_index(entries: dict[str, dict[str, Any]]) -> str:
    """Render the index page listing every catalog entry."""
    out = [
        "# Physics catalog",
        "",
        "<!-- Generated from the omsys/v0.1 schema; do not edit. See ADR 0047. -->",
        "",
        "Physics available in case files under `physics.<name>.type` (ADR 0011).",
        "",
        *_table(
            ["Entry", "Summary"],
            [
                [f"[`{name}`]({name}.md)", definition[CATALOG_KEY]["summary"]]
                for name, definition in entries.items()
            ],
        ),
    ]
    return "\n".join(out) + "\n"


def _features(features: list[dict[str, Any]]) -> list[str]:
    """Return the optional parts of the physics, which a backend may not have (ADR 0108)."""
    if not features:
        return []
    return [
        "## Optional parts",
        "",
        "A backend lists those it solves under `features` in its manifest, and refuses a case "
        "that uses another.",
        "",
        *_table(
            ["Name", "Used by giving", "Also needs", "Description"],
            [
                [
                    f"`{f['name']}`",
                    f"`{f['input']}`",
                    ", ".join(
                        [f"`{n}`" for n in f["needs"]]
                        + [f"the material's `{p}`" for p in f["material_properties"]]
                    ),
                    f["description"],
                ]
                for f in features
            ],
        ),
        "",
    ]


def render_catalog_docs(schema: dict[str, Any] | None = None) -> dict[str, str]:
    """Return the catalog documentation pages by file name, index first."""
    entries = catalog_entries(schema)
    pages = {"index.md": render_catalog_index(entries)}
    for name, definition in entries.items():
        pages[f"{name}.md"] = render_entry_markdown(definition)
    return pages
