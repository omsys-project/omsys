"""Tests for the run report generated from run.json (ADR 0039, ADR 0059)."""

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from test_run_record import CASE, run

from omsys.model.catalog import catalog_entries
from omsys.pipeline.internal.report import (
    CHECKS,
    CONVERGENCE_ROWS,
    REPORT_FILES,
    RecordUnreadable,
    render_report,
)
from omsys.pipeline.internal.run import run_record_schema, write_run_report


def valid(record: dict[str, Any]) -> dict[str, Any]:
    Draft202012Validator(run_record_schema()).validate(record)
    return record


def before_timing(text: str) -> str:
    return re.split(r"## Timing|<h2>Timing</h2>", text)[0]


@pytest.fixture
def succeeded(tmp_path: Path) -> dict[str, Any]:
    result = run(tmp_path)
    assert result.ok, result.issues
    return result.record


def test_record_holds_the_formulation_from_the_catalog(succeeded: dict[str, Any]) -> None:
    entry = catalog_entries()["heat_transfer"]["x-omsys-catalog"]
    assert succeeded["formulation"] == {
        "body": {
            "physics": "heat_transfer",
            "summary": entry["summary"],
            "equation": entry["equation"],
            "assumptions": entry["assumptions"],
        }
    }


def test_report_covers_the_run(succeeded: dict[str, Any]) -> None:
    markdown = render_report(succeeded).markdown
    for heading in (
        "# Run report: case.yaml",
        "## Issues",
        "## Formulation",
        "### body (heat\\_transfer)",
        "## Inputs",
        "## Mesh",
        "## Backend and settings",
        "## Convergence",
        "## Checks",
        "## Results",
        "## Environments",
        "## Steps",
        "## Timing",
    ):
        assert heading in markdown.splitlines(), heading
    entry = catalog_entries()["heat_transfer"]["x-omsys-catalog"]
    assert f"```text\n{entry['equation']}\n```" in markdown
    # Values as written, with their SI values exactly as the record holds them.
    assert (
        "| `/physics/body/boundary_conditions/0/value` | `20 degC` | `293.15` | `K` |" in markdown
    )
    assert "| `/physics/body/source` | `1e3*x` in W/m^3 | expression |" in markdown
    assert "| `chosen_by` | `default` |" in markdown
    # The fake backend reports no solves, so its checks after the solve are not made.
    assert "### After the solve" in markdown
    assert "| convergence | — | not checked | the backend reported no solves |" in markdown


def test_the_report_opens_with_the_problem(succeeded: dict[str, Any]) -> None:
    lines = render_report(succeeded).markdown.splitlines()
    first = next(line for line in lines if line.startswith("## "))
    assert first == "## The problem solved"
    assert any("`xmin`" in line for line in lines[: lines.index("## Issues")])
    old = {k: v for k, v in succeeded.items() if k != "problem"}
    assert "Not known" in render_report(old).markdown


def test_same_record_gives_the_same_bytes(succeeded: dict[str, Any]) -> None:
    assert render_report(succeeded) == render_report(copy.deepcopy(succeeded))


def test_reports_of_the_same_case_differ_only_in_timing(tmp_path: Path) -> None:
    one = run(tmp_path, name="a").directory
    two = run(tmp_path, name="b").directory
    for name in REPORT_FILES:
        a = (one / name).read_text("utf-8")
        b = (two / name).read_text("utf-8")
        assert before_timing(a) == before_timing(b)


def test_every_status_has_a_report(tmp_path: Path) -> None:
    outcomes = {
        "invalid": run(tmp_path, text="schema: omsys/v0.1\n", name="invalid"),
        "refused": run(tmp_path, text=CASE + "resources: {ranks: 8}\n", name="refused"),
        "failed": run(tmp_path, "FailingBackend", name="failed"),
        "succeeded": run(tmp_path, name="succeeded"),
    }
    for status, result in outcomes.items():
        assert result.record["status"] == status
        markdown = (result.directory / "report.md").read_text("utf-8")
        assert f"| Status | `{status}` |" in markdown
        page = (result.directory / "report.html").read_text("utf-8")
        assert page.startswith("<!DOCTYPE html>")
        assert f"<td>Status</td><td><code>{status}</code></td>" in page
    invalid = (outcomes["invalid"].directory / "report.md").read_text("utf-8")
    assert "Not known: the case did not validate." in invalid
    assert "No mesh was made." in invalid


