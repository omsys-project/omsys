"""The run report: Markdown and HTML generated from ``run.json`` (ADR 0039, ADR 0059).

:func:`render_report` is a pure function of the record and its pictures: the same ones
always give the same bytes. It prints only what the record holds, and every
string from the case, the backend or the engine is escaped for the format.
"""

from __future__ import annotations

import base64
import html
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from omsys.model.errors import ErrorCode, Issue, register

from . import plots

REPORT_FILES = ("report.md", "report.html")
CONVERGENCE_ROWS = 100
"""Rows kept at each end of a long convergence history; the rest are counted, not shown."""

STATUS_MEANING = {
    "invalid": "The case file did not validate, so nothing was run.",
    "refused": "Checks before the run stopped it.",
    "failed": "Meshing or the run failed.",
    "succeeded": "Results were written.",
}

# --- a small document model, rendered to Markdown and to HTML ---------------------------


@dataclass(frozen=True)
class Code:
    """Inline code: pointers, names, files and values as written."""

    text: str


Span = str | Code
Text = tuple[Span, ...]


@dataclass(frozen=True)
class Heading:
    level: int
    text: str


@dataclass(frozen=True)
class Paragraph:
    text: Text


@dataclass(frozen=True)
class Bullets:
    items: tuple[Text, ...]


@dataclass(frozen=True)
class Table:
    header: tuple[str, ...]
    rows: tuple[tuple[Text, ...], ...]


@dataclass(frozen=True)
class CodeBlock:
    text: str


@dataclass(frozen=True)
class Figure:
    """A picture file of the run, named relative to its directory (ADR 0127)."""

    file: str
    title: str
    caption: Text


Block = Heading | Paragraph | Bullets | Table | CodeBlock | Figure


def _text(*parts: Span | None) -> Text:
    return tuple(p for p in parts if p is not None and p != "")


# Markdown --------------------------------------------------------------------------------

_MD_SPECIAL = re.compile(r"([\\`*_\[\]|#!~])")


def _md_plain(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = _MD_SPECIAL.sub(r"\\\1", text)
    return "<br>".join(text.splitlines())


def _md_code(text: str, in_table: bool) -> str:
    text = " ".join(text.splitlines()) or text
    if in_table:
        text = text.replace("|", "\\|")
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") or not text.strip() else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _md_text(text: Text, in_table: bool = False) -> str:
    return "".join(
        _md_code(span.text, in_table) if isinstance(span, Code) else _md_plain(span)
        for span in text
    )


RUN_SOURCE = "run.json", "ADR 0059"
"""The record a report is generated from, and the decision that describes it."""


def _generated(source: tuple[str, str]) -> str:
    return f"<!-- Generated from {source[0]} by omsys; do not edit. See {source[1]}. -->"


def to_markdown(blocks: list[Block], source: tuple[str, str] = RUN_SOURCE) -> str:
    """Render ``blocks`` as GitHub-flavoured Markdown, generated from ``source``."""
    out = [_generated(source), ""]
    for block in blocks:
        if isinstance(block, Heading):
            out += ["#" * block.level + " " + _md_plain(block.text), ""]
        elif isinstance(block, Paragraph):
            out += [_md_text(block.text), ""]
        elif isinstance(block, Bullets):
            out += ["- " + _md_text(item) for item in block.items] + [""]
        elif isinstance(block, Table):
            out.append("| " + " | ".join(_md_plain(h) for h in block.header) + " |")
            out.append("|" + "---|" * len(block.header))
            for row in block.rows:
                out.append("| " + " | ".join(_md_text(cell, True) for cell in row) + " |")
            out.append("")
        elif isinstance(block, Figure):
            out += [f"![{_md_plain(block.title)}]({block.file})", "", _md_text(block.caption), ""]
        else:
            longest = max((len(run) for run in re.findall(r"`+", block.text)), default=0)
            fence = "`" * max(3, longest + 1)
            out += [fence + "text", block.text, fence, ""]
    return "\n".join(out).rstrip("\n") + "\n"


# HTML ------------------------------------------------------------------------------------

_STYLE = """
body { font-family: system-ui, sans-serif; line-height: 1.5; max-width: 60rem;
       margin: 2rem auto; padding: 0 1rem; }
table { border-collapse: collapse; margin: 0 0 1rem; }
th, td { border: 1px solid #8884; padding: 0.25rem 0.5rem; text-align: left;
         vertical-align: top; }
code, pre { font-family: ui-monospace, monospace; }
pre { padding: 0.5rem; border: 1px solid #8884; overflow-x: auto; }
figure { margin: 0 0 1.5rem; }
img { max-width: 100%; height: auto; background: #fff; }
@media print {
  body { max-width: none; margin: 0; font-size: 10pt; }
  h1, h2, h3 { break-after: avoid; }
  tr, figure { break-inside: avoid; }
  pre, code { white-space: pre-wrap; overflow-wrap: anywhere; }
}
""".strip()


def _html_text(text: Text) -> str:
    parts = []
    for span in text:
        escaped = html.escape(span.text if isinstance(span, Code) else span, quote=True)
        escaped = "<br>".join(escaped.splitlines())
        parts.append(f"<code>{escaped}</code>" if isinstance(span, Code) else escaped)
    return "".join(parts)


def to_html(
    blocks: list[Block],
    title: str,
    source: tuple[str, str] = RUN_SOURCE,
    pictures: dict[str, bytes] | None = None,
) -> str:
    """Render ``blocks`` as one self-contained HTML page: no scripts, no outside resources.

    ``pictures`` holds the PNG and SVG files of the figures by name. One that is missing leaves
    its caption.
    """
    out = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        _generated(source),
        f"<title>{html.escape(title)}</title>",
        f"<style>\n{_STYLE}\n</style>",
        "</head>",
        "<body>",
    ]
    for block in blocks:
        if isinstance(block, Heading):
            out.append(f"<h{block.level}>{html.escape(block.text)}</h{block.level}>")
        elif isinstance(block, Paragraph):
            out.append(f"<p>{_html_text(block.text)}</p>")
        elif isinstance(block, Bullets):
            out.append("<ul>")
            out += [f"<li>{_html_text(item)}</li>" for item in block.items]
            out.append("</ul>")
        elif isinstance(block, Table):
            out.append("<table>")
            cells = "".join(f"<th>{html.escape(h)}</th>" for h in block.header)
            out.append(f"<thead><tr>{cells}</tr></thead>")
            out.append("<tbody>")
            for row in block.rows:
                out.append("<tr>" + "".join(f"<td>{_html_text(c)}</td>" for c in row) + "</tr>")
            out.append("</tbody>")
            out.append("</table>")
        elif isinstance(block, Figure):
            out.append("<figure>")
            data = (pictures or {}).get(block.file)
            if data is not None:
                inside = base64.b64encode(data).decode("ascii")
                alt = html.escape(block.title)
                kind = "svg+xml" if block.file.endswith(".svg") else "png"
                out.append(f'<img src="data:image/{kind};base64,{inside}" alt="{alt}">')
            out.append(f"<figcaption>{_html_text(block.caption)}</figcaption>")
            out.append("</figure>")
        else:
            out.append(f"<pre><code>{html.escape(block.text)}</code></pre>")
    out += ["</body>", "</html>"]
    return "\n".join(out) + "\n"


