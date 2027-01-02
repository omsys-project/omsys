# 0099. Values along a line, at several points, and with units

- Status: Accepted
- Date: 2027-01-02
- Amends: [0075](0075-querying-results.md) (the kinds of query, and how a point is given)

## Context

A query gave statistics over a region, integrals, and the value at one point in metres. Velocity profiles, stress along a section and temperature through a wall are common questions, and each took one call per point ([#157](https://github.com/omsys-project/omsys/issues/157)). In a trial, an agent asked for the lowest velocity on a cavity's centreline probed it every 0.5 mm.

## Decision

- **`query line`** takes a field, a `start`, an `end` and a number of `samples`, 101 unless given and at most 10 001. It reads the field at evenly spaced places, both ends included, as `probe` does, and returns the distance of each from `start`, its value per component and, for a vector, its magnitude. It also returns the minimum and the maximum over the samples, with where they are.
- **The minimum and maximum are over the samples, and the answer says so.** The extreme of the field between two samples is not searched for. A finer line comes closer to it.
- **A sample outside the mesh has no value:** null in JSON, and `outside` counts them. A line may cross a hole, and an end on a curved boundary may lie just outside the cells. When every sample is outside, the query is refused with `query.line_outside_mesh`.
- **`query probe` takes several points.** One point gives the document it always gave. Several give `points`, a list with the point and values of each. A point outside the mesh refuses the whole query, since each was asked for by name.
- **A coordinate is a number in metres or a length with its unit,** such as `10 mm`, as in a case file. Results stay in metres.

## Alternatives rejected

- **Finding the exact extreme along the line.** It needs the field's extremes within each cell crossed, which a user does not expect from a list of samples.
- **Refusing a line that leaves the mesh.** A section through a plate with a hole is one question.

## Consequences

- The output schema has two more forms of a query's result; the others are unchanged.
- The cells are prepared once per query, so a line costs little more than a point.
