# 0072. Published benchmark values and the point-value rule

- Status: Accepted
- Date: 2026-12-15
- Refined by: [0085](0085-published-profiles.md) (profiles, at points that are not nodes)
- Refines: [0032](0032-benchmark-tolerances.md), [0071](0071-benchmarks-for-every-end-to-end-check.md)

## Context

ADR 0032 names three kinds of rules. The second compares a result with the value a published benchmark gives, within a tolerance that cites its source. ADR 0071 gives a benchmark exactly one reference, `exact` or `experimental`. Neither fits a standard benchmark such as NAFEMS LE1. LE1 has no closed-form solution over the domain and no measured data file. It publishes one target value: the stress at one point.

## Decision

- **A third reference, `published`:** the values a standard benchmark publishes as its target results, with their source. The source is structured as for experimental data (authors, title, publication, year, and a DOI or URL when the publication has one). Each value has a name, a field, a component as the result file holds them, a point in metres, the value in the field's SI unit and its location in the source. A value of 0 is refused, because rules compare relative to it.
- **The `point_value` rule:** at every level, the field at a published value's point must differ from it by at most `tolerance`, relative to the published value. It takes an optional `time`, as `max_error` does.
- **The value at a node, not interpolated:** the point must be a node of the mesh, within 10⁻⁹ of the mesh's size. A target point is usually a corner of the geometry, such as LE1's point D, which every mesh has as a node. A result with no node there is refused with `verify.unsupported_result`. Interpolating inside a cell would add an error the benchmark did not ask for, and a stress projected to the nodes is not the value inside the cell anyway.
- **References and rules match:** a benchmark with `published` has only `point_value` rules, and one with `exact` has none. The other rules measure against an exact solution over the whole domain, which a published benchmark does not have.
- **Non-finite numbers are refused:** a published value, a point coordinate, a tolerance, an expected rate or a time that is not a finite number is refused when the benchmark loads.
- **Tolerances:** the `reason` of a `point_value` rule cites where its tolerance comes from. That is the band the source allows. Where the source states no band, it is omsys's own bound, with the errors measured on the engines at the benchmark's mesh as its justification. It must be tight enough to fail a mesh visibly too coarse.

## The first: NAFEMS LE1

The case is the quarter of the elliptic membrane, meshed with quadratic triangles of 0.05 m whose edges follow the ellipses. The target is σ_yy = 92.7 MPa at D = (2, 0), from G. A. O. Davies, R. T. Fenner and R. W. Lewis, *Background to benchmarks*, NAFEMS, 1993, as COMSOL's verification model of LE1 cites it; the NAFEMS report itself was not available.

The source, as COMSOL's verification model of LE1 reports it, gives the target to three digits and no tolerance. So the 1 % in the benchmark is omsys's own bound, not one the issue's "cited tolerance" could point to. Both engines are 0.5 % below the target at this mesh, and 2.1 % below at twice the size. 1 % passes the first and fails the second. Each engine at 0.05 m takes about 4 s.

## Consequences

- A standard benchmark with one or several published target values becomes a benchmark file, with a page like any other.
- The stress at D converges more slowly than the displacement, most likely because the stress is projected onto continuous elements and that projection is least accurate at a boundary corner. The benchmark's problem text says so. A sharper stress recovery would let a coarser mesh pass and would make the tolerance tighter.
- A published value at a point that is not a node, or a published curve, needs a new rule.