# --- values as the record holds them -----------------------------------------------------


def number(value: Any) -> str:
    """Write a number exactly as the record holds it (shortest round-trip form)."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float):
        return repr(value)
    return str(value)


_MEASURED = {
    "linear": "Each row is one linear solve. Its residual is the relative residual "
    "‖b - A x‖ / ‖b‖ of the assembled system after the solve.",
    "nonlinear": "Each row is one equation of a segregated solver, which solves them in turn "
    "until they agree. Its residual is the equation's at the start of the last iteration, "
    "before it was solved again, as the engine normalises it.",
}
"""What the residuals of a convergence history are, by their ``measure`` (ADR 0084)."""


def _residual(value: Any) -> str:
    return "not finite" if value is None else number(value)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=False)


def _as_written(value: Any) -> Text:
    if isinstance(value, str):
        return (Code(value),)
    if isinstance(value, dict) and isinstance(value.get("expression"), str):
        unit = value.get("unit")
        return _text(Code(value["expression"]), f" in {unit}" if isinstance(unit, str) else None)
    if isinstance(value, int | float) and not isinstance(value, bool):
        return (Code(number(value)),)
    return (Code(_json(value)),)


def _setting(value: Any) -> Text:
    return (Code(value if isinstance(value, str) else _json(value)),)


def _flatten(settings: dict[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    rows: list[tuple[str, Any]] = []
    for key, value in settings.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict) and value:
            rows += _flatten(value, name + ".")
        else:
            rows.append((name, value))
    return rows


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


def _or_dash(value: Any) -> Text:
    return ("—",) if value is None or value == "" else (str(value),)


# --- the report --------------------------------------------------------------------------


def _summary(record: dict[str, Any]) -> list[Block]:
    case = record["case"]
    status = record["status"]
    rows: list[tuple[Text, ...]] = [
        (("Status",), (Code(status),)),
        (("Analysis",), _or_dash(record["analysis"])),
        (("Case file",), (Code(case["file"]),)),
        (("Case file SHA-256",), (Code(case["sha256"]),)),
        (("Schema",), (Code(case["schema"]),) if case["schema"] else ("—",)),
        (("Case hash",), (Code(case["hash"]),) if case["hash"] else ("—",)),
        (("omsys",), (Code(record["omsys"]),)),
        (("Record",), (Code(record["record"]),)),
    ]
    errors = sum(1 for i in record["issues"] if i["severity"] == "error")
    warnings = len(record["issues"]) - errors
    return [
        Paragraph((STATUS_MEANING.get(status, ""),)),
        Table(("Item", "Value"), tuple(rows)),
        Paragraph((f"{_count(errors, 'error')} and {_count(warnings, 'warning')}; see Issues.",)),
    ]


def _problem(record: dict[str, Any]) -> list[Block]:
    """Say what was solved, for a person to compare with what was meant (ADR 0104)."""
    blocks: list[Block] = [Heading(2, "The problem solved")]
    problem = record.get("problem")
    if not problem:
        return [*blocks, Paragraph(("Not known: the run did not get as far as a mesh.",))]
    return [
        *blocks,
        Paragraph(
            (
                "Written from the case. Compare it with what was meant."
                if plots.is_system(record)
                else "Written from the case and the mesh. Compare it with what was meant: "
                "a load on the wrong boundary shows in its total.",
            )
        ),
        Bullets(tuple(_marked(line) for line in problem["statement"])),
    ]


def _marked(line: str) -> Text:
    """Return a sentence with its parts between backticks as code."""
    return tuple(
        Code(part) if n % 2 else part for n, part in enumerate(line.split("`")) if part or n % 2
    )


def _issues(record: dict[str, Any]) -> list[Block]:
    blocks: list[Block] = [Heading(2, "Issues")]
    issues = record["issues"]
    if not issues:
        return [*blocks, Paragraph(("No errors or warnings.",))]
    rows: list[tuple[Text, ...]] = []
    for issue in issues:
        detail: list[Span] = [issue["message"]]
        if "expected" in issue:
            detail += ["; expected ", Code(issue["expected"])]
        if "found" in issue:
            detail += ["; found ", Code(issue["found"])]
        if issue.get("alternatives"):
            detail.append("; accepted: ")
            for n, alternative in enumerate(issue["alternatives"]):
                detail += [", " if n else "", Code(alternative)]
        where: Text = (Code(issue["pointer"]),) if issue["pointer"] else ("whole case",)
        if "line" in issue:
            where = (*where, f", line {issue['line']}")
        rows.append(
            (
                (issue["severity"],),
                (Code(issue["code"]),),
                where,
                _text(*detail),
                _or_dash(issue.get("fix")),
            )
        )
    return [*blocks, Table(("Severity", "Code", "Where", "Message", "Fix"), tuple(rows))]


def _formulation(record: dict[str, Any]) -> list[Block]:
    blocks: list[Block] = [Heading(2, "Formulation")]
    formulation = record["formulation"]
    if not formulation:
        return [*blocks, Paragraph(("Not known: the case did not validate.",))]
    analysis = record["analysis"]
    of_system = plots.is_system(record)
    blocks.append(
        Paragraph(("The equations of the case, with the values in SI.",))
        if of_system
        else Paragraph(
            (
                "Each physics block as the physics catalog stated it when the run started. "
                f"Mathematical character for a {analysis} run.",
            )
        )
    )
    for name, entry in formulation.items():
        blocks += [
            Heading(3, f"{name} ({entry['physics']})"),
            Paragraph((entry["summary"],)),
            CodeBlock(entry["equation"]),
            Paragraph(("Assumptions:",)),
            Bullets(tuple((a,) for a in entry["assumptions"])),
        ]
        character = record["character"].get(name)
        if character is not None:
            blocks.append(
                Table(
                    ("Type", "Linearity", "Symmetric", "Definiteness", "Notes"),
                    (
                        (
                            (character["type"],),
                            (character["linearity"],),
                            (number(character["symmetric"]),),
                            (character["definiteness"].replace("_", " "),),
                            _or_dash(character.get("notes")),
                        ),
                    ),
                )
            )
    return blocks


def _inputs(record: dict[str, Any]) -> list[Block]:
    case = record["case"]
    blocks: list[Block] = [Heading(2, "Inputs")]
    if not case["values"]:
        blocks.append(Paragraph(("No values: the case did not validate.",)))
    else:
        blocks.append(
            Paragraph(
                (
                    "Every quantity and expression as written and as the backend received it, "
                    "in SI. An expression is converted by its scale and offset.",
                )
            )
        )
        rows: list[tuple[Text, ...]] = []
        for value in case["values"]:
            conversion = f"× {number(value['scale'])}"  # noqa: RUF001
            if value["offset"]:
                conversion += f" + {number(value['offset'])}"
            si: Text = ("expression",) if value["si"] is None else (Code(number(value["si"])),)
            rows.append(
                (
                    (Code(value["pointer"]),),
                    _as_written(value["as_written"]),
                    si,
                    (Code(value["si_unit"]),),
                    (conversion,),
                    (value["dimension"],),
                )
            )
        blocks.append(
            Table(
                ("Pointer", "As written", "SI value", "SI unit", "Conversion", "Dimension"),
                tuple(rows),
            )
        )
    if case["inputs"]:
        blocks.append(
            Table(
                ("Pointer", "File", "SHA-256"),
                tuple(
                    (
                        (Code(item["pointer"]),),
                        (Code(item["file"]),),
                        (Code(item["sha256"]),) if item["sha256"] else ("not found",),
                    )
                    for item in case["inputs"]
                ),
            )
        )
    return blocks


def _component(component: dict[str, Any]) -> Text:
    engine = component.get("engine")
    return _text(
        Code(component["name"]),
        f" {component['version']}",
        f", engine {engine}" if engine else None,
        f", contract {component['contract']}, environment ",
        Code(component["environment"]),
    )


def _measure(region: dict[str, Any], dimension: int) -> str:
    """Return a region's length, area or volume with its unit (ADR 0102)."""
    measure = region.get("measure")
    if measure is None:
        return "—"
    power = dimension - (region["kind"] == "boundary")
    return f"{measure:.6g} " + {1: "m", 2: "m²", 3: "m³"}[power]


