# 0127. Pictures of the results

- Status: Accepted
- Date: 2027-01-02
- Amends: [0027](0027-ai-agents-first-class.md) (rendered images), [0039](0039-run-report-and-diagnostics.md) and [0059](0059-run-report.md) (a picture in the report), [0060](0060-cli-commands.md) (the command `picture`), [0061](0061-mcp-server.md) (a tool that also returns an image)

## Context

The report listed result files and showed nothing of what is in them ([#151](https://github.com/omsys-project/omsys/issues/151)). A load on the wrong side, or a flow that enters where it should leave, is seen at once in a picture and is easily missed in numbers.

## Decision

- **Every run draws its fields at the last time** into `pictures/`: a scalar, and the magnitude of a vector. `run.json` lists them under `pictures`, with the fields left out and why. A tensor is left out.
- **The report shows them,** the HTML one inside the page itself. It is still made from the record, and now from the picture files too.
- **`omsys picture DIR FIELD`** and the MCP tool `picture` draw any other: a component, a step, a block of a coupled run. The MCP tool returns the PNG beside the document, so an agent sees it.
- **A picture shows the values in the result file,** linear between the nodes of each cell, on the mesh as it was solved. Nothing is smoothed.
- **A mesh in three dimensions has two views,** both from one fixed corner: from outside, and with the cells of the nearer half taken away. Whole cells are taken, so the face that appears is uneven but shows values at nodes only.
- **No number is written into the image.** The values of the darkest and the lightest colour stand beside it. An image says where; `omsys query` says how much.
- **A mesh too thin to see is stretched,** and the picture says so.
- **A picture that cannot be drawn never fails a run.**
- **omsys writes the PNG itself,** with numpy, which reading results needs already.

## Alternatives rejected

- **matplotlib or PyVista.** A large dependency for one kind of picture, and PyVista needs a graphics library that many servers lack. Whoever wants more opens the VTKHDF files in ParaView.
- **SVG.** It grows with the mesh, and agents take PNG.
- **The deformed shape.** It needs a scale factor, which is easily taken for the real movement. Left for later.
- **A cut through the cells.** It would show values between nodes on a surface the mesh does not have. Removing whole cells is simpler and shows the same.

## Consequences

- Plots, the PDF report and an estimate of a run's time have issues of their own.
- A run directory holds some hundred kilobytes more.
