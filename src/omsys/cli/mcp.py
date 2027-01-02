"""The MCP server: one tool per command, each returning the ``omsys-output/v1`` document (ADR 0061).

The server holds no logic of its own. Every tool calls the same function in
:mod:`omsys.cli.commands` as the CLI, so the two cannot drift apart (ADR 0027).
It speaks MCP over standard input and output, through the official ``mcp``
package, which is imported only here.
"""

from __future__ import annotations

import json
import signal
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.types import CallToolResult, ContentBlock, TextContent, ToolAnnotations
from pydantic import Field

from omsys import __version__
from omsys.model.errors import Issue
from omsys.pipeline.internal.pictures import VIEWS
from omsys.pipeline.internal.query import KINDS, SAMPLES

from . import commands
from .commands import JOB_COMMANDS, SCHEMAS, Outcome
from .examples import EXAMPLES
from .stopping import Commands

INSTRUCTIONS = """\
omsys checks and runs engineering simulations described in case files (YAML, schema
omsys/v0.1). Every tool returns an omsys-output/v1 document: `ok`, the command's
`result`, and `issues`, each with a stable code, a JSON pointer into the case file and,
where possible, alternatives and a fix. Paths are files on the machine running omsys;
give absolute paths.

Most cases are fields on a geometry. A case whose `problem.kind` is `dynamic_system`
states ordinary differential equations instead and has no mesh: start from the example
`oscillator`, read `schema` with the name `dynamic_system`, and `query` a state's `history`.

The loop: `inspect` a geometry file to see what it holds; start from one of the
`examples`; read the `catalog` entry of its physics, and `schema` with `at` for the part
of the case you write; `check` it and fix each issue at its pointer; `dry_run` it to see
its size and its `problem` in words, with the total of each load: compare that with what
was asked, and show it to the person who asked; `run` it; then `query` the run
directory. Give `backend` "auto" to have omsys choose the backend by recorded rules.
Query `checks` first: take numbers only from a run whose checks passed, and say which
were not checked. Its `assumptions` say whether the model fits the results: report one
that may not hold. Its `credibility` lists what is known of the result and what was not
checked: pass both on with the numbers, and never call a result validated, since omsys
compares none with measured data. Then query `stats`, `probe`, `line` or `integral` for
the numbers you need rather than estimating them, and look at a `picture` of a field to
see whether it is what was meant. For a number that matters, `study` the
case on coarser meshes too, and give the number with the error of its mesh. To see how
a number depends on a value, name the value under `parameters` and `sweep` it; when
the value is uncertain, give `uncertainty` its distribution; to find the best value,
`optimise` it between limits. With
`retry_alternatives`, a failed solve is tried again with the settings the case leaves
open; every attempt is recorded. A command that solves and may take longer than
your client waits for a tool: `start` it as a job, follow it with `status` (its `wait`
returns as soon as the job ends) and `logs`, and `cancel` it if it goes wrong; the
finished job's `outcome` is the document the command would have returned. omsys reports
only numbers its solvers computed.
"""

TOOL_NAMES = (
    "check",
    "run",
    "dry_run",
    "report",
    "study",
    "sweep",
    "uncertainty",
    "optimise",
    "verify",
    "compare",
    "query",
    "picture",
    "start",
    "status",
    "logs",
    "cancel",
    "schema",
    "inspect",
    "examples",
    "catalog",
    "backends",
    "errors",
)


def _shown(description: str, *, choices: tuple[str, ...] = ()) -> Any:
    """Describe a parameter in the tool's input schema, with its values if they are few.

    The values are shown, not enforced: a value outside them reaches omsys, which
    answers with a document and a stable code, as the CLI does (ADR 0044).
    """
    extra: dict[str, Any] | None = {"enum": list(choices)} if choices else None
    return Field(description=description, json_schema_extra=extra)