def _point(coordinates: list[float] | None) -> str:
    return "—" if coordinates is None else "(" + ", ".join(f"{c:.6g}" for c in coordinates) + ")"


def _mesh(record: dict[str, Any]) -> list[Block]:
    mesh = record["mesh"]
    blocks: list[Block] = [Heading(2, "Mesh")]
    if mesh is None:
        return [*blocks, Paragraph(("No mesh was made.",))]
    blocks += [
        Table(
            ("Item", "Value"),
            (
                (("Mesher",), _component(mesh["mesher"])),
                (("File",), (Code(mesh["file"]),)),
                (("Format",), (mesh["format"],)),
                (("Dimension",), (number(mesh["dimension"]),)),
                (("Nodes",), (number(mesh["nodes"]),)),
                (("Cells",), (number(mesh["cells"]),)),
            ),
        ),
    ]
    if mesh["regions"]:
        blocks.append(
            Table(
                ("Region", "Kind", "Tag", "Size", "Elements", "From (m)", "To (m)"),
                tuple(
                    (
                        (Code(name),),
                        (region["kind"],),
                        (number(region["tag"]),),
                        (_measure(region, mesh["dimension"]),),
                        _or_dash(region.get("elements")),
                        (_point(region.get("low")),),
                        (_point(region.get("high")),),
                    )
                    for name, region in mesh["regions"].items()
                ),
            )
        )
    shapes = {n: r["quality"] for n, r in mesh["regions"].items() if r.get("quality")}
    if shapes:
        threshold = number(next(iter(shapes.values()))["threshold"])
        blocks += [
            Paragraph(
                (
                    "Shape of the elements, from 0 for a flat one to 1 for a regular one. "
                    f"Below {threshold} an element is badly shaped.",
                )
            ),
            Table(
                ("Region", "Lowest", "5 % are below", "Median", f"Elements below {threshold}"),
                tuple(
                    (
                        (Code(name),),
                        *((f"{q[key]:.3g}",) for key in ("minimum", "percentile_5", "median")),
                        (number(q["poor"]),),
                    )
                    for name, q in shapes.items()
                ),
            ),
        ]
    if mesh.get("refinements"):  # records before ADR 0101 have none
        blocks.append(
            Table(
                ("Finer near", "Size (m)", "Over a distance of (m)", "Mean edge in the mesh (m)"),
                tuple(
                    (
                        (Code(r["near"]),),
                        (number(r["size"]),),
                        (number(r["distance"]),),
                        (number(r["edge"]),),
                    )
                    for r in mesh["refinements"]
                ),
            )
        )
    return blocks


