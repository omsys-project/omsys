# 0131. Plots in the report, and no PDF

- Status: Accepted
- Date: 2027-01-02
- Amends: [0039](0039-run-report-and-diagnostics.md) and [0059](0059-run-report.md) (plots and PDF came later), [0075](0075-querying-results.md) (a plot of an answer), [0127](0127-pictures-of-results.md)

## Context

The report listed the residual of every solve in a table, where a slow rise is hard to see, and the states of a dynamic system not at all. The values along a line came as numbers only. A PDF form of the report was left open ([#198](https://github.com/omsys-project/omsys/issues/198)).

## Decision

- **The report plots the residuals** of each system over the solves, on a logarithmic scale, above their table, when a system was solved more than once.
- **The report plots the states** of a dynamic system over the time, the first 20.
- **`omsys query ... --plot`** draws the answer to a `line` or a `history`, and names the file in its result. The MCP tool has the argument `plot`. Without it nothing is written, as before.
- **A plot is an SVG file** that omsys writes itself, into `pictures/`. It has axes with numbers and units, unlike the pictures of fields, so its text must stay sharp. Of a long curve it draws the lowest and highest value of each stretch, so no peak is lost.
- **The report's plots are made again from `run.json` and the results** whenever the report is, so the record does not list them.
- **There is no PDF.** `report.html` is one file with everything in it, and every browser prints it to a PDF. Its style now has rules for printing: no row or figure is cut by the end of a page, and long lines wrap.

## Alternatives rejected

- **matplotlib.** A large dependency for curves of one kind, as [0127](0127-pictures-of-results.md) found for pictures.
- **A PDF written by omsys.** It needs a layout engine, which is a large dependency with system libraries of its own, for what a browser does already.
- **PNG for plots.** omsys would need a font to write the numbers, and a plot without them says little.

## Consequences

- An agent cannot look at a plot through MCP, since models do not take SVG. It has the numbers of the same query.
- Files of plots that were asked for stay in the run directory until it is removed.