CASE = Annotated[str, _shown("Absolute path of the case file (YAML or JSON, omsys/v0.1).")]
BACKEND = Annotated[
    str | None,
    _shown(
        'An installed backend\'s name, as `backends` lists them, or "auto" to have omsys '
        "choose by its recorded rules. Needed when several are installed. For a case of "
        'several physics blocks, one for all of them, or one each: "BLOCK=NAME,BLOCK=NAME".'
    ),
]
WALL_TIME = Annotated[
    str | float | None,
    _shown(
        'Wall time to ask for, at most the user\'s limit: a quantity such as "10 min", or seconds.'
    ),
]
QUANTITIES = Annotated[
    list[str],
    _shown(
        "What to measure, each as `KIND FIELD[.COMPONENT]`, then `in REGION` or `at X, Y[, Z]`; "
        "KIND is max, min, mean, integral or probe; for a state of a dynamic system max, min, "
        "mean or final. Such as `max von_mises_stress in hole`, "
        "`integral temperature` or `probe displacement.x at 0.1, 20 mm`. For a coupled case, "
        "end with `of BLOCK`."
    ),
]
VARY = Annotated[
    list[str],
    _shown(
        "The parameters to vary, each as `NAME=VALUE, VALUE, ...`, such as `size=5 mm, 10 mm`. "
        "The case names them under `parameters`. Every combination is solved."
    ),
]
DISTRIBUTIONS = Annotated[
    list[str],
    _shown(
        "The uncertain parameters, each with its distribution: "
        "`k=normal(45 W/(m*K), 3 W/(m*K))` with the mean and the standard deviation, "
        "`size=uniform(9 mm, 11 mm)` with the limits, or `k=lognormal(45 W/(m*K), 0.1)` with the "
        "median and the standard deviation of the logarithm. The case names them under "
        "`parameters`. Use what is known of the value; do not make a distribution up."
    ),
]
LIMITS = Annotated[
    list[str],
    _shown(
        "The parameters to vary, 1 to 6, each with the limits it may take, such as "
        "`size=5 mm, 20 mm`. The case names them under `parameters`."
    ),
]
STUDY_LEVELS = Annotated[int | None, _shown("How many meshes, 3 or more; 3 by default.")]
STUDY_RATIO = Annotated[
    float | None, _shown("Between the element sizes of two meshes; 2 by default.")
]
OUTPUT = Annotated[
    str | None,
    _shown(
        "A new or empty directory to write into; by default one under runs/ in the server's folder."
    ),
]
BENCHMARK = Annotated[
    str, _shown("Absolute path of a verification benchmark file (omsys-benchmark/v1).")
]

JOB = Annotated[str, _shown("A job, as `start` named it.")]

_RUNNING = Commands()

_READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def _document(command: str, call: Callable[[], Outcome]) -> dict[str, Any]:
    """Run a command and wrap it in the CLI's envelope, so both return the same document.

    An error the command did not expect is a ``cli.unexpected_error`` document, as on
    the command line, never a bare tool error.
    """
    from . import output_document

    try:
        with _RUNNING.one():
            outcome = call()
    except KeyboardInterrupt:  # the server is ending
        outcome = Outcome(None, [Issue("run.interrupted", "", f"the {command} was interrupted")])
    except Exception as err:
        outcome = Outcome(None, [commands.unexpected(command, err)])
    return output_document(command, outcome.result, outcome.issues)


async def _in_thread(command: str, call: Callable[[], Outcome]) -> dict[str, Any]:
    """Run a command that may take long in a worker thread.

    When the session ends the server does not wait for the thread here: ``serve`` stops
    the command and waits for its record.
    """
    return await anyio.to_thread.run_sync(lambda: _document(command, call), abandon_on_cancel=True)


