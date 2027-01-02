"""Run one benchmark on several backends and report their results side by side (ADR 0073).

Each backend runs the benchmark through the verification harness into a folder of its
own, and is judged by the benchmark's rules alone. The comparison then lists, for each
rule and level, what each backend measured, and the spread between them. A spread is
reported, never judged: every engine has its own discretisation error, so engines that
differ are not a failure (ADR 0032). The report is a pure function of the comparison's
record, ``comparison.json``, like the run report (ADR 0059).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from omsys.model.errors import ErrorCode, Issue, register
from omsys.pipeline.internal.credibility import add_evidence, entry
from omsys.pipeline.internal.fields import ReaderUnavailable, modules
from omsys.pipeline.internal.limits import Limits
from omsys.pipeline.internal.report import (
    Block,
    Code,
    Heading,
    Paragraph,
    Table,
    Text,
    number,
    to_html,
    to_markdown,
)
from omsys.pipeline.internal.run import Component, claim, run_record_schema
from omsys.pipeline.internal.verification import PUBLISHED_RULES, load_benchmark, verify_benchmark

FILES = ("comparison.json", "comparison.md", "comparison.html")
MEASURED = {
    # rule: the list each backend's result holds, and what it is
    "convergence_rate": ("rates", "rate"),
    "temporal_rate": ("rates", "rate"),
    "max_error": ("errors", "error"),
    "point_value": ("values", "value"),
    "profile": ("errors", "largest difference"),
    "mesh_study": ("values", "value"),
    "result": ("values", "value"),
}
SUBJECTS = {**PUBLISHED_RULES, "mesh_study": "quantity", "result": "pointer"}
"""The key that names what a rule measures, where it is not its field."""


@dataclass
class ComparisonResult:
    """The comparison's record, or None when the benchmark cannot run, and its issues."""

    result: dict[str, Any] | None
    issues: list[Issue]

    @property
    def passed(self) -> bool:
        """Whether every backend met the benchmark's rules."""
        return self.result is not None and self.result["status"] == "passed"


def compare_benchmark(
    benchmark_file: Path,
    directory: Path,
    *,
    mesher: Component,
    backends: dict[str, Component],
    limits: Limits | None = None,
    requested_wall_time: float | None = None,
) -> ComparisonResult:
    """Run the benchmark on each of ``backends``, by name, into the new or empty ``directory``.

    Each backend's runs go to ``directory/<name>``. The record and its report are
    written to ``directory`` as ``comparison.json``, ``comparison.md`` and
    ``comparison.html``.
    """
    if len(backends) < 2:
        return ComparisonResult(
            None,
            [
                Issue(
                    "compare.backends_required",
                    "",
                    f"a comparison needs two backends or more, and only "
                    f"{', '.join(backends) or 'none'} can be used",
                    fix="name two installed backends or more",
                )
            ],
        )
    unusable = [n for n in backends if n in FILES or not n or "/" in n or "\\" in n]
    if unusable:
        return ComparisonResult(
            None,
            [
                Issue(
                    "compare.backends_required",
                    "",
                    f"a backend's name cannot be a folder of the comparison: {', '.join(unusable)}",
                    fix="name backends whose names are plain folder names",
                )
            ],
        )
    # Check the benchmark before anything is written: it is the same for every backend.
    loaded, problems = load_benchmark(benchmark_file)
    if loaded is None:
        return ComparisonResult(None, problems)
    try:
        modules()
    except ReaderUnavailable as err:
        return ComparisonResult(None, [err.issue])
    directory = directory.absolute()
    names = list(backends)
    claim(directory, "comparison", names[0])
    issues: list[Issue] = []
    entries = []
    for name, backend in backends.items():
        done = verify_benchmark(
            benchmark_file,
            directory / name,
            mesher=mesher,
            backend=backend,
            limits=limits,
            requested_wall_time=requested_wall_time,
        )
        if done.result is None:  # checked above, so only if the file changed meanwhile
            return ComparisonResult(None, done.issues)
        issues += [replace(i, message=f"{name}: {i.message}") for i in done.issues]
        entries.append(_entry(name, directory / name, done.result))
    first = entries[0]["verification"]
    record = {
        "status": "passed" if all(e["status"] == "passed" for e in entries) else "failed",
        "benchmark": first["benchmark"],
        "title": first["title"],
        "source": first["source"],
        "directory": str(directory),
        "backends": entries,
        "rules": _rules(entries),
    }
    _write(directory, record)
    _tell_the_runs(directory, entries)
    return ComparisonResult(record, issues)


def _tell_the_runs(directory: Path, entries: list[dict[str, Any]]) -> None:
    """Say in each run's credibility summary that other engines solved its case too."""
    good = all(e["status"] == "passed" for e in entries)
    for own in entries:
        others = ", ".join(e["name"] for e in entries if e is not own)
        reason = (
            f"solved on {others} too, and each engine meets the benchmark's rules"
            if good
            else f"compared with {others}, and not every engine meets the benchmark's rules"
        )
        for level in own["verification"]["levels"]:
            run = directory / own["directory"] / level["directory"]
            if level["status"] != "succeeded" or not (run / "run.json").is_file():
                continue  # a command's level holds many runs, which were not compared one by one
            source = Path(os.path.relpath(directory / "comparison.json", run)).as_posix()
            found = entry("other_engine", "passed" if good else "warning", reason, source=source)
            add_evidence(run, "other_engine", [found], run_record_schema())


