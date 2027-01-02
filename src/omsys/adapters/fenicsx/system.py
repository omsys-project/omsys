"""Dynamic systems on PETSc's time integrators (ADR 0130).

The system is integrated by an implicit Runge-Kutta method of order 5 whose steps follow an
estimate of their error, so that a system with very fast and very slow parts needs no other
method. It is integrated twice, the second time with a tolerance ten times smaller: how much
the results change says how far to trust them. Runs in the worker of the ``fenicsx``
environment, on one process.
"""

from __future__ import annotations

import csv
import math
import time
from itertools import pairwise
from pathlib import Path
from typing import Any

from omsys.model.errors import Issue
from omsys.model.expressions import evaluate_constant
from omsys.model.systems import TIME, output_times, parse_rate
from omsys.model.weak_forms import FormNode
from omsys.pipeline.interfaces import Resources, SISystem, SystemOutcome

METHOD = "5"
"""PETSc's ARKIMEX 5, used implicitly for the whole system: ARK5(4)8L[2]SA of Kennedy and
Carpenter (2003), which is L-stable, with an embedded method of order 4."""
TIGHTER = 10.0
"""The second run has a tolerance this many times smaller."""
MOST_STEPS = 1_000_000
STALLED = 20_000
"""Evaluations of the rates without getting on in time after which the run stops."""
RESULT = "states.csv"


class NotFinite(ArithmeticError):
    """A rate has no finite value."""

    def __init__(self, state: str, at: float, why: str) -> None:
        """Say which state's rate, and when."""
        super().__init__(f"the rate of {state!r} has no finite value at t = {at:.6g} s: {why}")


class OutOfTime(Exception):
    """The wall time is over."""


Slope = dict[int, float]
Value = tuple[float, Slope]
"""A value and its derivatives by the number of the state, those that are 0 left out."""


def evaluate(node: FormNode, names: dict[str, Value]) -> Value:
    """Return the value of a part of a rate and its derivatives by the states."""
    if node.op == "number":
        return node.value, {}
    if node.op == "name":
        found = names.get(node.name)
        return found if found is not None else (evaluate_constant(node.name), {})
    a, da = evaluate(node.parts[0], names)
    if node.op == "negate":
        return -a, {k: -v for k, v in da.items()}
    if len(node.parts) == 1:
        value, slope = _function(node.op, a)
        return value, {k: slope * v for k, v in da.items()}
    b, db = evaluate(node.parts[1], names)
    if node.op == "+":
        return a + b, _sum(da, 1.0, db, 1.0)
    if node.op == "-":
        return a - b, _sum(da, 1.0, db, -1.0)
    if node.op == "*":
        return a * b, _sum(da, b, db, a)
    if node.op == "/":
        return a / b, _sum(da, 1 / b, db, -a / (b * b))
    value = math.pow(a, b)
    by_base = b * math.pow(a, b - 1) if da and b != 0 else 0.0
    by_exponent = value * math.log(a) if db and a > 0 else 0.0
    return value, _sum(da, by_base, db, by_exponent)


def _sum(a: Slope, x: float, b: Slope, y: float) -> Slope:
    total = {k: x * v for k, v in a.items()}
    for k, v in b.items():
        total[k] = total.get(k, 0.0) + y * v
    return total


def _function(name: str, a: float) -> tuple[float, float]:
    """Return a function of one argument and its derivative."""
    if name == "abs":
        return abs(a), math.copysign(1.0, a) if a else 0.0
    if name == "sqrt":
        root = math.sqrt(a)
        return root, 0.5 / root if root else 0.0
    value = float(getattr(math, name)(a))
    slopes: dict[str, Any] = {
        "sin": lambda: math.cos(a),
        "cos": lambda: -math.sin(a),
        "tan": lambda: 1 + value * value,
        "asin": lambda: 1 / math.sqrt(1 - a * a),
        "acos": lambda: -1 / math.sqrt(1 - a * a),
        "atan": lambda: 1 / (1 + a * a),
        "sinh": lambda: math.cosh(a),
        "cosh": lambda: math.sinh(a),
        "tanh": lambda: 1 - value * value,
        "exp": lambda: value,
        "log": lambda: 1 / a,
    }
    return value, float(slopes[name]())