def _selection(record: dict[str, Any]) -> list[Block]:
    """How ``--backend auto`` chose: the rules, each backend's answer (ADR 0079)."""
    selection = record.get("selection")
    if selection is None:
        return []
    blocks: list[Block] = [
        Heading(3, "Backend choice"),
        Paragraph(
            (
                "omsys chose the backend (",
                Code("--backend auto"),
                "): ",
                selection["reason"],
                ". Each rule, in order, rules out the backends that fail it:",
            )
        ),
        Bullets(tuple((Code(r["rule"]), f": {r['statement']}") for r in selection["rules"])),
    ]
    rows = []
    for c in selection["candidates"]:
        codes = sorted({i["code"] for i in c["issues"] if i["severity"] == "error"})
        said: Text = (c["reason"],) if c["reason"] else (_text(*_codes(codes)) or ("—",))
        rule: Text = (Code(c["rule"]),) if c["rule"] else ("—",)
        rows.append(((Code(c["name"]),), (c["status"],), rule, said))
    blocks.append(Table(("Backend", "Status", "Ruled out by", "Answer"), tuple(rows)))
    return blocks


def _continued(record: dict[str, Any]) -> list[Block]:
    """Say which runs the result came from, when this one continued another (ADR 0134)."""
    runs = record.get("continues")
    if not runs:
        return []
    return [
        Heading(3, "Continued run"),
        Paragraph(
            (
                f"This run started at {number(runs[-1]['until'])} s from the checkpoint of "
                "another, on the same mesh. Its results and the checks of this report are from "
                "that time on.",
            )
        ),
        Table(
            ("Run before", "Until (s)", "Engine", "SHA-256 of its record"),
            tuple(
                (
                    (Code(r["directory"] or "on another drive"),),
                    (number(r["until"]),),
                    (r["engine"],),
                    (Code(r["record_sha256"]),),
                )
                for r in runs
            ),
        ),
    ]


def _choices(record: dict[str, Any]) -> list[Block]:
    """Show the solver settings omsys chose and every attempt to solve (ADR 0080)."""
    blocks: list[Block] = []
    choices = record.get("choices")
    if choices is not None:
        blocks += [
            Heading(3, "Solver choices"),
            Paragraph(
                (
                    "Where the case leaves a setting out, omsys chose it (",
                    choices["chosen_by"],
                    "): ",
                    choices["reason"],
                    ". The settings above say which the backend applied, with ",
                    Code("chosen_by"),
                    ".",
                )
            ),
        ]
    attempts = record.get("attempts")
    if attempts:
        rows = []
        for a in attempts:
            method = (a["choices"] or {}).get("linear_method")
            codes = sorted({i["code"] for i in a["issues"] if i["severity"] == "error"})
            rows.append(
                (
                    (str(a["attempt"]),),
                    (Code(a["backend"]),),
                    (method or "—",),
                    (a["status"],),
                    _text(*_codes(codes)) or ("—",),
                )
            )
        blocks += [
            Heading(3, "Attempts"),
            Paragraph(
                (
                    "With ",
                    Code("--retry-alternatives"),
                    ", each attempt to solve. The run's results and issues are the last attempt's.",
                )
            ),
            Table(("Attempt", "Backend", "Linear method", "Status", "Errors"), tuple(rows)),
        ]
    return blocks