def test_the_report_shows_where_the_mesh_is_finer(succeeded: dict[str, Any]) -> None:
    record = copy.deepcopy(succeeded)
    assert "Finer near" not in render_report(valid(record)).markdown
    sizes = {"near": "hole", "size": 0.001, "distance": 0.02, "edge": 0.0011}
    record["mesh"]["refinements"] = [sizes]
    assert "| `hole` | 0.001 | 0.02 | 0.0011 |" in render_report(valid(record)).markdown
    del record["mesh"]["refinements"]  # a record written before ADR 0101
    assert "Finer near" not in render_report(valid(record)).markdown


def test_strings_from_the_case_and_engine_are_escaped(succeeded: dict[str, Any]) -> None:
    record = copy.deepcopy(succeeded)
    record["mesh"]["regions"] = {"a|b": {"kind": "boundary", "tag": 7}}
    record["issues"] = [
        {
            "code": "model.not_portable",
            "severity": "warning",
            "pointer": "/x|y",
            "message": "<script>alert(1)</script>\nsecond line with `ticks` | pipe\rthird",
        }
    ]
    record["diagnostics"]["messages"] = [{"severity": "info", "text": "<img src=x onerror=1>"}]
    record["backend"]["settings"] = {"key|`odd`": "<b>bold</b>"}
    report = render_report(valid(record))

    assert "<script" not in report.html
    assert "<img" not in report.html
    assert "<b>" not in report.html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in report.html
    assert "<style>" in report.html  # the page's own style, and nothing outside it
    assert not re.search(r"<(link|script|iframe|img)\b", report.html)
    assert "src=" not in report.html.replace("src=x", "")

    assert "<script" not in report.markdown
    assert "<img" not in report.markdown
    # Every table row keeps its column count: pipes inside cells are escaped.
    for line in report.markdown.splitlines():
        if line.startswith("| ") and ("a\\|b" in line or "x\\|y" in line or "odd" in line):
            columns = len(re.findall(r"(?<!\\)\|", line)) - 1
            header = {"a\\|b": 7, "x\\|y": 5, "odd": 2}
            expected = next(n for key, n in header.items() if key in line)
            assert columns == expected, line
    assert "second line" in report.markdown
    assert "\r" not in report.markdown
    assert "\r" not in report.html
    assert "<br>" in report.markdown  # a newline in a cell does not end the row


def test_nulls_and_long_histories(succeeded: dict[str, Any]) -> None:
    record = copy.deepcopy(succeeded)
    history = [{"iteration": n, "residual": 0.5**n, "time": None} for n in range(250)]
    history[3]["residual"] = None
    record["diagnostics"] = {
        "converged": None,
        "convergence": history,
        "dofs": {},
        "reactions": [],
        "messages": [],
    }
    record["steps"][0]["exit_code"] = None
    record["case"]["schema"] = None
    record["case"]["hash"] = None
    markdown = render_report(valid(record)).markdown

    assert "Converged: `not reported`." in markdown
    assert "| 3 | not finite |" in markdown
    assert f"| {250 - 2 * CONVERGENCE_ROWS} rows not shown; see run.json | … |" in markdown
    assert f"| {CONVERGENCE_ROWS - 1} | {0.5 ** (CONVERGENCE_ROWS - 1)!r} |" in markdown
    assert f"| 249 | {0.5**249!r} |" in markdown
    assert f"| {CONVERGENCE_ROWS} |" not in markdown
    assert "stopped by omsys; see Issues" in markdown


