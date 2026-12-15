## What and why

<!-- One or two sentences. The PR title becomes the commit title on main. -->

## Checklist

- [ ] Commits are signed off (`git commit -s`)
- [ ] `pixi run check` passes locally
- [ ] User-visible change? A line is added under **Unreleased** in `CHANGELOG.md`
- [ ] `README.md` and the docs still match what the code does (status, commands, links)
- [ ] Schema, physics catalog or backend contract changed? A new ADR is included
- [ ] New capability? Its verification benchmark is included
- [ ] New check of computed numbers? It is a benchmark file with its problem statement and reference, and its page is regenerated (`pixi run reference-docs`)
- [ ] Agent-facing behaviour (JSON output, error codes, MCP tools) changed? It is documented and tested