def _codes(codes: list[str]) -> list[Span]:
    spans: list[Span] = []
    for n, code in enumerate(codes):
        spans += [", " if n else "", Code(code)]
    return spans


def _backend(record: dict[str, Any]) -> list[Block]:
    backend = record["backend"]
    blocks: list[Block] = [Heading(2, "Backend and settings")]
    if backend is None:
        return [*blocks, Paragraph(("No backend was reached.",)), *_selection(record)]
    methods: list[Span] = []
    for n, method in enumerate(backend["methods"]):
        methods += [", " if n else "", Code(method)]
    blocks.append(
        Table(
            ("Item", "Value"),
            (
                (("Backend",), _component(backend)),
                (("Methods",), _text(*methods) or ("—",)),
            ),
        )
    )
    settings = _flatten(backend["settings"])
    if settings:
        blocks += [
            Paragraph(
                (
                    "The settings the backend applied, as it names them, including the defaults "
                    "it chose. Where the backend records who chose a setting, it shows as ",
                    Code("chosen_by"),
                    ".",
                )
            ),
            Table(
                ("Setting", "Value"),
                tuple(((Code(name),), _setting(value)) for name, value in settings),
            ),
        ]
    else:
        blocks.append(Paragraph(("The backend recorded no settings.",)))
    if backend["native"]:
        blocks += [
            Paragraph(("Native case files:",)),
            Bullets(tuple((Code(path),) for path in backend["native"])),
        ]
    return blocks + _continued(record) + _choices(record) + _selection(record)


_RESIDUALS: Text = (
    "The residual of each solve, in the order they were made. One that is 0 or not finite "
    "leaves a gap.",
)


def _convergence(record: dict[str, Any]) -> list[Block]:
    diagnostics = record["diagnostics"]
    blocks: list[Block] = [Heading(2, "Convergence")]
    if diagnostics is None:
        return [*blocks, Paragraph(("No diagnostics: the backend did not run.",))]
    converged = diagnostics["converged"]
    said = "not reported" if converged is None else number(converged)
    blocks.append(Paragraph(("Converged: ", Code(said), ".")))
    dofs = diagnostics.get("dofs") or {}
    if dofs:
        blocks.append(
            Table(
                ("System", "Unknowns"),
                tuple(((Code(name),), (number(count),)) for name, count in dofs.items()),
            )
        )
    history = diagnostics["convergence"]
    if not history:
        blocks.append(Paragraph(("The backend recorded no convergence history.",)))
    else:
        blocks.extend(
            Paragraph((_MEASURED[measure],))
            for measure in dict.fromkeys(row.get("measure", "linear") for row in history)
        )
        if plots.convergence(record) is not None:
            blocks.append(Figure(plots.CONVERGENCE, "Residuals", _RESIDUALS))
        timed = any(row.get("time") is not None for row in history)
        named = any(row.get("system") is not None for row in history)
        header = (
            *(("System",) if named else ()),
            "Iteration",
            *(("Time (s)",) if timed else ()),
            "Residual",
        )
        shown = history
        omitted = 0
        if len(history) > 2 * CONVERGENCE_ROWS:
            shown = history[:CONVERGENCE_ROWS] + history[-CONVERGENCE_ROWS:]
            omitted = len(history) - len(shown)
        rows: list[tuple[Text, ...]] = []
        for n, row in enumerate(shown):
            if omitted and n == CONVERGENCE_ROWS:
                gap = (f"{omitted} rows not shown; see run.json",)
                rows.append((gap, *((("…",),) * (len(header) - 1))))
            cells: list[Text] = []
            if named:
                system = row.get("system")
                cells.append(("—",) if system is None else (Code(system),))
            cells.append((number(row["iteration"]),))
            if timed:
                cells.append(_or_dash(None if row.get("time") is None else number(row["time"])))
            cells.append((_residual(row["residual"]),))
            rows.append(tuple(cells))
        blocks.append(Table(header, tuple(rows)))
    if diagnostics["messages"]:
        blocks += [
            Heading(3, "Engine messages"),
            Table(
                ("Severity", "Message"),
                tuple(((m["severity"],), (m["text"],)) for m in diagnostics["messages"]),
            ),
        ]
    return blocks


CHECKS = {
    "case": "Case validation: schema, units, model rules and expressions",
    "before_run": "Before the run: limits, the backend's capabilities and its own checks",
    "mesh": "The mesh against the backend's capabilities",
    "results": "Result files exist and use the catalog's field names",
    "post_solve": "After the solve: convergence, and the balance of each physics block",
}


def _checks(record: dict[str, Any]) -> list[Block]:
    made = record["checks"]
    return [
        Heading(2, "Checks"),
        Paragraph(("The checks omsys made in this run; anything they found is under Issues.",)),
        Table(
            ("Check", "Made"),
            tuple(((text,), ("yes" if name in made else "no",)) for name, text in CHECKS.items()),
        ),
        *_post_solve(record),
        *_assumptions(record),
    ]


