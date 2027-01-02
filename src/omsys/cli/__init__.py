"""Layer 4: the command-line interface (ADR 0050, ADR 0060).

Every command prints text for people by default and, with ``--json``, one JSON
document following the published output schema ``omsys-output/v1``. The work is
done by :mod:`omsys.cli.commands`, which the MCP server calls too.

Exit codes: 0 when no issue is an error, 1 when one is, 2 when the command line
is not valid, 130 when interrupted.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NoReturn

import omsys.adapters.fenicsx
import omsys.adapters.gmsh
import omsys.pipeline.interfaces
import omsys.pipeline.internal.limits
import omsys.pipeline.internal.run  # noqa: F401  (register their error codes)
from omsys import __version__
from omsys.model.errors import Issue
from omsys.pipeline.internal.credibility import OF_THE_CASE
from omsys.pipeline.internal.optimisation import RUNS, TOLERANCE
from omsys.pipeline.internal.query import SAMPLES
from omsys.pipeline.internal.study import LEVELS, RATIO
from omsys.pipeline.internal.uncertainty import DRAWS, SEED

from . import commands
from .commands import Outcome
from .stopping import terminated_as_interrupted

OUTPUT_FORMAT = "omsys-output/v1"
EXIT_OK = 0
EXIT_ISSUES = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130


def output_document(command: str, result: Any, issues: Sequence[Issue] = ()) -> dict[str, Any]:
    """Wrap a command's result in the ``omsys-output/v1`` envelope."""
    return {
        "output": OUTPUT_FORMAT,
        "omsys": __version__,
        "command": command,
        "ok": not any(issue.severity == "error" for issue in issues),
        "result": result,
        "issues": [issue.to_dict() for issue in issues],
    }


