"""Plots (ADR 0131), of hand-made values that no solver computed."""

import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from omsys.pipeline.internal.plots import (
    CONVERGENCE,
    MOST_POINTS,
    TOP,
    Curve,
    _decades,
    _ticks,
    convergence,
    plot,
)
from test_cli import call, codes
from test_dynamic_system import folder  # noqa: F401  (a fixture)
from test_picture import ran  # noqa: F401  (a fixture)

SVG = "{http://www.w3.org/2000/svg}"


def lines(svg: str) -> list[list[tuple[float, float]]]:
    """Return the points of each curve drawn, in pixels."""
    return [
        [(float(x), float(y)) for x, y in (p.split(",") for p in line.get("points", "").split())]
        for line in ET.fromstring(svg).iter(f"{SVG}polyline")
    ]


def texts(svg: str) -> list[str]:
    return [t.text or "" for t in ET.fromstring(svg).iter(f"{SVG}text")]


def test_a_straight_line_is_drawn_straight() -> None:
    svg = plot([Curve("a", [0, 1, 2], [0, 5, 10])], "distance (m)", "a (K)")
    ((first, middle, last),) = lines(svg)
    assert middle == pytest.approx(((first[0] + last[0]) / 2, (first[1] + last[1]) / 2))
    assert first[1] > last[1] == TOP  # up is up
    assert {"distance (m)", "a (K)", "0", "2", "10"} <= set(texts(svg))


def test_a_gap_parts_the_line() -> None:
    svg = plot([Curve("a", range(5), [1, 2, None, 3, 4])], "x", "a")
    assert [len(part) for part in lines(svg)] == [2, 2]


def test_a_logarithmic_plot_leaves_out_what_has_no_logarithm() -> None:
    svg = plot([Curve("a", range(6), [1, 1e-3, 0, math.nan, 1e-6, 1e-8])], "x", "a", log=True)
    assert [len(part) for part in lines(svg)] == [2, 2]
    assert {"1e0", "1e-8"} <= set(texts(svg))


def test_a_long_curve_keeps_its_peak() -> None:
    values = [math.sin(n / 1000) for n in range(50_000)]
    values[31_415] = 7.0
    (drawn,) = lines(plot([Curve("a", range(len(values)), values)], "x", "a"))
    assert len(drawn) <= MOST_POINTS + 2
    assert sum(y < TOP + 60 for _, y in drawn) == 1


def test_a_name_cannot_add_to_the_drawing() -> None:
    bad = "<script>alert(1)</script>&"
    svg = plot([Curve(bad, [0, 1], [0, 1]), Curve("b", [0, 1], [1, 0])], bad, "a")
    assert "<script" not in svg
    assert bad in texts(svg)


@pytest.mark.parametrize(
    ("low", "high"),
    [(0, 1), (-3, 7), (299.9999, 300.0001), (5, 5), (0, 0), (1e-12, 3e-12), (-2, -2)],
)
def test_ticks_hold_the_values_between_them(low: float, high: float) -> None:
    ticks = _ticks(low, high)
    assert ticks[0] <= low + 1e-9 * abs(low)
    assert ticks[-1] >= high - 1e-9 * abs(high)
    assert 2 <= len(ticks) <= 8


def test_decades_are_few() -> None:
    assert _decades(-3.2, -0.5) == [-4, -3, -2, -1, 0]
    assert len(_decades(-300, 2)) <= 10


def test_convergence_needs_a_system_solved_twice() -> None:
    row = {"iteration": 1, "residual": 1e-9, "system": "temperature"}
    assert convergence({"diagnostics": None}) is None
    assert convergence({"diagnostics": {"convergence": [row, {**row, "system": "b"}]}}) is None
    drawn = convergence({"diagnostics": {"convergence": [row, {**row, "residual": 1e-10}]}})
    assert drawn is not None
    assert len(lines(drawn)) == 1


def test_the_report_shows_the_residuals(
    ran: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    record = json.loads((ran / "run.json").read_text("utf-8"))
    row = {"iteration": 1, "residual": 1e-9, "time": None, "system": "temperature"}
    record["diagnostics"]["convergence"] = [row, {**row, "residual": 1e-10}]
    (ran / "run.json").write_text(json.dumps(record), "utf-8")
    capsys.readouterr()
    assert call(capsys, "report", str(ran))[0] == 0
    assert f"![Residuals]({CONVERGENCE})" in (ran / "report.md").read_text("utf-8")
    assert "data:image/svg+xml;base64," in (ran / "report.html").read_text("utf-8")
    assert len(lines((ran / CONVERGENCE).read_text("utf-8"))) == 1


def test_a_line_is_plotted_when_asked(
    ran: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    capsys.readouterr()
    ends = ("--start", "0", "0", "--end", "1", "0", "--samples", "3")
    _, document = call(capsys, "query", str(ran), "line", "temperature", *ends)
    assert "plot" not in document["result"]
    code, document = call(capsys, "query", str(ran), "line", "temperature", *ends, "--plot")
    assert code == 0
    drawn = (ran / document["result"]["plot"]).read_text("utf-8")
    assert {"distance (m)", "temperature (K)"} <= set(texts(drawn))
    code, document = call(capsys, "query", str(ran), "stats", "temperature", "--plot")
    assert (code, codes(document)) == (1, ["query.invalid_request"])


def test_the_states_of_a_dynamic_system_are_plotted(
    folder: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    call(capsys, "run", "case.yaml", "--backend", "system", "--output", "run")
    report = (folder / "run" / "report.md").read_text("utf-8")
    assert "![position](pictures/state-1.svg)" in report
    svg = (folder / "run" / "pictures" / "state-2.svg").read_text("utf-8")
    assert "velocity (m/s)" in texts(svg)
    _, document = call(capsys, "query", "run", "history", "position", "--plot")
    assert (folder / "run" / document["result"]["plot"]).is_file()