def _credibility(record: dict[str, Any]) -> list[Block]:
    """Say what is known of the result, and what nobody checked (ADR 0107)."""
    made = record.get("credibility")
    if not made:
        return []
    return [
        Heading(2, "What is known of this result"),
        Paragraph(
            (
                "What was checked, and what was not. The checks are of the solve: whether the "
                "equations were solved well for the problem as it was put. Whether the model and "
                "its data fit the real object is another question, and only measured data can "
                "answer it.",
            )
        ),
        Table(
            ("Check", "Of", "Status", "Why"),
            tuple(
                (
                    (line["check"].replace("_", " "),),
                    ("—",) if line["subject"] is None else (Code(line["subject"]),),
                    (line["status"].replace("_", " "),),
                    _marked(line["reason"])
                    if line["source"] is None
                    else (*_marked(line["reason"] + "; see "), Code(line["source"])),
                )
                for line in made
            ),
        ),
    ]


def _assumptions(record: dict[str, Any]) -> list[Block]:
    """Say which assumptions of the model the results bear out (ADR 0105)."""
    made = record.get("assumptions")
    if not made:
        return []
    return [
        Heading(3, "The model's assumptions"),
        Paragraph(
            (
                "Whether the results stay where the model is valid. This judges the model and "
                "not the solve; an assumption that is not here cannot be checked in the results.",
            )
        ),
        Table(
            ("Assumption", "Physics", "Status", "Reason", "Source of the limit"),
            tuple(
                (
                    (a["assumption"].replace("_", " "),),
                    (Code(a["physics"]),),
                    (a["status"].replace("_", " "),),
                    _marked(a["reason"]),
                    _marked(a["source"]),
                )
                for a in made
            ),
        ),
    ]


def _post_solve(record: dict[str, Any]) -> list[Block]:
    checks = record.get("post_solve")
    if checks is None:
        return [Paragraph(("No checks after the solve: the run did not get that far.",))]
    if not checks:
        return [Paragraph(("The checks after the solve stopped; the reason is under Issues.",))]
    blocks: list[Block] = [
        Heading(3, "After the solve"),
        Table(
            ("Check", "Physics", "Status", "Reason"),
            tuple(
                (
                    (c["check"],),
                    ("—",) if c["physics"] is None else (Code(c["physics"]),),
                    (c["status"].replace("_", " "),),
                    (c["reason"],),
                )
                for c in checks
            ),
        ),
    ]
    for c in checks:
        if c["check"] != "balance" or "terms" not in c:
            continue
        blocks.append(
            Paragraph(
                (
                    f"The {c['quantity']} balance of ",
                    Code(c["physics"]),
                    f", in {c['unit']}"
                    + ("" if c.get("time") is None else f" at t = {number(c['time'])} s")
                    + (
                        WEIGHTED
                        if c["quantity"] != "mass" and "mesh_error" in c
                        else ": what each load and condition"
                        + (
                            " and the storage"
                            if any(t["term"] == "storage" for t in c["terms"])
                            else ""
                        )
                        + " adds to the body. The sum is the imbalance; it passes up to the "
                        "tolerance times the sum of the sizes of the terms, plus each load's "
                        "dependence on the quadrature rule."
                    ),
                )
            )
        )
        rows: list[tuple[Text, ...]] = [
            (
                (t["term"],),
                ("—",) if t["condition"] is None else (Code(t["condition"]),),
                (", ".join(number(v) for v in t["values"]),),
            )
            for t in c["terms"]
        ]
        rows.append(
            (
                ("imbalance",),
                (f"relative {number(c['relative'])}; at most {number(c['allowed'])} passes",),
                (", ".join(number(v) for v in c["imbalance"]),),
            )
        )
        blocks.append(Table(("Term", "Condition", "Values"), tuple(rows)))
    return blocks


WEIGHTED = (
    ": the terms of its equation, integrated over the domain with a weight that is 0 on the "
    "boundary. The sum is the imbalance; it passes up to the tolerance times the integral of "
    "the sizes of the terms."
)

IN_TURN = (
    "The blocks are solved one after the other, each with the fields it takes from those "
    "before it. Each has a run directory of its own, whose report holds its mesh, backend, "
    "convergence and checks."
)


def _block_table(record: dict[str, Any]) -> Block:
    return Table(
        ("Physics", "Status", "Backend", "Cells", "Run directory"),
        tuple(
            (
                (Code(name),),
                (Code(block["status"]),),
                (Code(block["backend"]),) if block["backend"] else ("—",),
                _or_dash(block["mesh"] and number(block["mesh"]["cells"])),
                (Code(block["directory"]),),
            )
            for name, block in record["blocks"].items()
        ),
    )