class _Integration:
    """One run of the system through PETSc."""

    def __init__(self, system: SISystem, deadline: float | None) -> None:
        self.names = list(system.states)
        self.numbers: dict[str, Value] = {n: (float(v), {}) for n, v in system.constants.items()}
        names = [*self.names, *system.constants]
        self.rates = [parse_rate(s.rate, names) for s in system.states.values()]
        self.system, self.deadline = system, deadline
        self.failure: NotFinite | None = None
        self.evaluations = self.since = 0
        self.reached = system.start
        self.least = 1e-12 * max(system.end - system.start, abs(system.start))

    def values(self, at: float, x: Any) -> list[Value]:
        """Return each rate and its derivatives; :class:`NotFinite` when one has none."""
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise OutOfTime
        self.evaluations += 1
        if at > self.reached + self.least:
            self.reached, self.since = at, self.evaluations
        elif self.evaluations - self.since > STALLED:
            raise StoppedEarly(at)
        names: dict[str, Value] = dict(self.numbers)
        names[TIME] = (at, {})
        for k, name in enumerate(self.names):
            names[name] = (float(x[k]), {k: 1.0})
        found = []
        for name, rate in zip(self.names, self.rates, strict=True):
            try:
                value, slope = evaluate(rate, names)
            except (ArithmeticError, ValueError) as err:
                raise NotFinite(name, at, str(err)) from None
            if not all(map(math.isfinite, (value, *slope.values()))):
                raise NotFinite(name, at, "it is too large")
            found.append((value, slope))
        return found

    def run(self, times: list[float], tolerance: float) -> tuple[list[list[float]], int]:
        """Return the states at each time, and how many steps it took."""
        import numpy as np
        from petsc4py import PETSc

        count = len(self.names)
        comm = PETSc.COMM_SELF
        x = PETSc.Vec().createSeq(count, comm=comm)
        x.setArray([s.initial for s in self.system.states.values()])
        residual = x.duplicate()
        matrix = PETSc.Mat().createDense([count, count], comm=comm)
        matrix.setUp()
        stopped: list[OutOfTime | StoppedEarly] = []

        def function(ts: Any, at: float, x: Any, rate: Any, out: Any) -> None:
            try:
                values = [v for v, _ in self.values(at, x.getArray(readonly=True))]
            except NotFinite as err:
                self.failure = err
                values = [math.nan] * count  # the step is taken again, shorter
            except (OutOfTime, StoppedEarly) as err:
                stopped.append(err)
                raise
            out.setArray(rate.getArray(readonly=True) - np.asarray(values))

        def jacobian(ts: Any, at: float, x: Any, rate: Any, shift: float, a: Any, p: Any) -> None:
            dense = np.zeros((count, count))
            np.fill_diagonal(dense, shift)
            try:
                for row, (_, slope) in enumerate(self.values(at, x.getArray(readonly=True))):
                    for column, value in slope.items():
                        dense[row, column] -= value
            except NotFinite as err:
                self.failure = err
            except (OutOfTime, StoppedEarly) as err:
                stopped.append(err)
                raise
            p.setValues(range(count), range(count), dense)
            p.assemble()
            if a != p:
                a.assemble()

        self.values(times[0], x.getArray(readonly=True))  # a start without a rate is an error
        ts = PETSc.TS().create(comm=comm)
        ts.setProblemType(PETSc.TS.ProblemType.NONLINEAR)
        ts.setType(PETSc.TS.Type.ARKIMEX)
        ts.setARKIMEXType(METHOD)
        ts.setARKIMEXFullyImplicit(True)
        ts.setIFunction(function, residual)
        ts.setIJacobian(jacobian, matrix, matrix)
        ts.setTime(times[0])
        ts.setMaxTime(times[-1])
        ts.setMaxSteps(MOST_STEPS)
        ts.setMaxStepRejections(-1)
        ts.setMaxSNESFailures(-1)
        ts.setTimeStep((times[-1] - times[0]) * 1e-6)
        ts.setExactFinalTime(PETSc.TS.ExactFinalTime.MATCHSTEP)
        sizes = x.duplicate()
        sizes.setArray([tolerance * s.scale for s in self.system.states.values()])
        ts.setTolerances(rtol=tolerance, atol=sizes)
        ts.setTimeSpan(times)
        snes = ts.getSNES()
        snes.setTolerances(rtol=1e-10, stol=1e-12, atol=0.0, max_it=20)
        snes.getKSP().setType("preonly")
        snes.getKSP().getPC().setType("lu")
        try:
            ts.solve(x)
        except PETSc.Error:
            if stopped:
                raise stopped[0] from None
            raise
        found = [v.getArray().tolist() for v in ts.getTimeSpanSolutions()]
        if len(found) < len(times) or ts.getConvergedReason() <= 0:
            raise StoppedEarly(float(ts.getTime()))
        return found, int(ts.getStepNumber())


