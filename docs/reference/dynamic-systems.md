# Dynamic systems

A case of the kind `dynamic_system` states ordinary differential equations: quantities that change in time and not from place to place. It has no geometry, mesh or materials ([ADR 0130](../adr/0130-dynamic-systems.md)).

```yaml
schema: omsys/v0.1
problem: {kind: dynamic_system}
system:
  constants:
    m: 2 kg
    k: 800 N/m
    c: 4 N*s/m
  states:
    position: {initial: 10 mm, rate: velocity}
    velocity:
      initial: 0 m/s
      scale: 0.1 m/s
      rate: "-(k*position + c*velocity)/m"
solver:
  time: {end: 2 s, every: 10 ms}
```

`omsys examples oscillator` writes this case, and `omsys schema dynamic_system` prints the schema.

## States and rates

Each state has the value it starts from and its `rate`, how fast it changes. An equation of second order is written as two: the rate of the position is the velocity, and the rate of the velocity is the acceleration.

A rate is an [expression](expressions.md#grammar) of the states, the constants and the time `t`, which is in seconds. Every state and constant carries its unit, and omsys checks that each rate has the dimension of its state over time. A number without a unit has no dimension, so a function such as `sin` needs its argument without one: `sin(w*t)` with `w` in 1/s. Give temperatures in K.

`scale` is a typical size of the state. It says which errors are too small to matter, and is needed only for a state that starts from 0.

## Time and tolerance

| Key | Meaning | Default |
|---|---|---|
| `solver.time.start` | The time at the start | 0 s |
| `solver.time.end` | The time at the end | needed |
| `solver.time.every` | The time between two written results | a hundredth of the whole |
| `solver.tolerance` | The largest error of a time step, relative to the size of each state | 1e-6 |

The solver chooses its own time steps, but never one longer than half of `every`.

**Set `every` shorter than the shortest thing that happens in `t`.** A pulse in a rate that begins and ends between two looks of the solver is stepped over, by both runs of the [check](#checks), which then passes although the result is wrong. This concerns only rates that use `t`, and the run's record and report say so for such a system.

## Checks

Every system is solved twice, with the tolerance you give and with one ten times tighter, and the results are those of the second. If a state changes by more than 0.001 of its largest size between the two, the run fails with `check.depends_on_tolerance`. This happens when the tolerance is too loose, and in a chaotic system after some time, where no tolerance gives the states.

A state that grows without limit, or a rate that has no value any more, ends the run with `backend.solver_failed` and the time it got to.

omsys does not check that the equations describe the real object.

## Results

`results/states.csv` has the time in its first column, `t`, and a column for each state, in SI. `history` reads one state, with its smallest and largest value, when they occur, and its mean:

```bash
omsys query runs/oscillator history position
```

`min` and `max` are those of the written times, so a peak between two of them is missed by a little: write more often where it matters.

A [sweep](cli.md) varies the `parameters` of the case and measures `final`, `max`, `min` or `mean` of a state, such as `--quantity "final position"`.

## Backends

The [`fenicsx`](backends/fenicsx.md) backend solves dynamic systems, with an implicit Runge-Kutta method of PETSc that suits stiff systems too. Other backends refuse them with `backend.unsupported_kind`.