def _coupling(record: dict[str, Any]) -> list[Block]:
    """Show how the blocks of the case were solved, and where each one's run is."""
    coupling = record["coupling"]
    if coupling is not None and coupling["strategy"] == "monolithic":
        first, second = coupling["between"]
        return [
            Heading(2, "Coupling"),
            Paragraph(
                (
                    "One solver solved ",
                    Code(first),
                    " and ",
                    Code(second),
                    " as one system, joined on ",
                    Code(coupling["interface"]),
                    ". They share the results, and the balance is that of both together.",
                )
            ),
        ]
    if coupling is None:
        return [Heading(2, "Physics blocks"), Paragraph((IN_TURN,)), _block_table(record)]
    blocks: list[Block] = [
        Heading(2, "Coupling"),
        Paragraph(
            (
                "Two solvers ran at the same time and exchanged fields on ",
                Code(coupling["interface"]),
                " through preCICE. Each physics block has a run directory of its own, whose "
                "report holds its mesh, backend, convergence and checks.",
            )
        ),
        _block_table(record),
        Table(
            ("Field", "From", "To"),
            tuple(
                ((Code(e["field"]),), (Code(e["sender"]),), (Code(e["receiver"]),))
                for e in coupling["exchange"]
            ),
        ),
    ]
    counts = (
        ("Strength", coupling["strength"]),
        ("Time steps", coupling["steps"]),
        ("Time steps done", coupling["steps_done"]),
        ("Solves of each block", coupling["iterations"]),
        ("Most solves in a time step", coupling["most_iterations"]),
        ("Time steps not converged", coupling["steps_not_converged"]),
    )
    rows = tuple(((item,), _or_dash(None if v is None else number(v))) for item, v in counts)
    settings = _flatten(coupling["settings"])
    return [
        *blocks,
        Table(("Item", "Value"), rows),
        Table(
            ("Setting", "Value"),
            tuple(((Code(name),), _setting(value)) for name, value in settings),
        ),
    ]


def _results(record: dict[str, Any]) -> list[Block]:
    blocks: list[Block] = [Heading(2, "Results")]
    if not record["results"]:
        return [*blocks, Paragraph(("No result files.",))]
    rows: list[tuple[Text, ...]] = []
    for result in record["results"]:
        for field in result["fields"] or [None]:
            if field is None:
                rows.append(
                    ((Code(result["file"]),), (result["format"],), ("—",), ("—",), ("—",), ("—",))
                )
                continue
            rows.append(
                (
                    (Code(result["file"]),),
                    (result["format"],),
                    (Code(field["name"]),),
                    (field["physics"],),
                    (field["location"],),
                    (Code(field["unit"]),),
                )
            )
    return [
        *blocks,
        Table(("File", "Format", "Field", "Physics", "Location", "SI unit"), tuple(rows)),
    ]


def _states(record: dict[str, Any]) -> list[Block]:
    """Plot the states of a dynamic system over the time (ADR 0131)."""
    shown = plots.states(record)
    if not shown:
        return []
    count = sum(len(r["fields"]) for r in record["results"])
    more = (
        [Paragraph((f"The first {len(shown)} of {count} states.",))] if count > len(shown) else []
    )
    figures = [
        Figure(s["file"], s["name"], _text(Code(s["name"]), " over the time.")) for s in shown
    ]
    return [Heading(2, "States"), *more, *figures]


def _pictures(record: dict[str, Any]) -> list[Block]:
    """Show the fields; a record of several blocks has none of its own (ADR 0127)."""
    pictures = record.get("pictures")
    if pictures is None:
        return []
    blocks: list[Block] = [Heading(2, "Pictures")]
    for p in pictures["drawn"]:
        of = "" if p["component"] == "value" else f", {p['component']}"
        name = f"{p['field']}{of}"
        seen = {
            "plane": "",
            "outside": ", seen from outside",
            "inside": ", with the cells of the nearer half taken away",
        }[p["view"]]
        when = f" at {number(p['time'])} s" if record["analysis"] == "transient" else ""
        scale = " The two directions are drawn to different scales." if p["stretched"] else ""
        caption = _text(
            f"{name}{when}{seen}: from ",
            Code(f"{number(p['low'])} {p['unit']}"),
            " (dark) to ",
            Code(f"{number(p['high'])} {p['unit']}"),
            f" (light).{scale}",
        )
        blocks.append(Figure(p["file"], f"{name}{seen}", caption))
    if pictures["left_out"]:
        items = (_text(Code(f["field"]), f": {f['reason']}") for f in pictures["left_out"])
        blocks += [Paragraph(("Not drawn:",)), Bullets(tuple(items))]
    return blocks


def _environments(record: dict[str, Any]) -> list[Block]:
    blocks: list[Block] = [Heading(2, "Environments")]
    if not record["environments"]:
        return [*blocks, Paragraph(("No environment was described.",))]
    return [
        *blocks,
        Table(
            ("Name", "Python", "Platform", "Packages", "Package list", "SHA-256"),
            tuple(
                (
                    (Code(e["name"]),),
                    (e["python"],),
                    (e["platform"],),
                    (number(e["packages"]),),
                    (Code(e["file"]),),
                    (Code(e["sha256"]),),
                )
                for e in record["environments"]
            ),
        ),
    ]


def _steps(record: dict[str, Any]) -> list[Block]:
    blocks: list[Block] = [Heading(2, "Steps")]
    if not record["steps"]:
        return [*blocks, Paragraph(("No steps ran.",))]
    return [
        *blocks,
        Paragraph(("Grouped by role, each group in the order run.",)),
        Table(
            ("Environment", "Step", "Exit code", "Log"),
            tuple(
                (
                    (Code(s["environment"]),),
                    (Code(s["step"]),),
                    ("stopped by omsys; see Issues",)
                    if s["exit_code"] is None
                    else (number(s["exit_code"]),),
                    (Code(s["log"]),),
                )
                for s in record["steps"]
            ),
        ),
    ]