class UsageError(Exception):
    """The command line is not valid."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(f"{self.prog}: {message}")


# --- text for people ---------------------------------------------------------------------


def _print_issues(issues: Sequence[Issue]) -> None:
    for issue in issues:
        where = f" {issue.pointer}" if issue.pointer else ""
        line = f" (line {issue.line})" if issue.line else ""
        print(f"{issue.severity}: {issue.code}{where}{line}: {issue.message}", file=sys.stderr)
        if issue.alternatives:
            print(f"  accepted: {', '.join(issue.alternatives)}", file=sys.stderr)
        if issue.fix:
            print(f"  fix: {issue.fix}", file=sys.stderr)


def _text_errors(result: dict[str, Any]) -> None:
    codes = result["codes"]
    width = max(len(c["code"]) for c in codes)
    for c in codes:
        print(f"{c['code']:<{width}}  {c['severity']:<7}  {c['summary']}")


def _text_schema(result: dict[str, Any]) -> None:
    print(json.dumps(result["schema"], indent=2, ensure_ascii=False))


def _text_inspect(result: dict[str, Any]) -> None:
    print(f"{result['file']}: {result['dimension']}D")
    for e in result["entities"]:
        named = f" = {', '.join(e['regions'])}" if e["regions"] else ""
        power = result["dimension"] - (e["kind"] == "boundary")
        size = (
            ""
            if e["measure"] is None
            else f" {e['measure']:.6g} " + {1: "m", 2: "m^2", 3: "m^3"}[power] + ","
        )
        low, high = (", ".join(f"{c:.6g}" for c in e[end]) for end in ("low", "high"))
        facing = ""
        if e["normal"] is not None:
            facing = f", normal ({', '.join(f'{c:.6g}' for c in e['normal'])})"
        elif e["flat"] is False:
            facing = ", curved"
        print(f"  {e['kind']} {e['tag']}{named}:{size} from ({low}) to ({high}){facing}")


def _text_examples(result: dict[str, Any]) -> None:
    if "examples" in result:
        for example in result["examples"]:
            print(f"{example['name']:<10}  {example['summary']}")
    elif result["directory"] is not None:
        print(f"{result['directory']}/{result['name']}.yaml")
        if result["geometry_file"] is not None:
            print(f"{result['directory']}/{result['geometry_file']}")
    else:
        print(result["case"], end="")
        if result["geometry"] is not None:
            print(f"\n# --- {result['geometry_file']} ---\n{result['geometry']}", end="")
        elif result["geometry_file"] is not None:
            print(f"\n# --- {result['geometry_file']}: written with --output ---")


def _text_catalog(result: dict[str, Any]) -> None:
    if "entries" in result:
        width = max((len(e["name"]) for e in result["entries"]), default=0)
        for entry in result["entries"]:
            print(f"{entry['name']:<{width}}  {entry['summary']}")
    else:
        print(result["documentation"], end="")


def _text_backends(result: dict[str, Any]) -> None:
    for backend in result["backends"]:
        manifest = backend["manifest"]
        if manifest is None:
            print(f"{backend['name']}  unavailable (environment {backend['environment']})")
            continue
        physics = ", ".join(manifest["physics"])
        parallel = "parallel" if manifest["parallel"] else "serial"
        platforms = ", ".join(manifest["platforms"])
        characters = manifest["characters"]
        character = f"{', '.join(characters['linearity'])}; {', '.join(characters['types'])}"
        print(
            f"{backend['name']}  {manifest['engine']}  {parallel}  physics: {physics}  "
            f"platforms: {platforms}  characters: {character}"
        )
    for mesher in result["meshers"]:
        print(f"{mesher['name']}  mesher (environment {mesher['environment']})")


def _text_check(result: dict[str, Any]) -> None:
    if result["valid"]:
        physics = ", ".join(f"{n} ({t})" for n, t in result["physics"].items())
        print(f"{result['case']}: valid, {result['analysis']} {physics}")
    else:
        print(f"{result['case']}: not valid")
    if result["backend"] is not None:
        verdict = "accepts" if result["backend"]["accepted"] else "refuses"
        print(f"{result['backend']['name']} {verdict} it")
    _text_selection(result["selection"])
    for name, block in (result["blocks"] or {}).items():
        if block["backend"] is not None:
            verdict = "accepts" if block["backend"]["accepted"] else "refuses"
            print(f"{block['backend']['name']} {verdict} {name}")
        _text_selection(block["selection"])


def _text_selection(selection: dict[str, Any] | None) -> None:
    if selection is not None:
        print(f"chosen by --backend auto: {selection['reason']}")


def _text_run(result: dict[str, Any]) -> None:
    _text_selection(result["selection"])
    for a in result["attempts"] or []:
        method = f", {a['linear_method']}" if a["linear_method"] else ""
        print(f"attempt {a['attempt']}: {a['backend']}{method}: {a['status']}")
    if result["continued_from"] is not None:
        print(f"continued from {result['continued_from']:g} s")
    print(f"{result['status']}: {result['directory']}")
    if result["checkpoint"] is not None:
        print(f"checkpoint at {result['checkpoint']:g} s: go on with --continue")
    _text_checks(result["checks"])
    _text_assumptions(result["assumptions"])
    for name, block in (result["blocks"] or {}).items():
        _text_selection(block["selection"])
        print(f"{name} on {block['backend'] or 'no backend'}: {block['status']}")
        _text_checks(block["checks"], "  ")
        _text_assumptions(block["assumptions"], "  ")
    undone = (result["credibility"] or {}).get("not_evaluated")
    if undone:
        print(f"not checked: {', '.join(undone).replace('_', ' ')}")
    if result["report"] is not None:
        print(f"report: {Path(result['directory']) / result['report']['markdown']}")


def _text_checks(checks: list[dict[str, Any]] | None, indent: str = "") -> None:
    for c in checks or []:
        of = "" if c["physics"] is None else f" of {c['physics']}"
        print(f"{indent}{c['check']}{of}: {c['status'].replace('_', ' ')}")


def _text_assumptions(made: list[dict[str, Any]] | None, indent: str = "") -> None:
    for a in made or []:
        name, status = (a[key].replace("_", " ") for key in ("assumption", "status"))
        print(f"{indent}assumption of {a['physics']}, {name}: {status}")


def _text_dry_run(result: dict[str, Any]) -> None:
    _text_selection(result["selection"])
    print(f"{result['status']}" + (f" on {result['backend']}" if result["backend"] else ""))
    _text_problem(result["problem"])
    _text_counted(result)
    for name, block in (result["blocks"] or {}).items():
        _text_selection(block["selection"])
        print(f"{name} on {block['backend'] or 'no backend'}")
        _text_counted(block, "  ")


def _text_problem(problem: dict[str, Any] | None) -> None:
    """Print what the case says, in words (ADR 0104)."""
    for line in (problem or {"statement": []})["statement"]:
        print(f"  {line}")


def _region(region: dict[str, Any]) -> str:
    """Return a mesh region in words: its kind, its size and its extent (ADR 0102)."""
    text = f"region {region['name']} ({region['kind']})"
    if region["measure"] is None:
        return text
    power = len(region["low"]) - (region["kind"] == "boundary")
    low, high = (", ".join(f"{c:.6g}" for c in region[end]) for end in ("low", "high"))
    unit = {1: "m", 2: "m^2", 3: "m^3"}[power]
    return f"{text}: {region['measure']:.6g} {unit}, from ({low}) to ({high})"


def _text_counted(counted: dict[str, Any], indent: str = "") -> None:
    mesh = counted["mesh"]
    if mesh is not None:
        size = f"{mesh['dimension']}D, {mesh['nodes']} nodes, {mesh['cells']} cells"
        print(f"{indent}mesh: {size}")
        for region in mesh["regions"]:
            print(f"{indent}  {_region(region)}")
    for system, count in (counted["dofs"] or {}).items():
        print(f"{indent}{system}: {count} unknowns")


def _text_report(result: dict[str, Any]) -> None:
    for key in ("markdown", "html"):
        print(Path(result["directory"]) / result[key])


def _text_verify(result: dict[str, Any]) -> None:
    print(f"{result['status']}: {result['title']}")
    for level in result["levels"]:
        cells = "-" if level["cells"] is None else level["cells"]
        value = "" if level["value"] is None else f" ({level['value']})"
        print(f"  {level['directory']}: {level['status']}, {cells} cells{value}")
    for rule in result["rules"]:
        of = "" if rule["block"] is None else f"{rule['block']} "
        if rule["rule"] == "mesh_study":
            order = "not measured" if rule["order"] is None else f"{rule['order']:.3f}"
            print(
                f"  {rule['status']}: mesh study of {of}{rule['quantity']}, order"
                f" {rule['expected']} ± {rule['tolerance']}: {order}"
            )
            continue
        if rule["rule"] == "result":
            values = ", ".join("-" if v is None else f"{v:.6g}" for v in rule["values"])
            print(
                f"  {rule['status']}: {rule['pointer']}, {rule['expected']:.6g}"
                f" ± {rule['tolerance']:.3g}: {values}"
            )
            continue
        if rule["rule"] == "point_value":
            values = ", ".join("-" if v is None else f"{v:.6g}" for v in rule["values"])
            print(
                f"  {rule['status']}: {of}{rule['field']} at {rule['value']},"
                f" {rule['expected']:.6g}"
                f" within {rule['tolerance']:.3g} relative: {values}"
            )
            continue
        if rule["rule"] == "profile":
            at = "" if rule["time"] is None else f" at t = {rule['time']:g} s"
            errors = ", ".join("-" if e is None else f"{e:.3g}" for e in rule["errors"])
            print(
                f"  {rule['status']}: {of}{rule['field']} along {rule['profile']}{at}"
                f" ≤ {rule['tolerance']:g}: {errors}"
            )
            continue
        if rule["rule"] == "max_error":
            at = "" if rule["time"] is None else f" at t = {rule['time']:g} s"
            errors = ", ".join("-" if e is None else f"{e:.3g}" for e in rule["errors"])
            print(
                f"  {rule['status']}: {of}{rule['field']} {rule['norm']} error{at}"
                f" ≤ {rule['tolerance']:g}: {errors}"
            )
            continue
        rates = ", ".join(f"{r:.3f}" for r in rule["rates"]) or "not measured"
        against = "rate in time" if rule["rule"] == "temporal_rate" else "rate"
        print(
            f"  {rule['status']}: {of}{rule['field']} {rule['norm']} {against} {rule['expected']}"
            f" ± {rule['tolerance']}: {rates}"
        )
    print(f"runs: {result['directory']}")


def _text_study(result: dict[str, Any]) -> None:
    print(f"{result['status']}: {result['case']}")
    for level in result["levels"]:
        cells = "-" if level["cells"] is None else level["cells"]
        size = f"elements {level['factor']:g} times the case's"
        print(f"  {level['directory']}: {level['status']}, {cells} cells, {size}")
    for q in result["quantities"]:
        unit = "" if q["unit"] is None else f" {q['unit']}"
        values = ", ".join(f"{v:.6g}" for v in q["values"] or []) or "not measured"
        print(f"  {q['quantity']}: {values}{unit}")
        if q["gci"] is not None:
            share = "" if q["relative_gci"] is None else f" ({100 * q['relative_gci']:.2g} %)"
            print(f"    error of the mesh: up to {q['gci']:.2g}{unit}{share}")
        print(f"    {q['verdict'].replace('_', ' ')}: {q['reason']}")
    print(f"runs: {result['directory']}")


def _text_sweep(result: dict[str, Any]) -> None:
    print(f"{result['status']}: {result['case']}")
    for point in result["points"]:
        given = ", ".join(f"{name} = {value}" for name, value in point["parameters"].items())
        print(f"  {point['directory']}: {point['status']}, {given}")
        for column, value in zip(result["quantities"], point["values"], strict=True):
            unit = "" if column["unit"] is None else f" {column['unit']}"
            shown = "not measured" if value is None else f"{value:.6g}{unit}"
            print(f"    {column['quantity']}: {shown}")
    print(f"table: {Path(result['directory']) / 'sweep.csv'}")


def _text_uncertainty(result: dict[str, Any]) -> None:
    print(f"{result['status']}: {result['case']}")
    print(f"  {result['samples']} samples, seed {result['seed']}")
    for q in result["quantities"]:
        unit = "" if q["unit"] is None else f" {q['unit']}"
        s = q["statistics"]
        if s is None:
            print(f"  {q['quantity']}: no statistics, since a sample did not give its values")
            continue
        low, middle, high = s["percentiles"].values()
        print(f"  {q['quantity']}: {s['mean']:.6g} ± {s['standard_error']:.2g}{unit} (mean)")
        print(f"    standard deviation {s['standard_deviation']:.3g}{unit}")
        print(f"    5 %, 50 % and 95 %: {low:.6g}, {middle:.6g}, {high:.6g}{unit}")
        for name, r in s["correlations"].items():
            print(f"    correlation with {name}: {'-' if r is None else f'{r:.2f}'}")
    print(f"table: {Path(result['directory']) / 'uncertainty.csv'}")


def _text_optimise(result: dict[str, Any]) -> None:
    print(f"{result['status']}: {result['case']}")
    best, objective = result["best"], result["objective"]
    ended = "ended" if result["converged"] else "did not end"
    print(f"  the search {ended}, after {len(result['points'])} runs")
    if best is None:
        print("  no point that was solved meets every constraint")
    else:
        given = ", ".join(f"{name} = {value}" for name, value in best["parameters"].items())
        print(f"  best: {given} ({best['directory']})")
        print(f"    to {objective['goal']} {objective['of']}")
        for column, value in zip(result["quantities"], best["values"], strict=True):
            unit = "" if column["unit"] is None else f" {column['unit']}"
            print(f"    {column['quantity']}: {value:.6g}{unit}")
        if best["at_limit"]:
            print(f"    at a limit: {', '.join(best['at_limit'])}")
    print(f"table: {Path(result['directory']) / 'optimisation.csv'}")


def _text_compare(result: dict[str, Any]) -> None:
    print(f"{result['status']}: {result['title']}")
    for backend in result["backends"]:
        engine = backend["engine"] or "-"
        print(f"  {backend['name']} ({engine}): {backend['status']}")
    for rule in result["rules"]:
        spread = ", ".join("-" if s is None else f"{s:.3g}" for s in rule["spread"])
        norm = "" if rule["norm"] is None else f" {rule['norm']}"
        print(
            f"  {rule['rule']} {rule['subject']}{norm}: spread of the {rule['measured']}"
            f" {spread or 'not measured'}"
        )
    print(f"report: {Path(result['directory']) / 'comparison.md'}")


def _text_picture(result: dict[str, Any]) -> None:
    p = result["picture"]
    print(Path(result["directory"]) / p["file"])
    print(
        f"  {p['field']} ({p['component']}), t = {p['time']:g} s, {p['view']}: "
        f"{p['low']:g} {p['unit']} (dark) to {p['high']:g} {p['unit']} (light)"
    )


def _text_query(result: dict[str, Any]) -> None:
    kind = result["query"]
    if kind == "contents":
        print(f"{result['status']}: {result['directory']}")
        _text_problem(result["problem"])
        for b in result["blocks"] or []:
            print(f"  block {b['block']} ({b['status']}): {', '.join(b['fields']) or '-'}")
        for f in result["fields"]:
            times = f["times"]
            steps = (
                f"{len(times)} steps, t = {times[0]:g} to {times[-1]:g} s" if len(times) > 1 else ""
            )
            print(f"  {f['field']} ({f['rank']}, {f['unit']}) {steps}".rstrip())
        for r in result["regions"]:
            print(f"  {_region(r)}")
        return
    if kind == "checks":
        print(f"{result['status']}: " + ("all passed" if result["passed"] else "not all passed"))
        for c in result["checks"]:
            of = "" if c["physics"] is None else f" of {c['physics']}"
            print(f"  {c['check']}{of}: {c['status'].replace('_', ' ')}: {c['reason']}")
        for e in result["credibility"] or []:
            if e["check"] in OF_THE_CASE or e["check"] == "mesh_quality":
                of = "" if e["subject"] is None else f" of {e['subject']}"
                name, status = (e[k].replace("_", " ") for k in ("check", "status"))
                print(f"  {name}{of}: {status}: {e['reason']}")
        for a in result["assumptions"] or []:
            name, status = (a[key].replace("_", " ") for key in ("assumption", "status"))
            print(f"  assumption of {a['physics']}, {name}: {status}: {a['reason']}")
        return
    if kind == "convergence":
        verdict = {True: "converged", False: "did not converge", None: "not reported"}
        print(f"{result['status']}: {verdict[result['converged']]}")
        for r in result["history"]:
            at = "" if r["time"] is None else f"t = {r['time']:g} s  "
            residual = "not finite" if r["residual"] is None else f"{r['residual']:.3e}"
            print(f"  {at}iteration {r['iteration']}  residual {residual}")
        for m in result["messages"]:
            print(f"  {m['severity']}: {m['text']}")
        return
    if "plot" in result:
        print(f"plot: {Path(result['directory']) / result['plot']}")
    if kind == "history":
        print(f"{result['field']} ({result['unit']})")
        for name in ("min", "max"):
            print(f"  {name} {result[name]:.6g} at t = {result[f'{name}_at']:g} s")
        print(
            f"  first {result['first']:.6g}, last {result['last']:.6g}, mean {result['mean']:.6g}"
        )
        print("  time (s)  value")
        for at, value in zip(result["times"], result["values"], strict=True):
            print(f"  {at:.6g}  {value:.6g}")
        return
    where = f" on {result['region']}" if result.get("region") else ""
    print(f"{result['field']}{where} at t = {result['time']:g} s ({result['unit']})")
    if kind == "probe":
        for row in result.get("points") or [result]:
            at = ", ".join(f"{c:g}" for c in row["point"])
            for v in row["values"]:
                print(f"  {v['component']} at ({at}): {v['value']:.6g}")
    elif kind == "line":
        _text_line(result)
    elif kind == "integral":
        print(f"  measure: {result['measure']:.6g} {result['measure_unit']}")
        for v in result["integrals"]:
            print(f"  integral of {v['component']}: {v['value']:.6g} {result['integral_unit']}")
    else:
        for row in result["statistics"]:
            mean = "-" if row["mean"] is None else f"{row['mean']:.6g}"
            print(f"  {row['component']}: min {row['min']:.6g}, max {row['max']:.6g}, mean {mean}")


def _text_line(result: dict[str, Any]) -> None:
    for row in result["profiles"]:
        low, high = (", ".join(f"{c:g}" for c in row[f"{m}_at"]) for m in ("min", "max"))
        print(
            f"  {row['component']}: min {row['min']:.6g} at ({low}), "
            f"max {row['max']:.6g} at ({high})"
        )
    print("  " + "  ".join(["distance (m)", *(row["component"] for row in result["profiles"])]))
    for i, distance in enumerate(result["distances"]):
        values = [row["values"][i] for row in result["profiles"]]
        shown = ["outside" if v is None else f"{v:.6g}" for v in values]
        print("  " + "  ".join([f"{distance:.6g}", *shown]))


def _text_job(job: dict[str, Any]) -> None:
    step = f", at {job['step']}" if job["step"] else ""
    after = "" if job["seconds"] is None else f" after {job['seconds']:.0f} s"
    print(f"{job['job']}: {job['state']}{after}{step}")
    print(f"{job['command']} of {job['file']} into {job['directory']}")
    outcome = job["outcome"]
    if outcome is None:
        return
    if outcome["result"] is not None:
        _TEXT[outcome["command"]](outcome["result"])
    for issue in outcome["issues"]:
        where = f" {issue['pointer']}" if issue["pointer"] else ""
        print(f"{issue['severity']}: {issue['code']}{where}: {issue['message']}")


def _text_status(result: dict[str, Any]) -> None:
    if "job" in result:
        _text_job(result["job"])
        return
    for job in result["jobs"]:
        print(f"{job['job']}  {job['state']}  {job['command']}  {job['directory']}")


def _text_logs(result: dict[str, Any]) -> None:
    for line in result["lines"]:
        print(line)
    print(f"({result['file']}, {result['state']})", file=sys.stderr)


_TEXT: dict[str, Callable[[dict[str, Any]], None]] = {
    "errors": _text_errors,
    "schema": _text_schema,
    "examples": _text_examples,
    "inspect": _text_inspect,
    "catalog": _text_catalog,
    "backends": _text_backends,
    "check": _text_check,
    "run": _text_run,
    "dry-run": _text_dry_run,
    "report": _text_report,
    "verify": _text_verify,
    "study": _text_study,
    "sweep": _text_sweep,
    "uncertainty": _text_uncertainty,
    "optimise": _text_optimise,
    "compare": _text_compare,
    "query": _text_query,
    "picture": _text_picture,
    "start": _text_job,
    "status": _text_status,
    "logs": _text_logs,
    "cancel": _text_status,
}


# --- the commands ------------------------------------------------------------------------


def _call(args: argparse.Namespace) -> Outcome:
    command = args.command
    if command == "errors":
        return commands.errors()
    if command == "schema":
        return commands.schema(args.name, args.at)
    if command == "inspect":
        return commands.inspect(Path(args.file))
    if command == "examples":
        output = None if args.output is None else Path(args.output)
        return commands.examples(args.name, output=output)
    if command == "catalog":
        return commands.catalog(args.name)
    if command == "backends":
        return commands.backends()
    if command == "check":
        return commands.check(
            Path(args.case), backend=args.backend, strict=args.strict, wall_time=args.wall_time
        )
    if command == "run":
        output = None if args.output is None else Path(args.output)
        return commands.run(
            Path(args.case),
            output=output,
            backend=args.backend,
            wall_time=args.wall_time,
            retry_alternatives=args.retry_alternatives,
            continues=None if args.continues is None else Path(args.continues),
        )
    if command == "dry-run":
        return commands.dry_run(Path(args.case), backend=args.backend, wall_time=args.wall_time)
    if command == "verify":
        output = None if args.output is None else Path(args.output)
        return commands.verify(
            Path(args.benchmark), output=output, backend=args.backend, wall_time=args.wall_time
        )
    if command == "study":
        output = None if args.output is None else Path(args.output)
        return commands.study(
            Path(args.case),
            quantities=args.quantity,
            levels=args.levels,
            ratio=args.ratio,
            output=output,
            backend=args.backend,
            wall_time=args.wall_time,
        )
    if command == "sweep":
        output = None if args.output is None else Path(args.output)
        return commands.sweep(
            Path(args.case),
            vary=args.vary,
            quantities=args.quantity,
            output=output,
            backend=args.backend,
            wall_time=args.wall_time,
        )
    if command == "uncertainty":
        output = None if args.output is None else Path(args.output)
        return commands.uncertainty(
            Path(args.case),
            vary=args.vary,
            quantities=args.quantity,
            samples=args.samples,
            seed=args.seed,
            output=output,
            backend=args.backend,
            wall_time=args.wall_time,
        )
    if command == "optimise":
        output = None if args.output is None else Path(args.output)
        return commands.optimise(
            Path(args.case),
            vary=args.vary,
            minimise=args.minimise,
            maximise=args.maximise,
            subject_to=args.subject_to,
            runs=args.runs,
            tolerance=args.tolerance,
            output=output,
            backend=args.backend,
            wall_time=args.wall_time,
        )
    if command == "compare":
        output = None if args.output is None else Path(args.output)
        return commands.compare(
            Path(args.benchmark), output=output, backends=args.backend, wall_time=args.wall_time
        )
    if command == "query":
        return commands.query(
            Path(args.directory),
            args.kind,
            block=args.block,
            field=args.field,
            region=args.region,
            points=args.point,
            start=args.start,
            end=args.end,
            samples=args.samples,
            time=args.time,
            plot=args.plot,
        )
    if command == "picture":
        return commands.picture(
            Path(args.directory),
            args.field,
            block=args.block,
            component=args.component,
            time=args.time,
            view=args.view,
        )
    if command == "start":
        return commands.start(
            Path(args.file),
            command=args.job_command,
            output=None if args.output is None else Path(args.output),
            backend=args.backend,
            wall_time=args.wall_time,
            retry_alternatives=args.retry_alternatives,
            continues=None if args.continues is None else Path(args.continues),
            quantities=args.quantity,
            levels=args.levels,
            ratio=args.ratio,
            vary=args.vary,
            samples=args.samples,
            seed=args.seed,
            minimise=args.minimise,
            maximise=args.maximise,
            subject_to=args.subject_to,
            runs=args.runs,
            tolerance=args.tolerance,
        )
    if command == "status":
        return commands.status(args.job, wait=args.wait)
    if command == "logs":
        return commands.logs(args.job, file=args.file, lines=args.lines)
    if command == "cancel":
        return commands.cancel(args.job)
    assert command == "report"
    return commands.report(Path(args.directory))


def _coordinate(text: str) -> float | str:
    """Return a coordinate as a number, or as it was given, for its unit."""
    try:
        return float(text)
    except ValueError:
        return text


_VALUES = (
    'a parameter of the case and its values, such as "size=5 mm, 10 mm"; give it once per '
    "parameter, and every combination is solved"
)
_DISTRIBUTION = (
    'an uncertain parameter of the case and its distribution: "k=normal(45 W/(m*K), 3 W/(m*K))" '
    'with the mean and the standard deviation, "size=uniform(9 mm, 11 mm)" with the limits, or '
    '"k=lognormal(45 W/(m*K), 0.1)" with the median and the standard deviation of the logarithm; '
    "give it once per parameter"
)


_LIMITS = (
    'a parameter of the case and the limits it may take, such as "size=5 mm, 20 mm"; give it '
    "once per parameter"
)


def _search_arguments(p: argparse.ArgumentParser, when: str) -> None:
    for goal in ("minimise", "maximise"):
        p.add_argument(
            f"--{goal}",
            metavar="TEXT",
            help=f"{when}the objective: a quantity as for `omsys sweep`, or a parameter varied",
        )
    p.add_argument(
        "--subject-to",
        action="append",
        metavar="TEXT",
        help=f'{when}a constraint, such as "max von_mises_stress <= 100 MPa"; give it once each',
    )
    p.add_argument("--runs", type=int, help=f"{when}the most runs (default: {RUNS})")
    p.add_argument(
        "--tolerance",
        type=float,
        help=f"{when}the search ends when its steps are below this share of each parameter's "
        f"range (default: {TOLERANCE:g})",
    )


def _vary_argument(p: argparse.ArgumentParser, help: str) -> None:
    p.add_argument("--vary", action="append", metavar="NAME=VALUES", help=help)


def _sample_arguments(p: argparse.ArgumentParser, when: str) -> None:
    p.add_argument("--samples", type=int, help=f"{when}how many samples (default: {DRAWS})")
    p.add_argument(
        "--seed", type=int, help=f"{when}the same seed draws the same samples (default: {SEED})"
    )


def _quantity_argument(p: argparse.ArgumentParser, when: str) -> None:
    p.add_argument(
        "--quantity",
        action="append",
        metavar="TEXT",
        help=f'{when}a number to measure, such as "max von_mises_stress in hole", "integral '
        'temperature" or "probe displacement.x at 0.1, 20 mm", or "final position" of a state of '
        "a dynamic system; give it once per number",
    )


def _study_arguments(p: argparse.ArgumentParser, when: str) -> None:
    p.add_argument("--levels", type=int, help=f"{when}how many meshes (default: {LEVELS})")
    p.add_argument(
        "--ratio",
        type=float,
        help=f"{when}between the element sizes of two meshes (default: {RATIO:g})",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level ``omsys`` argument parser."""
    parser = _Parser(prog="omsys", description="Orchestrator for engineering simulation.")
    parser.add_argument("--version", action="version", version=f"omsys {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", parser_class=_Parser)

    def command(name: str, help: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help, description=help[0].upper() + help[1:] + ".")
        p.add_argument("--json", action="store_true", help="print omsys-output/v1 JSON")
        return p

    p = command("inspect", "list the domains and boundaries of a geometry, without meshing it")
    p.add_argument("file", help="a case file, or a STEP, .geo or .msh file")
    command("errors", "list every error code omsys can report, with how to fix it")
    p = command(
        "schema",
        "print a published schema: case files, run records, benchmarks, backend manifests "
        "or command output",
    )
    p.add_argument(
        "name", nargs="?", default="case", help="case, run, output, benchmark or manifest"
    )
    p.add_argument(
        "--at",
        metavar="POINTER",
        help="only the part at this JSON pointer into the document, such as /geometry",
    )
    p = command("examples", "list the complete cases that ship with omsys, or print one")
    p.add_argument("name", nargs="?", help="the example to print; omit to list them")
    p.add_argument("--output", "-o", help="write its case and geometry file into this folder")
    p = command("catalog", "list the physics catalog, or show one entry")
    p.add_argument("name", nargs="?", help="a catalog entry, such as heat_transfer")
    command("backends", "list the installed backends and their capabilities")
    p = command("check", "validate a case file without meshing or solving")
    p.add_argument("case", help="the case file")
    p.add_argument("--backend", help="also check the case against this backend and the limits")
    p.add_argument("--strict", action="store_true", help="warn about numbers without units")
    p.add_argument("--wall-time", help="with --backend: the wall time a run would ask for")
    p = command("run", "run a case into a new run directory, with its run.json and report")
    p.add_argument("case", help="the case file")
    p.add_argument(
        "--backend",
        help="the backend to use; needed when several are installed. For a case of several "
        "physics blocks, one for all, or one each: BLOCK=NAME,BLOCK=NAME",
    )
    p.add_argument("--output", "-o", help="the new run directory (default: runs/<case name>-<n>)")
    p.add_argument(
        "--wall-time",
        help='the run\'s wall time, at most the limit, e.g. "10 min" (default: the limit)',
    )
    p.add_argument(
        "--retry-alternatives",
        action="store_true",
        help="after a failed solve, try the other solver settings the case leaves open, "
        "then, with --backend auto, the other backends; every attempt is recorded",
    )
    p.add_argument(
        "--continue",
        dest="continues",
        metavar="RUN",
        help="the directory of an earlier run of this case, to go on from its latest checkpoint; "
        "the case may have a later end",
    )
    p = command(
        "dry-run",
        "mesh a case and count the unknowns of each system, without solving; "
        "leaves no run directory",
    )
    p.add_argument("case", help="the case file")
    p.add_argument("--backend", help="the backend to count with; needed when several are installed")
    p.add_argument("--wall-time", help='the dry run\'s wall time, at most the limit, e.g. "1 min"')
    p = command("report", "write the report of a run again from its run.json")
    p.add_argument("directory", help="the run directory")
    p = command(
        "query",
        "query a run's results: contents, stats, probe, line, integral, history, convergence or "
        "checks",
    )
    p.add_argument("directory", help="the run directory")
    p.add_argument(
        "kind",
        help="contents, stats, probe, line, integral, history (of a state of a dynamic system), "
        "convergence or checks",
    )
    p.add_argument(
        "field",
        nargs="?",
        help="a result field or state, for stats, probe, line, integral and history",
    )
    p.add_argument("--block", help="for a run of several physics blocks: the one to query")
    p.add_argument("--region", help="a region or boundary of the mesh (default: the whole mesh)")
    p.add_argument(
        "--point",
        nargs="+",
        action="append",
        type=_coordinate,
        metavar="X",
        help='for probe: the point, in metres or with a unit, as "10 mm"; give it once per point',
    )
    for end in ("start", "end"):
        p.add_argument(
            f"--{end}", nargs="+", type=_coordinate, metavar="X", help=f"for line: its {end}"
        )
    p.add_argument(
        "--samples", type=int, help=f"for line and history: how many to read (default: {SAMPLES})"
    )
    p.add_argument("--time", type=float, help="the step's time in seconds (default: the last)")
    p.add_argument(
        "--plot",
        action="store_true",
        help="for line and history: also draw it as an SVG file in the run directory",
    )
    p = command("picture", "draw a result field of a run as a PNG image in its directory")
    p.add_argument("directory", help="the run directory")
    p.add_argument("field", help="a result field")
    p.add_argument("--block", help="for a run of several physics blocks: the one to draw")
    p.add_argument("--component", help="one component, such as x or xy (default: the magnitude)")
    p.add_argument("--time", type=float, help="the step's time in seconds (default: the last)")
    p.add_argument("--view", help="for a mesh in three dimensions: outside (default) or inside")
    p = command("verify", "run a verification benchmark and report each of its rules")
    p.add_argument("benchmark", help="the benchmark file")
    p.add_argument("--backend", help="the backend to use; needed when several are installed")
    p.add_argument(
        "--output", "-o", help="the new directory for its runs (default: runs/<benchmark>-<n>)"
    )
    p.add_argument("--wall-time", help='each level\'s wall time, at most the limit, e.g. "10 min"')
    p = command("study", "solve a case on ever finer meshes and estimate the mesh's error")
    p.add_argument("case", help="the case file; its own mesh is the finest")
    _quantity_argument(p, "")
    _study_arguments(p, "")
    p.add_argument("--backend", help="the backend to use; needed when several are installed")
    p.add_argument(
        "--output", "-o", help="the new directory for its runs (default: runs/<case>-<n>)"
    )
    p.add_argument("--wall-time", help='each level\'s wall time, at most the limit, e.g. "10 min"')
    p = command("sweep", "solve a case for every combination of some parameters' values")
    p.add_argument("case", help="the case file, with the values to vary under `parameters`")
    _vary_argument(p, _VALUES)
    _quantity_argument(p, "")
    p.add_argument("--backend", help="the backend to use; needed when several are installed")
    p.add_argument(
        "--output", "-o", help="the new directory for its runs (default: runs/<case>-<n>)"
    )
    p.add_argument("--wall-time", help='each point\'s wall time, at most the limit, e.g. "10 min"')
    p = command("uncertainty", "give the spread of a case's results from uncertain parameters")
    p.add_argument("case", help="the case file, with the uncertain values under `parameters`")
    _vary_argument(p, _DISTRIBUTION)
    _quantity_argument(p, "")
    _sample_arguments(p, "")
    p.add_argument("--backend", help="the backend to use; needed when several are installed")
    p.add_argument(
        "--output", "-o", help="the new directory for its runs (default: runs/<case>-<n>)"
    )
    p.add_argument("--wall-time", help='each sample\'s wall time, at most the limit, e.g. "10 min"')
    p = command("optimise", "search the parameters' values that make a result best")
    p.add_argument("case", help="the case file, with the values to vary under `parameters`")
    _vary_argument(p, _LIMITS)
    _search_arguments(p, "")
    p.add_argument("--backend", help="the backend to use; needed when several are installed")
    p.add_argument(
        "--output", "-o", help="the new directory for its runs (default: runs/<case>-<n>)"
    )
    p.add_argument("--wall-time", help='each run\'s wall time, at most the limit, e.g. "10 min"')
    p = command("compare", "run a benchmark on several backends and report them side by side")
    p.add_argument("benchmark", help="the benchmark file")
    p.add_argument(
        "--backend",
        action="append",
        help="a backend to run it on; give it once per backend (default: every installed one)",
    )
    p.add_argument(
        "--output", "-o", help="the new directory for the runs (default: runs/<benchmark>-<n>)"
    )
    p.add_argument("--wall-time", help='each level\'s wall time, at most the limit, e.g. "10 min"')
    p = command("start", "start a command that solves as a job and return at once")
    p.add_argument("job_command", metavar="COMMAND", help=", ".join(commands.JOB_COMMANDS))
    p.add_argument("file", help="the case file, or the benchmark file for verify")
    p.add_argument("--backend", help="as for the command started")
    p.add_argument("--output", "-o", help="the new directory to write into, as for the command")
    p.add_argument("--wall-time", help="as for the command started")
    p.add_argument("--retry-alternatives", action="store_true", help="for run: as for `omsys run`")
    p.add_argument(
        "--continue", dest="continues", metavar="RUN", help="for run: as for `omsys run`"
    )
    _quantity_argument(p, "for study, sweep and uncertainty: ")
    _study_arguments(p, "for study: ")
    _vary_argument(p, "for sweep, uncertainty and optimise: as for the command")
    _sample_arguments(p, "for uncertainty: ")
    _search_arguments(p, "for optimise: ")
    p = command("status", "tell a job's state, step and outcome, or list every job")
    p.add_argument("job", nargs="?", help="the job, as `omsys start` named it")
    p.add_argument("--wait", help='wait up to this long for the job to end, e.g. "5 min"')
    p = command("logs", "print the end of one of a job's logs")
    p.add_argument("job", help="the job, as `omsys start` named it")
    p.add_argument("--file", help="the log, as the result lists them (default: the latest)")
    p.add_argument("--lines", type=int, default=50, help="how many lines (default: 50)")
    p = command("cancel", "stop a job and the engines it started; its run directory stays")
    p.add_argument("job", help="the job, as `omsys start` named it")
    sub.add_parser(
        "mcp",
        help="serve these commands as MCP tools over standard input and output",
        description="Serve these commands as MCP tools over standard input and output.",
    )
    return parser