def test_report_is_written_again_from_run_json(tmp_path: Path) -> None:
    directory = run(tmp_path).directory
    before = {name: (directory / name).read_bytes() for name in REPORT_FILES}
    for name in REPORT_FILES:
        (directory / name).unlink()
    assert [p.name for p in write_run_report(directory)] == list(REPORT_FILES)
    assert {name: (directory / name).read_bytes() for name in REPORT_FILES} == before


@pytest.mark.parametrize(
    ("content", "why"),
    [(None, "does not exist"), ("{not json", "cannot be read"), ("{}", "is not an omsys-run/v1")],
)
def test_report_needs_a_valid_record(tmp_path: Path, content: str | None, why: str) -> None:
    if content is not None:
        (tmp_path / "run.json").write_text(content, encoding="utf-8")
    with pytest.raises(RecordUnreadable) as caught:
        write_run_report(tmp_path)
    assert caught.value.issue.code == "run.record_unreadable"
    assert why in caught.value.issue.message
    assert str(tmp_path) not in caught.value.issue.message
    assert not (tmp_path / "report.md").exists()


def test_report_failure_keeps_the_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import omsys.pipeline.internal.run as module

    def broken(directory: Path, record: dict[str, Any]) -> list[Path]:
        raise OSError(f"disk full writing {directory / 'report.md'}")

    monkeypatch.setattr(module, "write_report", broken)
    result = run(tmp_path)
    record = json.loads((result.directory / "run.json").read_text("utf-8"))
    valid(record)
    assert record["status"] == "succeeded"
    (issue,) = [i for i in record["issues"] if not i["code"].startswith("check.")]
    assert issue["code"] == "run.report_failed"
    assert issue["severity"] == "warning"
    assert str(tmp_path) not in issue["message"]
    assert not any((result.directory / name).exists() for name in REPORT_FILES)


def test_interrupted_run_has_a_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import omsys.pipeline.internal.run as module

    def interrupt(*args: Any) -> Any:
        raise KeyboardInterrupt

    monkeypatch.setattr(module, "describe_environment", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path)
    markdown = (tmp_path / "run" / "report.md").read_text("utf-8")
    assert "`run.interrupted`" in markdown


def checks_made(markdown: str) -> list[str]:
    section = markdown.split("## Checks")[1].split("## Results")[0]
    return [line.split(" | ")[0][2:] for line in section.splitlines() if line.endswith("| yes |")]


def test_checks_are_those_the_record_holds(tmp_path: Path) -> None:
    expected = {
        "invalid": (run(tmp_path, text="schema: omsys/v0.1\n", name="i"), ["case"]),
        "refused": (
            run(tmp_path, text=CASE + "resources: {ranks: 8}\n", name="r"),
            ["case", "before_run"],
        ),
        "unknown field": (
            run(tmp_path, "UnknownFieldBackend", name="u"),
            ["case", "before_run", "mesh", "results"],
        ),
        "succeeded": (
            run(tmp_path, name="s"),
            ["case", "before_run", "mesh", "results", "post_solve"],
        ),
    }
    for result, checks in expected.values():
        assert result.record["checks"] == checks
        markdown = (result.directory / "report.md").read_text("utf-8")
        assert checks_made(markdown) == [CHECKS[name] for name in checks]


def test_half_written_report_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = Path.write_text

    def failing(path: Path, *args: Any, **kwargs: Any) -> int:
        if path.name == "report.html.tmp":
            original(path, "partial", "utf-8")
            raise OSError(28, "No space left on device")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", failing)
    result = run(tmp_path)
    record = valid(json.loads((result.directory / "run.json").read_text("utf-8")))
    assert record["status"] == "succeeded"
    assert [i["code"] for i in record["issues"] if not i["code"].startswith("check.")] == [
        "run.report_failed"
    ]
    names = {p.name for p in result.directory.iterdir()}
    assert not names & {"report.md", "report.html", "report.md.tmp", "report.html.tmp"}
