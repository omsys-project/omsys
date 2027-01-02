# 0075. Querying a run's results: `omsys query`

- Status: Accepted
- Date: 2026-12-18
- Amended by: [0098](0098-quadrilaterals-and-hexahedra.md) (what a query reads), [0099](0099-values-along-a-line.md) (the kinds of query, and how a point is given)
- Refines: [0027](0027-ai-agents-first-class.md), [0044](0044-simulator-for-agents.md)

## Context

[0027](0027-ai-agents-first-class.md) promises result queries: statistics per field and region, a probe at a point, integrals over regions and boundaries, and the convergence history. Without them an agent that ran a case gets a result file it cannot read, and the only numbers it can report are those a benchmark measures. Milestone task M3-1 asks for `omsys query`, through `--json` and MCP ([0044](0044-simulator-for-agents.md)).

Three facts decide how it can be done:

- The result files (VTKHDF, [0058](0058-run-directory-and-record.md)) hold the mesh and the fields, but not the regions.
- The run directory keeps the mesh the backend solved on, in Gmsh's format 4.1, with a physical group per region, and `run.json` names each region with its kind and tag.
- The results of the shipped examples are Lagrange triangles and tetrahedra of order 1 or 2. LE1's are quadratic and curved.

## Decision

### The command

```text
omsys query RUN KIND [FIELD] [--region NAME] [--point X Y [Z]] [--time T]
```

The MCP tool `query` takes `run`, `kind`, `field`, `region`, `point` and `time`. It only reads. `KIND` is one of:

| Kind | Answers |
|---|---|
| `contents` | The result fields, with physics, unit, rank, component names and written times, and the mesh's regions with their kind. Nothing else needs to be known to ask the other queries. |
| `stats` | Per component: the minimum and the maximum over the nodes, with the node where each is; and the mean, the integral divided by the measure. A vector also gets a row for its magnitude. |
| `probe` | The value of each component at a point, in metres. |
| `integral` | The integral of each component, and the measure integrated over, with their units: the field's unit times `m`, `m^2` or `m^3`. |
| `convergence` | The solver's history and messages from `run.json`. It also reads a run that failed, which is when it is most needed. |

- **Where.** `--region` names a region of the mesh, a domain or a boundary. Without it, a query covers the whole mesh. A boundary's statistics are over the nodes of its facets, and its integral is over its facets.
- **When.** `--time` names a written step, in seconds. Without it, the last step.
- **Components.** They are named in the order the files hold them: `value` for a scalar, `x` to `z` for a vector, and `xx` to `zz` row by row for a tensor. This order is what the benchmarks' `component` indices count.
- **Dimensions.** In 2D an integral is per metre of thickness, since the case states no thickness. The unit says so: an area is `m^2`.

### How values are computed

- **The written field, and nothing else.** A query evaluates the field with the shape functions of its own cells. Geometry is mapped with the same functions (isoparametric), so curved quadratic cells are integrated over their curved shape.
- **Integrals** use the Grundmann–Möller rule of [0062](0062-verification-harness.md), which is exact for polynomials of degree 7. That covers quadratic fields on quadratic cells.
- **Probes** find the cell holding the point and invert its map by Newton's method. On a node, a probe gives the value written there, as the `point_value` rule reads it ([0072](0072-published-benchmark-values.md)).
- **Minimum and maximum** are taken over the nodes, where the values are written. Between nodes a quadratic field can exceed them; that is not searched for.
- **Regions** come from the run's mesh file. Its nodes are matched to the result's points by position, to within 1e-9 of the mesh's size. A domain's cells are found by their corners. A boundary's facets are read from the mesh file, with the field's values at their nodes.
- **What is read.** Only lines, triangles and tetrahedra of order 1 or 2 are read, in one piece, in VTK's order of nodes. The quadratic nodes are checked to lie near the middle of their edges, so a file in another order is refused instead of being integrated wrongly. A region needs the mesh file in ASCII format 4.1. Anything else gives `query.unsupported_result`; the whole mesh can still be queried when only the regions cannot be read.
- **Results are pure.** A query reads files and writes nothing, so asking twice gives the same answer.

### Codes

- `query.invalid_request`: an unknown kind, or an argument the kind does not take or lacks.
- `query.no_results`: the run wrote no results (or, for `convergence`, no diagnostics).
- `query.unknown_field`, `query.unknown_region`: these list the names that exist as `alternatives`.
- `query.no_step_at_time`: this lists the written times.
- `query.point_outside_mesh`: this says how far the nearest node is.
- `query.unsupported_result`.
- `query.reader_unavailable`: numpy or h5py, the `verify` extra, is missing.

A directory without a readable record gives `run.record_unreadable`, as `omsys report` does.

## Alternatives rejected

- **Region tags in the result files**, written by each backend. It changes the backend contract and every adapter, while the mesh in the run directory already holds them.
- **Interpolating with linear functions on the corners of quadratic cells.** It is simpler, but wrong by the curvature: LE1's quarter membrane would lose area.
- **Reading the results with VTK or meshio.** It is a large dependency for the core, and neither integrates over regions.
- **A query language**, such as `max(stress.yy, region=membrane)`. Five fixed kinds with named arguments are easier for an agent to get right, and each has a schema.

## Consequences

- An agent can find the largest stress, the heat through a boundary or the value at a point without reading a result file itself. Every number comes from the written result.
- The output schema gains `query_result`, one form per kind.
- The acceptance cases of M1 and M2 query their own results through the command line and MCP. They check the form of each answer; the numbers stay the benchmarks' to judge ([0071](0071-benchmarks-for-every-end-to-end-check.md)).
- Fields written in several pieces, and cells of order 3, are refused for now. Derived quantities, such as a flux through a boundary computed from the temperature gradient, are not queries; the post-solve checks (milestone task M3-3) decide where those come from.