def _entry(name: str, folder: Path, verification: dict[str, Any]) -> dict[str, Any]:
    """One backend's part of the record: its engine, as its first run recorded it."""
    engine = None
    for level in verification["levels"]:
        made = folder / level["directory"]
        records = [f for f in (made / "run.json", made / "point-1" / "run.json") if f.is_file()]
        backend = json.loads(records[0].read_text("utf-8")).get("backend") if records else None
        if backend is not None:
            engine = backend.get("engine")
            break
    return {
        "name": name,
        "engine": engine,
        "status": verification["status"],
        "directory": name,
        "verification": verification,
    }


def _rules(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each rule's measurements by backend, and their spread.

    The spread is at each level, or between each two consecutive levels for a rate.
    """
    rules = []
    for index, rule in enumerate(entries[0]["verification"]["rules"]):
        key, _ = MEASURED[rule["rule"]]
        measured = {e["name"]: e["verification"]["rules"][index][key] for e in entries}
        length = max(len(values) for values in measured.values())
        spread: list[float | None] = []
        for k in range(length):
            found = [v[k] if k < len(v) else None for v in measured.values()]
            numbers = [v for v in found if v is not None]
            spread.append(max(numbers) - min(numbers) if len(numbers) == len(found) else None)
        rules.append(
            {
                "rule": rule["rule"],
                "block": rule["block"],
                "subject": rule[SUBJECTS.get(rule["rule"], "field")],
                "norm": rule.get("norm"),
                "component": rule.get("component"),
                "time": rule.get("time"),
                "measured": key,
                "expected": None if rule["rule"] == "profile" else rule.get("expected"),
                "by_backend": measured,
                "spread": spread,
            }
        )
    return rules


# --- the report --------------------------------------------------------------------------


def _or_dash(value: Any) -> str:
    return "-" if value is None else number(value)


def comparison_blocks(record: dict[str, Any]) -> tuple[str, list[Block]]:
    """Return the report's title and its blocks."""
    title = f"Comparison: {record['title']}"
    names = [e["name"] for e in record["backends"]]
    blocks: list[Block] = [
        Heading(1, title),
        Paragraph(
            (
                "The benchmark ",
                Code(record["benchmark"]),
                " ran on each backend below and was judged by its own rules. The spread is "
                "the largest difference between the backends, derived from their "
                "measurements; it is reported, not judged, since each engine has its own "
                "discretisation error (ADR 0032, ADR 0073).",
            )
        ),
        Heading(2, "Backends"),
        Table(
            ("Backend", "Engine", "Verification", "Runs", "Levels"),
            tuple(
                (
                    (Code(e["name"]),),
                    (_or_dash(e["engine"]),),
                    (e["status"],),
                    (Code(e["directory"]),),
                    (
                        "; ".join(
                            level["status"]
                            if level["cells"] is None
                            else f"{level['status']}, {level['cells']} cells"
                            for level in e["verification"]["levels"]
                        ),
                    ),
                )
                for e in record["backends"]
            ),
        ),
        Heading(2, "Rules"),
    ]
    first = record["backends"][0]["verification"]["levels"]
    levels = [
        str(n) if level["value"] is None else f"{n} ({level['value']})"
        for n, level in enumerate(first, start=1)
    ]
    for n, rule in enumerate(record["rules"]):
        _, what = MEASURED[rule["rule"]]
        verdicts = ", ".join(
            f"{e['name']} {e['verification']['rules'][n]['status']}" for e in record["backends"]
        )
        details = [
            "" if rule["block"] is None else f"on {rule['block']}",
            "" if rule["norm"] is None else f"{rule['norm']} norm",
            "" if rule["component"] is None else f"component {rule['component']}",
            "" if rule["time"] is None else f"at t = {number(rule['time'])} s",
        ]
        shown = ", ".join(filter(None, details))
        blocks.append(
            Heading(3, f"{rule['rule']}: {rule['subject']}" + (f" ({shown})" if shown else ""))
        )
        reference = []
        if rule["expected"] is not None:
            label = {
                "point_value": "Published value",
                "mesh_study": "Expected order",
                "result": "Exact value",
            }.get(rule["rule"], "Expected rate")
            reference = [f" {label}: {number(rule['expected'])}."]
        units = "" if what == "rate" else ", in SI units"
        blocks.append(Paragraph((f"Each backend's {what}s{units}. {verdicts}.", *reference)))
        if not rule["spread"]:
            blocks.append(Paragraph(("No backend measured it.",)))
            continue
        rows = []
        for k, spread in enumerate(rule["spread"]):
            level = f"{k + 1} to {k + 2}" if rule["measured"] == "rates" else levels[k]
            row: list[Text] = [(level,)]
            for name in names:
                values = rule["by_backend"][name]
                row.append((_or_dash(values[k] if k < len(values) else None),))
            row.append((_or_dash(spread),))
            rows.append(tuple(row))
        blocks.append(Table(("Level", *names, "Spread"), tuple(rows)))
    return title, blocks


def render_comparison(record: dict[str, Any]) -> tuple[str, str]:
    """Return the report of ``record`` in Markdown and in HTML."""
    title, blocks = comparison_blocks(record)
    source = "comparison.json", "ADR 0073"
    return to_markdown(blocks, source), to_html(blocks, title, source)


def _write(directory: Path, record: dict[str, Any]) -> None:
    markdown, html = render_comparison(record)
    texts = (json.dumps(record, indent=2) + "\n", markdown, html)
    for name, text in zip(FILES, texts, strict=True):
        temporary = directory / (name + ".tmp")
        temporary.write_text(text, "utf-8")
        os.replace(temporary, directory / name)


register(
    ErrorCode(
        "compare.backends_required",
        "error",
        "A comparison needs two backends or more, each named once.",
        "Name two installed backends or more, each once; `omsys backends` lists them.",
    ),
)
