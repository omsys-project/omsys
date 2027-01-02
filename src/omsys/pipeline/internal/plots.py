"""Plots of values over a line, over the time or over the solves of a run (ADR 0131).

A plot is an SVG file, written here: text and lines, without a plotting library. It is a
pure function of its values, so the same ones always give the same bytes.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .histories import PHYSICS as DYNAMIC_SYSTEM
from .histories import read_history

WIDTH, HEIGHT = 720, 360
LEFT, RIGHT, TOP, BOTTOM = 84, 16, 16, 48
FOLDER = "pictures"
CONVERGENCE = f"{FOLDER}/convergence.svg"
MOST_POINTS = 1200
"""Points drawn of one curve; of a longer one, the lowest and highest of each stretch."""
MOST_STATES = 20
"""States of a dynamic system the report plots."""
COLOURS = (  # of Okabe and Ito, told apart by people with colour blindness
    "#0072b2",
    "#d55e00",
    "#009e73",
    "#cc79a7",
    "#e69f00",
    "#56b4e9",
    "#000000",
)
DASHES = ("", "6 3", "2 3")
"""One after the other once the colours are used up."""


@dataclass(frozen=True)
class Curve:
    """One line of a plot; None where it has no value, which leaves a gap."""

    name: str
    x: Sequence[float]
    y: Sequence[float | None]


def plot(curves: Sequence[Curve], across: str, up: str, *, log: bool = False) -> str:
    """Return the SVG of the curves; ``log`` draws powers of ten, and leaves out what is not > 0."""
    drawn = [[_reduced(part) for part in _parts(curve, log)] for curve in curves]
    points = [p for parts in drawn for part in parts for p in part]
    if not points:
        raise ValueError("there is no value to draw")
    x0, x1 = min(p[0] for p in points), max(p[0] for p in points)
    if x0 == x1:  # a single place
        x0, x1 = x0 - 0.5, x1 + 0.5
    within = 1e-9 * (x1 - x0)
    xs = [x for x in _ticks(x0, x1) if x0 - within <= x <= x1 + within]
    low, high = min(p[1] for p in points), max(p[1] for p in points)
    ys = _decades(low, high) if log else _ticks(low, high)
    y0, y1 = min(ys[0], low), max(ys[-1], high)
    legend = 20 * math.ceil(len(curves) / 4) if len(curves) > 1 else 0
    height = HEIGHT + legend
    bottom = height - BOTTOM - legend

    def at(x: float, y: float) -> tuple[float, float]:
        return (
            round(LEFT + (x - x0) / (x1 - x0) * (WIDTH - LEFT - RIGHT), 2),
            round(bottom - (y - y0) / (y1 - y0) * (bottom - TOP), 2),
        )

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" '
        f'viewBox="0 0 {WIDTH} {height}" font-family="sans-serif" font-size="12">',
        f'<rect width="{WIDTH}" height="{height}" fill="#fff"/>',
    ]
    for x in xs:
        px, _ = at(x, y0)
        out.append(_line(px, TOP, px, bottom))
        out.append(_text(px, bottom + 16, f"{x:.6g}", "middle"))
    for y in ys:
        _, py = at(x0, y)
        out.append(_line(LEFT, py, WIDTH - RIGHT, py))
        out.append(_text(LEFT - 6, py + 4, f"1e{y:.0f}" if log else f"{y:.6g}", "end"))
    middle = (TOP + bottom) / 2
    out.append(_text((LEFT + WIDTH - RIGHT) / 2, bottom + 36, across, "middle"))
    turned = f' transform="rotate(-90 14 {middle:g})"'
    out.append(_text(14, middle, up, "middle", turned))
    for n, parts in enumerate(drawn):
        colour = COLOURS[n % len(COLOURS)]
        dash = DASHES[n // len(COLOURS) % len(DASHES)]
        style = f'stroke="{colour}"' + (f' stroke-dasharray="{dash}"' if dash else "")
        for part in parts:
            places = [at(*p) for p in part]
            if len(places) == 1:
                out.append(f'<circle cx="{places[0][0]}" cy="{places[0][1]}" r="2" {style}/>')
                continue
            path = " ".join(f"{px},{py}" for px, py in places)
            out.append(f'<polyline points="{path}" fill="none" stroke-width="1.5" {style}/>')
        if legend:
            left = LEFT + n % 4 * 155
            row = height - legend + 12 + 20 * (n // 4)
            out.append(f'<path d="M{left} {row - 4}h22" stroke-width="2" {style}/>')
            out.append(_text(left + 28, row, curves[n].name, "start"))
    return "\n".join([*out, "</svg>"]) + "\n"


def _line(x0: float, y0: float, x1: float, y1: float) -> str:
    return f'<path d="M{x0:g} {y0:g}L{x1:g} {y1:g}" stroke="#ddd"/>'


def _text(x: float, y: float, text: str, anchor: str, more: str = "") -> str:
    shown = html.escape(text)
    return f'<text x="{x:g}" y="{y:g}" text-anchor="{anchor}" fill="#222"{more}>{shown}</text>'


def _parts(curve: Curve, log: bool) -> list[list[tuple[float, float]]]:
    """Return the stretches of a curve between the places where it has no value."""
    parts: list[list[tuple[float, float]]] = [[]]
    for x, y in zip(curve.x, curve.y, strict=True):
        if y is None or not math.isfinite(y) or (log and y <= 0):
            parts.append([])
        else:
            parts[-1].append((float(x), math.log10(y) if log else float(y)))
    return [part for part in parts if part]


def _reduced(part: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Keep the ends, and the lowest and highest point of each stretch of a long part."""
    if len(part) <= MOST_POINTS:
        return part
    stretches = MOST_POINTS // 2
    kept = {0, len(part) - 1}
    for k in range(stretches):
        here = range(k * len(part) // stretches, (k + 1) * len(part) // stretches)
        kept |= {min(here, key=lambda i: part[i][1]), max(here, key=lambda i: part[i][1])}
    return [part[i] for i in sorted(kept)]


def _ticks(low: float, high: float) -> list[float]:
    """Return round values from at or below ``low`` to at or above ``high``."""
    if high - low <= 1e-9 * max(abs(low), abs(high)):  # one value, but for rounding
        half = abs(low) / 2 or 0.5
        low, high = low - half, high + half
    rough = (high - low) / 5
    power = 10.0 ** math.floor(math.log10(rough))
    step = next(s * power for s in (1, 2, 5, 10) if s * power >= rough * (1 - 1e-9))
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    return [k * step for k in range(first, last + 1)]


def _decades(low: float, high: float) -> list[float]:
    """Return whole powers of ten around values given as logarithms, at most nine."""
    first, last = math.floor(low), math.ceil(high)
    last = max(last, first + 1)
    step = math.ceil((last - first) / 8)
    return [float(k) for k in range(first, last + step, step)]


# --- the plots of a run ------------------------------------------------------------------


def convergence(record: dict[str, Any]) -> str | None:
    """Return the plot of a run's residuals; None when no system was solved twice."""
    rows = (record.get("diagnostics") or {}).get("convergence") or []
    by_system: dict[str, list[float | None]] = {}
    for row in rows:
        by_system.setdefault(row.get("system") or "residual", []).append(row["residual"])
    if all(len([v for v in values if v]) < 2 for values in by_system.values()):
        return None
    curves = [Curve(n, range(1, len(v) + 1), v) for n, v in by_system.items()]
    return plot(curves, "solve", "residual", log=True)


def is_system(record: dict[str, Any]) -> bool:
    """Whether the run is of a dynamic system (ADR 0130)."""
    return any(f["physics"] == DYNAMIC_SYSTEM for f in record["formulation"].values())


def states(record: dict[str, Any]) -> list[dict[str, str]]:
    """Return the states of a dynamic system the report plots, each with its file."""
    if not is_system(record):
        return []
    fields = [(r["file"], f) for r in record["results"] for f in r["fields"]][:MOST_STATES]
    return [  # numbered, since two names may differ only in their capitals
        {"name": f["name"], "unit": f["unit"], "of": file, "file": f"{FOLDER}/state-{n}.svg"}
        for n, (file, f) in enumerate(fields, 1)
    ]


def plots_of(directory: Path, record: dict[str, Any]) -> dict[str, bytes]:
    """Return the plots of a run's report, by their files."""
    made = {}
    if (drawn := convergence(record)) is not None:
        made[CONVERGENCE] = drawn.encode()
    for state in states(record):
        try:
            found = read_history(directory / state["of"])
            curve = Curve(state["name"], found.times, found.values[state["name"]])
        except (OSError, ValueError, KeyError):
            continue  # the report keeps its caption
        up = state["name"] + ("" if state["unit"] == "1" else f" ({state['unit']})")
        made[state["file"]] = plot([curve], "time (s)", up).encode()
    return made


def draw_query(directory: Path, result: dict[str, Any]) -> str:
    """Plot the answer to a ``line`` or ``history`` query; return the file in ``directory``."""
    unit = "" if result["unit"] == "1" else f" ({result['unit']})"
    if result["query"] == "line":
        across = "distance (m)"
        curves = [
            Curve(p["component"], result["distances"], p["values"]) for p in result["profiles"]
        ]
        what = [result["start"], result["end"], result["samples"], result["time"]]
    else:
        across = "time (s)"
        curves = [Curve(result["field"], result["times"], result["values"])]
        what = [len(result["times"])]
    digest = hashlib.sha256(json.dumps(what).encode()).hexdigest()[:8]  # no other line's file
    file = f"{FOLDER}/{result['query']}-{result['field']}-{digest}.svg"
    write(directory, file, plot(curves, across, result["field"] + unit).encode())
    return file


def write(directory: Path, file: str, data: bytes) -> None:
    """Write a plot into the run ``directory``, whole or not at all."""
    path = directory / file
    path.parent.mkdir(exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)