def _serve_mcp() -> int:
    try:
        from omsys.cli.mcp import serve
    except ImportError as err:
        issue = Issue(
            "cli.mcp_unavailable",
            "",
            f"the MCP server needs the mcp package: {err}",
            fix="install omsys with its mcp extra: pip install 'omsys[mcp]'",
        )
        _print_issues([issue])
        return EXIT_ISSUES
    serve()
    return EXIT_OK


def _emit(command: str, outcome: Outcome, as_json: bool) -> int:
    if as_json:
        print(json.dumps(output_document(command, outcome.result, outcome.issues), indent=2))
    else:
        if outcome.result is not None:
            _TEXT[command](outcome.result)
        _print_issues(outcome.issues)
    return EXIT_OK if outcome.ok else EXIT_ISSUES


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``omsys`` command and return its exit code."""
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except UsageError as err:
        issue = Issue("cli.usage", "", str(err), fix="run `omsys <command> --help`")
        if as_json:
            print(json.dumps(output_document("omsys", None, [issue]), indent=2))
        else:
            parser.print_usage(sys.stderr)
            print(str(err), file=sys.stderr)
        return EXIT_USAGE
    if args.command is None:
        parser.print_help(sys.stdout)
        return EXIT_OK
    if args.command == "mcp":
        return _serve_mcp()
    try:
        with terminated_as_interrupted():
            outcome = _call(args)
    except KeyboardInterrupt:
        issue = Issue("run.interrupted", "", f"omsys {args.command} was interrupted")
        if args.json:
            print(json.dumps(output_document(args.command, None, [issue]), indent=2))
        return EXIT_INTERRUPTED
    except Exception as err:  # reported as a coded document, never as a traceback
        outcome = Outcome(None, [commands.unexpected(args.command, err)])
    return _emit(args.command, outcome, args.json)