class StoppedEarly(Exception):
    """The integrator gave up before the end."""

    def __init__(self, at: float) -> None:
        """Say where it stopped."""
        super().__init__(f"the solver could not get past t = {at:.6g} s")


def integrate(system: SISystem, directory: Path, resources: Resources) -> SystemOutcome:
    """Follow the system to its end twice and write the states of the finer run."""
    began = time.monotonic()
    deadline = None if resources.wall_time is None else began + resources.wall_time
    directory.mkdir(parents=True, exist_ok=True)
    times = output_times(system.start, system.end, system.every)
    between = [(a + b) / 2 for a, b in pairwise(times)]
    finer = sorted([*times, *between])  # so that the two runs cannot take the same steps
    run = _Integration(system, deadline)
    settings: dict[str, Any] = {
        "ts_type": "arkimex",
        "ts_arkimex_type": METHOD,
        "ts_arkimex_fully_implicit": True,
        "ts_rtol": system.tolerance / TIGHTER,
        "compared_with_ts_rtol": system.tolerance,
    }
    try:
        loose, _ = run.run(times, system.tolerance)
        run = _Integration(system, deadline)
        found, steps = run.run(finer, system.tolerance / TIGHTER)
    except (NotFinite, StoppedEarly, OutOfTime) as err:
        return SystemOutcome(settings=settings, issues=[_issue(err, run.failure)])
    tight = found[::2]
    with (directory / RESULT).open("w", newline="", encoding="utf-8") as file:
        rows = csv.writer(file, lineterminator="\n")
        rows.writerow(["t", *system.states])
        rows.writerows([repr(t), *map(repr, row)] for t, row in zip(times, tight, strict=True))
    change = {
        name: max(abs(a[k] - b[k]) for a, b in zip(loose, tight, strict=True))
        for k, name in enumerate(system.states)
    }
    return SystemOutcome(
        file=directory / RESULT,
        steps=steps,
        change=change,
        settings=settings,
        timings={"integrate": time.monotonic() - began},
    )


def _issue(err: Exception, failure: NotFinite | None) -> Issue:
    if isinstance(err, OutOfTime):
        return Issue("backend.timed_out", "", "the run passed its wall-time limit and was stopped")
    if isinstance(err, NotFinite):
        return Issue("backend.non_finite_value", "/system/states", str(err))
    return Issue(
        "backend.solver_failed",
        "/system/states",
        str(err) + (f"; {failure}" if failure is not None else ""),
        fix="a state may grow without limit or reach a value where its rate has none: end the "
        "run before that time, or check the equations",
    )