def build_server() -> MCPServer:
    """Build the MCP server and its tools."""
    server = MCPServer(name="omsys", version=__version__, instructions=INSTRUCTIONS)

    @server.tool(
        title="Check a case file",
        description=(
            "Validate a case file without meshing or solving. With `backend`, also check "
            "it against that backend's capabilities and the user's limits, with `wall_time` "
            'the wall time a run would ask for (e.g. "10 min"); `backend` "auto" asks '
            "every installed backend and returns the one omsys would choose, and why. "
            "`strict` warns about numbers written without units."
        ),
        annotations=_READ_ONLY,
    )
    async def check(
        case: CASE,
        backend: BACKEND = None,
        strict: Annotated[bool, _shown("Warn about numbers written without units.")] = False,
        wall_time: WALL_TIME = None,
    ) -> dict[str, Any]:
        return await _in_thread(
            "check",
            lambda: commands.check(Path(case), backend=backend, strict=strict, wall_time=wall_time),
        )

    @server.tool(
        title="Count a case's unknowns",
        description=(
            "Dry-run a case file: validate it, mesh it and have the backend set up each "
            "system it would solve, without solving. Returns the mesh's dimension, nodes "
            "and cells and the unknowns of each system, the same numbers a run records "
            "in diagnostics.dofs. Refused as `run` would be before solving; what only "
            "assembling or solving finds, such as a value that is not finite, is not "
            "caught. Leaves no run directory. `backend` is needed when several are "
            'installed; "auto" chooses as `run` would.'
        ),
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def dry_run(
        case: CASE,
        backend: BACKEND = None,
        wall_time: WALL_TIME = None,
    ) -> dict[str, Any]:
        return await _in_thread(
            "dry-run",
            lambda: commands.dry_run(Path(case), backend=backend, wall_time=wall_time),
        )

    @server.tool(
        title="Run a case",
        description=(
            "Run a case file: validate, mesh, solve, and write run.json and the report "
            "into a new run directory. `output` names the directory, which must be new or "
            "empty; by default runs/<case name>-<n> under the server's working folder. "
            '`backend` is needed when several are installed; "auto" has omsys choose '
            "by explicit rules, recorded with every backend's answer in run.json's "
            '`selection`. `wall_time` asks for less than the user\'s limit, e.g. "10 min". '
            "`retry_alternatives` tries the solver settings the case leaves open, then, "
            'with "auto", the other backends, after a failed solve; every attempt is '
            "recorded. `continues` goes on from the checkpoint of a run that was stopped or is "
            "to last longer. Returns the status, the backend, how it was chosen, the attempts "
            "and the run directory; "
            "read run.json there for the full record."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def run(
        case: CASE,
        output: OUTPUT = None,
        backend: BACKEND = None,
        wall_time: WALL_TIME = None,
        retry_alternatives: Annotated[
            bool,
            _shown(
                "After a failed solve, try the solver settings the case leaves open, then, "
                'with "auto", the other backends; every attempt is recorded.'
            ),
        ] = False,
        continues: Annotated[
            str | None,
            _shown(
                "The directory of an earlier run of this case in time, to go on from its latest "
                "checkpoint. The case may have a later end."
            ),
        ] = None,
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        return await _in_thread(
            "run",
            lambda: commands.run(
                Path(case),
                output=directory,
                backend=backend,
                wall_time=wall_time,
                retry_alternatives=retry_alternatives,
                continues=None if continues is None else Path(continues),
            ),
        )

    @server.tool(
        title="Write a run report again",
        description="Write report.md and report.html of a run again from its run.json.",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def report(
        directory: Annotated[str, _shown("Absolute path of a run directory.")],
    ) -> dict[str, Any]:
        return await _in_thread("report", lambda: commands.report(Path(directory)))

    @server.tool(
        title="Run a verification benchmark",
        description=(
            "Run a verification benchmark file (omsys-benchmark/v1): run its case once per "
            "refinement level, or once, measure each result against the exact solution or "
            "the published values and report every rule as passed or failed, with the "
            "measured errors and values and, for the rate rules, the convergence rates. "
            "`output` names the new or empty directory for the runs; by default "
            "runs/<benchmark name>-<n>. `backend` is needed when several are installed; "
            '"auto" chooses for each level\'s run. '
            "`wall_time` bounds each level's run, at most the user's limit."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def verify(
        benchmark: BENCHMARK,
        output: OUTPUT = None,
        backend: BACKEND = None,
        wall_time: WALL_TIME = None,
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        return await _in_thread(
            "verify",
            lambda: commands.verify(
                Path(benchmark), output=directory, backend=backend, wall_time=wall_time
            ),
        )

    @server.tool(
        title="Estimate the error of a case's mesh",
        description=(
            "Solve a case on its own mesh and on coarser ones, and estimate from each "
            "quantity's values how far the last may be from that of an ever finer mesh: the "
            "observed order, the value extrapolated to an element size of zero, and the grid "
            "convergence index `gci`. Where the values do not behave as that needs, `verdict` "
            "and `reason` say so, with the warning `study.no_estimate` and no `gci`: then the "
            "mesh is too coarse, or the quantity has no limit, as a stress at a sharp corner. "
            "It says nothing about the time step or the model. `wall_time` bounds each run."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def study(
        case: CASE,
        quantities: QUANTITIES,
        levels: STUDY_LEVELS = None,
        ratio: STUDY_RATIO = None,
        output: OUTPUT = None,
        backend: BACKEND = None,
        wall_time: WALL_TIME = None,
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        return await _in_thread(
            "study",
            lambda: commands.study(
                Path(case),
                quantities=quantities,
                levels=levels,
                ratio=ratio,
                output=directory,
                backend=backend,
                wall_time=wall_time,
            ),
        )

    @server.tool(
        title="Solve a case for several values of its parameters",
        description=(
            "Solve a case for every combination of the values `vary` gives its parameters, and "
            "return each quantity at each point, also as the table `sweep.csv`. Every point is "
            "checked before the first is solved, and has a run directory of its own. A point "
            "that fails has the error `sweep.point_failed` and null values; the others are "
            "solved all the same. `wall_time` bounds each run."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def sweep(
        case: CASE,
        vary: VARY,
        quantities: QUANTITIES,
        output: OUTPUT = None,
        backend: BACKEND = None,
        wall_time: WALL_TIME = None,
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        return await _in_thread(
            "sweep",
            lambda: commands.sweep(
                Path(case),
                vary=vary,
                quantities=quantities,
                output=directory,
                backend=backend,
                wall_time=wall_time,
            ),
        )

    @server.tool(
        title="Give the spread of a result from uncertain parameters",
        description=(
            "Solve a case for samples of its uncertain parameters and return, for each quantity, "
            "its mean with the standard error, its standard deviation, its 5 %, 50 % and 95 % "
            "percentiles and its correlation with each parameter. Every sample is checked before "
            "the first is solved. It stops at one that fails, without statistics. The spread comes "
            "from these parameters alone, not from the mesh or the model. `wall_time` bounds each "
            "run."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def uncertainty(
        case: CASE,
        vary: DISTRIBUTIONS,
        quantities: QUANTITIES,
        samples: Annotated[int | None, _shown("10 to 1000; 50 by default.")] = None,
        seed: Annotated[
            int | None, _shown("The same seed draws the same samples; 1 by default.")
        ] = None,
        output: OUTPUT = None,
        backend: BACKEND = None,
        wall_time: WALL_TIME = None,
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        return await _in_thread(
            "uncertainty",
            lambda: commands.uncertainty(
                Path(case),
                vary=vary,
                quantities=quantities,
                samples=samples,
                seed=seed,
                output=directory,
                backend=backend,
                wall_time=wall_time,
            ),
        )

    @server.tool(
        title="Search the parameters' values that make a result best",
        description=(
            "Search the values of a case's parameters, between limits, that make a quantity or a "
            "parameter smallest or largest while constraints are met. Give `minimise` or "
            "`maximise`. Every point is a run of its own. `best` is the best point solved that "
            "meets every constraint; `at_limit` names the parameters whose limit it is at. The "
            "search finds a best point near where it searched, and does not show that there is no "
            "better one elsewhere. Errors of the mesh that change from point to point can "
            "mislead it: check the best point with `study`. `wall_time` bounds each run."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def optimise(
        case: CASE,
        vary: LIMITS,
        minimise: Annotated[
            str | None, _shown("A quantity, such as `max temperature`, or a parameter varied.")
        ] = None,
        maximise: Annotated[str | None, _shown("As `minimise`.")] = None,
        subject_to: Annotated[
            list[str] | None,
            _shown(
                "Constraints, each a quantity, `<=` or `>=`, and a value with its unit, such as "
                "`max von_mises_stress <= 100 MPa`."
            ),
        ] = None,
        runs: Annotated[int | None, _shown("The most runs; 100 by default.")] = None,
        tolerance: Annotated[
            float | None,
            _shown(
                "The search ends when its steps are below this share of each parameter's range; "
                "0.01 by default."
            ),
        ] = None,
        output: OUTPUT = None,
        backend: BACKEND = None,
        wall_time: WALL_TIME = None,
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        return await _in_thread(
            "optimise",
            lambda: commands.optimise(
                Path(case),
                vary=vary,
                minimise=minimise,
                maximise=maximise,
                subject_to=subject_to,
                runs=runs,
                tolerance=tolerance,
                output=directory,
                backend=backend,
                wall_time=wall_time,
            ),
        )

    @server.tool(
        title="Compare backends on a benchmark",
        description=(
            "Run a verification benchmark file on several backends, each into a folder "
            "of its own, judge each by the benchmark's rules and report what each "
            "measured side by side, with the spread between them, in comparison.md and "
            "comparison.html. A spread is reported, never judged: the comparison fails "
            "only when a backend fails the rules. `backends` names two or more, each "
            "once; by default every installed backend. `output` names the new or empty "
            "directory; by default runs/<benchmark name>-<n>. `wall_time` bounds each "
            "level's run, at most the user's limit."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def compare(
        benchmark: BENCHMARK,
        output: OUTPUT = None,
        backends: Annotated[
            list[str] | None,
            _shown("Two or more installed backends, each once; by default every one."),
        ] = None,
        wall_time: WALL_TIME = None,
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        return await _in_thread(
            "compare",
            lambda: commands.compare(
                Path(benchmark), output=directory, backends=backends, wall_time=wall_time
            ),
        )

    @server.tool(
        title="Draw a result field",
        description=(
            "Draw a field of a finished run and return the image, a PNG also written into the "
            "run directory's `pictures`. The image has no numbers in it: `low` and `high` in "
            "the document are the values of its darkest and lightest colour, which the strip "
            "at its right shows. Look at it to see where things happen and whether the shape "
            "and the boundary conditions are as meant; take numbers from `query`. A run draws "
            "its fields itself at the last time, as its report shows."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def picture(
        run: Annotated[str, _shown("Absolute path of a run directory.")],
        field: Annotated[str, _shown("A result field, as `query` `contents` lists them.")],
        block: Annotated[
            str | None, _shown("Which block, for a run of several physics blocks.")
        ] = None,
        component: Annotated[
            str | None,
            _shown("One component; default a vector's magnitude. A tensor needs one, as `xx`."),
        ] = None,
        time: Annotated[float | None, _shown("A step's time in seconds; default the last.")] = None,
        view: Annotated[
            str | None,
            _shown(
                "For a mesh in three dimensions: `outside`, the default, or `inside`, with the "
                "cells of the nearer half taken away.",
                choices=VIEWS,
            ),
        ] = None,
    ) -> Annotated[CallToolResult, dict[str, Any]]:
        document = await _in_thread(
            "picture",
            lambda: commands.picture(
                Path(run), field, block=block, component=component, time=time, view=view
            ),
        )
        text = json.dumps(document, indent=2, ensure_ascii=False)
        content: list[ContentBlock] = [TextContent(type="text", text=text)]
        if document["result"] is not None:
            made = document["result"]
            file = Path(made["directory"]) / made["picture"]["file"]
            content.append(Image(path=file).to_image_content())
        return CallToolResult(content=content, structured_content=document)

    @server.tool(
        title="Query a run's results",
        description=(
            "Answer a question about a run's results, from the run directory `run` and "
            "omsys's own reading of its result files; nothing is estimated. `kind` is "
            "`contents` (the fields, their components and times, and the mesh's regions), "
            "`stats` (per component, the minimum and maximum at the nodes with where they "
            "are, and the mean), `probe` (the field interpolated at `point`, or at each of "
            "`points`), `line` (the field at evenly spaced `samples` from `start` to `end`, "
            "with the minimum and maximum over them; null outside the mesh), "
            "`integral` (of each component, over a region, a boundary or the whole mesh), "
            "`history` (a state of a dynamic system over the time, with its first, last, "
            "smallest and largest values and its mean), "
            "`convergence` (the solver's history and messages, also for a failed run) or "
            "`checks` (the checks after the solve: convergence, and the energy or force "
            "balance, each passed, failed or not checked, with its terms). "
            "`field` names a result field; `region` a region or boundary of the mesh "
            "(default: the whole mesh); `time` a step's time in seconds (default: the last). "
            "A run of several physics blocks has results for each: `contents` lists them, "
            "and every other question needs one as `block`."
        ),
        annotations=_READ_ONLY,
    )
    async def query(
        run: Annotated[str, _shown("Absolute path of a run directory.")],
        kind: Annotated[str, _shown("What to ask.", choices=KINDS)],
        block: Annotated[
            str | None,
            _shown("Which block, for a run of several physics blocks; see `contents`."),
        ] = None,
        field: Annotated[str | None, _shown("A result field, as `contents` lists them.")] = None,
        region: Annotated[
            str | None,
            _shown(
                "A region or boundary of the mesh, as `contents` lists them; "
                "default the whole mesh."
            ),
        ] = None,
        point: Annotated[
            list[float | str] | None,
            _shown(
                "For `probe`: the point's coordinates, each a number in metres or a length "
                'with its unit, e.g. "10 mm".'
            ),
        ] = None,
        points: Annotated[
            list[list[float | str]] | None,
            _shown("For `probe`: several points, instead of `point`."),
        ] = None,
        start: Annotated[
            list[float | str] | None, _shown("For `line`: its first end, as `point`.")
        ] = None,
        end: Annotated[
            list[float | str] | None, _shown("For `line`: its other end, as `point`.")
        ] = None,
        samples: Annotated[
            int | None, _shown(f"For `line` and `history`: how many to read; default {SAMPLES}.")
        ] = None,
        time: Annotated[float | None, _shown("A step's time in seconds; default the last.")] = None,
        plot: Annotated[
            bool,
            _shown(
                "For `line` and `history`: also draw it as an SVG file in the run directory, "
                "for a person; the result names the file."
            ),
        ] = False,
    ) -> dict[str, Any]:
        return await _in_thread(
            "query",
            lambda: commands.query(
                Path(run),
                kind,
                block=block,
                field=field,
                region=region,
                points=[*([] if point is None else [point]), *(points or [])] or None,
                start=start,
                end=end,
                samples=samples,
                time=time,
                plot=plot,
            ),
        )

    @server.tool(
        title="Start a command that solves as a job",
        description=(
            "Start `run`, `verify`, `study`, `sweep`, `uncertainty` or `optimise` in a process of "
            "its own and return at once with the job's name and the directory it writes into. The "
            "job goes on if this server stops. `file` is the case file, or the benchmark file for "
            "`verify`; the other arguments are those of the command. Refused with "
            "`limits.too_many_jobs` when as many runs as the user's limit allows are going. Follow "
            "the job with `status` and `logs`; stop it with `cancel`."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def start(
        file: Annotated[str, _shown("Absolute path of the case or benchmark file.")],
        command: Annotated[str, _shown("What to start.", choices=JOB_COMMANDS)] = "run",
        output: OUTPUT = None,
        backend: BACKEND = None,
        wall_time: WALL_TIME = None,
        retry_alternatives: Annotated[
            bool, _shown("For `run` only: as its argument of this name.")
        ] = False,
        continues: Annotated[
            str | None, _shown("For `run` only: as its argument of this name.")
        ] = None,
        quantities: Annotated[
            list[str] | None, _shown("For `study`, `sweep` and `uncertainty`: as theirs.")
        ] = None,
        levels: Annotated[int | None, _shown("For `study` only.")] = None,
        ratio: Annotated[float | None, _shown("For `study` only.")] = None,
        vary: Annotated[
            list[str] | None, _shown("For `sweep`, `uncertainty` and `optimise`: as theirs.")
        ] = None,
        samples: Annotated[int | None, _shown("For `uncertainty` only.")] = None,
        seed: Annotated[int | None, _shown("For `uncertainty` only.")] = None,
        minimise: Annotated[str | None, _shown("For `optimise` only.")] = None,
        maximise: Annotated[str | None, _shown("For `optimise` only.")] = None,
        subject_to: Annotated[list[str] | None, _shown("For `optimise` only.")] = None,
        runs: Annotated[int | None, _shown("For `optimise` only.")] = None,
        tolerance: Annotated[float | None, _shown("For `optimise` only.")] = None,
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        return await _in_thread(
            "start",
            lambda: commands.start(
                Path(file),
                command=command,
                output=directory,
                backend=backend,
                wall_time=wall_time,
                retry_alternatives=retry_alternatives,
                continues=None if continues is None else Path(continues),
                quantities=quantities,
                levels=levels,
                ratio=ratio,
                vary=vary,
                samples=samples,
                seed=seed,
                minimise=minimise,
                maximise=maximise,
                subject_to=subject_to,
                runs=runs,
                tolerance=tolerance,
            ),
        )

    @server.tool(
        title="Follow a job",
        description=(
            "Return a job's state: `running` with its current step, `finished`, `cancelled`, "
            "or `lost` when its process died. A job that ended has its `outcome`, the "
            "document the command would have returned: read its `ok` and `issues`, since "
            "this tool's own `ok` only says that the question was answered. `wait`, such as "
            '"2 min", returns as soon as the job ends, or after that time. Without `job`, '
            "lists every job, the newest first."
        ),
        annotations=_READ_ONLY,
    )
    async def status(
        job: Annotated[str | None, _shown("A job, as `start` named it; omit to list them.")] = None,
        wait: Annotated[
            str | float | None,
            _shown(
                'How long to wait for the job to end, at most an hour: a time such as "2 min", '
                "or seconds. Keep it below what your client allows a tool."
            ),
        ] = None,
    ) -> dict[str, Any]:
        return await _in_thread("status", lambda: commands.status(job, wait=wait))

    @server.tool(
        title="Read a job's logs",
        description=(
            "Return the last `lines` of one of a job's logs, while it runs or after: its "
            "own, each step's, or an engine's. Without `file`, the log written to last. "
            "`files` lists them all."
        ),
        annotations=_READ_ONLY,
    )
    async def logs(
        job: JOB,
        file: Annotated[str | None, _shown("A log, as `files` lists them.")] = None,
        lines: Annotated[int, _shown("How many lines, 1 to 1000.")] = 50,
    ) -> dict[str, Any]:
        return await _in_thread("logs", lambda: commands.logs(job, file=file, lines=lines))

    @server.tool(
        title="Cancel a job",
        description=(
            "Stop a job and every engine it started, and return its state once it has "
            "stopped. Its run directory stays, with a run.json that says it was interrupted."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def cancel(job: JOB) -> dict[str, Any]:
        return await _in_thread("cancel", lambda: commands.cancel(job))

    @server.tool(
        title="Get a published schema",
        description=(
            "Return a JSON Schema: `case` for case files, `run` for run.json records, "
            "`output` for the documents these tools return, `benchmark` for verification "
            "benchmark files, `manifest` for backend capability manifests. The case schema "
            "is long: with `at`, a JSON pointer into the case such as `/geometry`, `/mesh` or "
            "`/physics/NAME/boundary_conditions`, only that part is returned, with the "
            "definitions it uses."
        ),
        annotations=_READ_ONLY,
    )
    def schema(
        name: Annotated[str, _shown("Which schema.", choices=tuple(SCHEMAS))] = "case",
        at: Annotated[
            str | None,
            _shown("A JSON pointer into the document, as issues give them; default all of it."),
        ] = None,
    ) -> dict[str, Any]:
        return _document("schema", lambda: commands.schema(name, at))

    @server.tool(
        title="List the parts of a geometry",
        description=(
            "List the domains and boundaries of a geometry, without meshing or solving: each "
            "one's tag, the named regions that hold it, its length, area or volume, its centre, "
            "the box around it, and for a flat boundary its normal. Use it before writing "
            "`regions` for a STEP or .geo file, and to see what a selector picks."
        ),
        annotations=_READ_ONLY,
    )
    async def inspect(
        file: Annotated[
            str,
            _shown(
                "Absolute path of a case, or of a STEP, .geo or .msh file. Of a case, only the "
                "geometry and the regions are read: the rest may be missing."
            ),
        ],
    ) -> dict[str, Any]:
        return await _in_thread("inspect", lambda: commands.inspect(Path(file)))

    @server.tool(
        title="Get a complete example case",
        description=(
            "List the complete, tested cases that ship with omsys or, with `name`, return "
            "one: a case on a built-in shape, on shapes combined, on a Gmsh .geo file with "
            "physical groups, and on a STEP file whose parts the case selects. With `output`, "
            "its files are written into that folder, ready to run; nothing is overwritten."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, open_world_hint=False
        ),
    )
    def examples(
        name: Annotated[
            str | None, _shown("An example; omit to list them.", choices=tuple(EXAMPLES))
        ] = None,
        output: Annotated[
            str | None, _shown("Absolute path of a folder to write its files into.")
        ] = None,
    ) -> dict[str, Any]:
        directory = None if output is None else Path(output)
        return _document("examples", lambda: commands.examples(name, output=directory))

    @server.tool(
        title="Read the physics catalog",
        description=(
            "List the physics a case can use or, with `name`, return one entry: its "
            "equation, assumptions, parameters, boundary conditions, result fields, "
            "examples and documentation."
        ),
        annotations=_READ_ONLY,
    )
    def catalog(
        name: Annotated[
            str | None, _shown("A physics type, such as heat_transfer; omit to list them.")
        ] = None,
    ) -> dict[str, Any]:
        return _document("catalog", lambda: commands.catalog(name))

    @server.tool(
        title="List the backends",
        description=(
            "List the installed backends and the mesher, each with its capability "
            "manifest and whether its environment starts."
        ),
        annotations=_READ_ONLY,
    )
    async def backends() -> dict[str, Any]:
        return await _in_thread("backends", commands.backends)

    @server.tool(
        title="List the error codes",
        description="List every error code omsys can report, with how to fix it.",
        annotations=_READ_ONLY,
    )
    def errors() -> dict[str, Any]:
        return _document("errors", commands.errors)

    return server


def serve() -> None:
    """Serve MCP over standard input and output until the client closes it.

    Commands still running then are stopped, with their engines, and so they are when the
    server is told to end. A job started with ``start`` goes on.
    """
    signal.signal(signal.SIGTERM, _RUNNING.end)
    try:
        build_server().run("stdio")
    finally:
        _RUNNING.stop()
