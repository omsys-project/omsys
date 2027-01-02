# 0106. Estimate the error of a case's mesh

- Status: Accepted
- Date: 2027-01-02
- Amends: [0054](0054-gmsh-mesher.md) (points without a size in a `.geo` file), [0060](0060-cli-commands.md) (the command `study`), [0062](0062-verification-harness.md) (the rule `mesh_study`), [0087](0087-asynchronous-jobs.md) (a study can be a job)
- Refines: [0044](0044-simulator-for-agents.md)

## Context

A run gives numbers and says nothing of how much they depend on its mesh. Asking for a converged result took a loop of cases, runs and arithmetic by hand ([#118](https://github.com/omsys-project/omsys/issues/118)). `omsys verify` measures an error against a reference, which a new problem does not have.

## Decision

- **`omsys study CASE --quantity TEXT`**, the MCP tool `study` and `omsys start study` solve the case on three meshes or more and estimate the error of its own.
- **The case's own mesh is the finest.** Each one before has every element size, those of `refine` too, a `--ratio` larger, 2 by default. So a study costs little more than the run, and never more than the case's author asked for. Distances in `refine` stay.
- **A quantity is one number,** written `KIND FIELD[.COMPONENT] [in REGION | at X, Y[, Z]] [of BLOCK]`, with the kinds `max`, `min`, `mean`, `integral` and `probe`, measured as [`omsys query`](0075-querying-results.md) does.
- **Sizes are measured,** not taken from the case: h = cells^(−1/dimension), as in [0032](0032-benchmark-tolerances.md). Two meshes whose h differ by less than 1.1 are an error, `study.not_refined`.
- **From the three finest values** come the observed order p, the value Richardson extrapolation gives for h = 0, and the grid convergence index (GCI) of the finest mesh: F |f₂ − f₃| / (r^p − 1).
- **The safety factor F** is 1.25 when p is within 10 % of the order of the method, and then the method's order is used; else it is 3, and p is used, no lower than 0.5 and no higher than the method's. This follows W. L. Oberkampf and C. J. Roy, "Verification and Validation in Scientific Computing", Cambridge, 2010, section 8.6; the index is that of P. J. Roache, J. Fluids Eng. 116(3) (1994) 405-413.
- **The order of the method** is that of the elements plus one for temperature, displacement and velocity, and that of the elements for what comes from their gradient, and for pressure.
- **No index without grounds.** When the values go up and down, grow apart, or show an order below half the method's or more than 2 above it, the study gives its `verdict` and the reason, with the warning `study.no_estimate`, and no number for the error.
- **The benchmark rule `mesh_study`** takes a quantity and its exact value: the observed order must be the expected one within a tolerance, and the exact value within the GCI.
- **A point without a size in a `.geo` file gets `mesh.size`.** Gmsh gives such a point a tenth of the model's diagonal, which silently kept every mesh from being coarser than that. Points the script gives a size keep it.

## Alternatives rejected

- **`omsys run --mesh-study`.** A run is one directory and one record; a study is several runs and a result of its own, as `verify` is.
- **Meshes finer than the case's.** Each halving in 3D costs eight times the cells or more, which the user's limits may not allow, and the case's own result would not be the one judged.
- **An index for every quantity, whatever the values do.** The largest stress at a sharp corner has no limit; a small number beside it would mislead.

## Consequences

- The estimate is of the discretisation in space alone: not of the time step, the model or the data.
- It is an estimate. Meshes made anew at each size are not copies of each other, so a value at one point or a small integral can look better or worse converged than it is.
- A study of a case that reads its mesh from a file is refused, `study.mesh_fixed`.
- Cases with a `.geo` file whose points have no size, and with a `mesh.size` above a tenth of its diagonal, now get the coarser mesh they ask for.