def _timing(record: dict[str, Any]) -> list[Block]:
    volatile = record["volatile"]
    blocks: list[Block] = [
        Heading(2, "Timing"),
        Paragraph(("These values differ between runs of the same case.",)),
        Table(
            ("Item", "Value"),
            (
                (("Started",), (volatile["started"],)),
                (("Finished",), (volatile["finished"],)),
                (("Seconds",), (number(volatile["seconds"]),)),
            ),
        ),
    ]
    if volatile["timings"]:
        blocks.append(
            Table(
                ("Engine phase", "Seconds"),
                tuple(((name,), (number(s),)) for name, s in volatile["timings"].items()),
            )
        )
    seconds = volatile.get("steps", [])
    if seconds and len(seconds) == len(record["steps"]):
        blocks.append(
            Table(
                ("Step", "Seconds"),
                tuple(
                    ((Code(step["step"]),), (number(s),))
                    for step, s in zip(record["steps"], seconds, strict=True)
                ),
            )
        )
    if volatile["results"]:
        blocks.append(
            Table(
                ("Result file", "Bytes", "SHA-256"),
                tuple(
                    ((Code(r["file"]),), (number(r["bytes"]),), (Code(r["sha256"]),))
                    for r in volatile["results"]
                ),
            )
        )
    return blocks


def report_blocks(record: dict[str, Any]) -> tuple[str, list[Block]]:
    """Return the report's title and its blocks."""
    title = f"Run report: {Path(record['case']['file']).name}"
    coupled = bool(record.get("blocks"))
    blocks: list[Block] = [Heading(1, title)]
    for section in (
        _problem,
        _summary,
        _issues,
        _credibility,
        _formulation,
        _inputs,
        *((_coupling,) if coupled or record["coupling"] else ()),
        *(() if coupled or plots.is_system(record) else (_mesh,)),
        *(() if coupled else (_backend, _convergence, _checks)),
        _results,
        _pictures,
        _states,
        _environments,
        _steps,
        _timing,
    ):
        blocks += section(record)
    return title, blocks


@dataclass(frozen=True)
class Report:
    """The run report in its two forms."""

    markdown: str
    html: str


def render_report(record: dict[str, Any], pictures: dict[str, bytes] | None = None) -> Report:
    """Render the report of a run from its record and its picture files, by name.

    The same record and pictures give the same bytes.
    """
    title, blocks = report_blocks(record)
    return Report(to_markdown(blocks), to_html(blocks, title, pictures=pictures))


class RecordUnreadable(Exception):
    """``run.json`` is missing, unreadable or not an ``omsys-run/v1`` record."""

    def __init__(self, issue: Issue) -> None:
        """Carry ``issue``."""
        super().__init__(issue.message)
        self.issue = issue


def read_record(directory: Path, schema: dict[str, Any]) -> dict[str, Any]:
    """Read and validate ``directory/run.json`` against ``schema``."""
    path = directory / "run.json"

    def unreadable(why: str) -> RecordUnreadable:
        return RecordUnreadable(
            Issue(
                "run.record_unreadable",
                "",
                f"{path.name} in the run directory {why}",
                fix="give the directory of a run omsys wrote",
            )
        )

    try:
        record = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        raise unreadable("does not exist") from None
    except OSError as err:
        raise unreadable(f"cannot be read: {err.strerror}") from None
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise unreadable(f"cannot be read: {err}") from None
    errors = sorted(Draft202012Validator(schema).iter_errors(record), key=str)
    if errors:
        raise unreadable(f"is not an omsys-run/v1 record: {errors[0].message}")
    if not isinstance(record, dict):  # pragma: no cover - the schema requires an object
        raise unreadable("is not an object")
    return record


def write_report(directory: Path, record: dict[str, Any]) -> list[Path]:
    """Write ``report.md`` and ``report.html`` for ``record`` into the run ``directory``.

    The plots they show are made again from the record and the results, and written too.
    """
    files = [p["file"] for p in (record.get("pictures") or {"drawn": []})["drawn"]]
    pictures = {f: (directory / f).read_bytes() for f in files if (directory / f).is_file()}
    for file, data in (made := plots.plots_of(directory, record)).items():
        plots.write(directory, file, data)
    report = render_report(record, pictures | made)
    written = []
    for name, text in zip(REPORT_FILES, (report.markdown, report.html), strict=True):
        path = directory / name
        temporary = path.with_name(name + ".tmp")
        temporary.write_text(text, "utf-8")
        os.replace(temporary, path)
        written.append(path)
    return written


def remove_report(directory: Path) -> None:
    """Remove the report files and any half-written ones, so none disagrees with run.json."""
    for name in REPORT_FILES:
        for path in (directory / name, directory / (name + ".tmp")):
            path.unlink(missing_ok=True)
    for path in (directory / plots.FOLDER).glob("*.svg"):
        if f"{plots.FOLDER}/{path.name}" == plots.CONVERGENCE or path.name.startswith("state-"):
            path.unlink()


register(
    ErrorCode(
        "run.report_failed",
        "warning",
        "The run report could not be written; run.json holds the full record.",
        "Read run.json, or write the report again from it.",
    ),
    ErrorCode(
        "run.record_unreadable",
        "error",
        "run.json is missing, unreadable or not an omsys-run/v1 record.",
        "Give the directory of a run omsys wrote.",
    ),
)

__all__ = [
    "REPORT_FILES",
    "RecordUnreadable",
    "Report",
    "read_record",
    "remove_report",
    "render_report",
    "write_report",
]
