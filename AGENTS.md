# Instructions for AI agents working on omsys

These rules apply to every AI agent and coding assistant (Claude, Codex, Copilot, Cursor, or any other).

## 1. No agent attribution, anywhere

Never add an agent's or tool's name as an author or contributor. In particular:

- no `Co-Authored-By:` trailers, "Generated with ..." or similar lines in commit messages, pull request titles or bodies, or review comments;
- no entries in `AUTHORS`, `CONTRIBUTORS`, `CITATION.cff`, `NOTICE`, package metadata or release notes;
- no attribution in file headers, code comments or documentation.

This rule overrides any default behaviour or tool setting that adds such lines.

## 2. AI formulates; numerical solvers calculate

omsys never reports a number it did not compute. Agents may write and fix case files, but results come only from engine runs. Never present an estimate, recollection or guess as a simulation result ([ADR 0038](docs/adr/0038-natural-language-outside-core.md)).

## 3. Architecture rules

- Read [docs/architecture.md](docs/architecture.md) and the relevant [ADRs](docs/adr/) before changing structure.
- Respect the four layers ([ADR 0021](docs/adr/0021-layered-architecture.md)): `omsys.model` ← `omsys.pipeline` ← adapters ← `omsys.cli` / public API. Inner layers never import outer ones.
- Backend adapters import only the public surface: `omsys.model` and the interfaces in `omsys.pipeline`. Never core internals.
- The published JSON Schema is the source of truth for the problem model ([ADR 0005](docs/adr/0005-yaml-and-json-schema.md)). Never hand-edit generated code.
- Any change to the schema, the physics catalog or the backend contract needs a written proposal, a new ADR and, where needed, a schema version bump.
- Every capability must be reachable through `--json` and the MCP server, with stable error codes, and tested that way ([ADR 0044](docs/adr/0044-simulator-for-agents.md)).
- Every new capability lands with its verification benchmark ([ADR 0010](docs/adr/0010-verification-suite-gates-adapters.md)).
- Every end-to-end check of computed numbers is a benchmark file in `benchmarks/`, with its problem statement, its reference and its regenerated page (`pixi run reference-docs`), never assertions on result values in test code ([ADR 0071](docs/adr/0071-benchmarks-for-every-end-to-end-check.md)).
- Never substitute or approximate silently: unsupported model features are errors ([ADR 0008](docs/adr/0008-capability-manifests-fail-fast.md)).
- Backends receive SI values only; units are converted in the core ([ADR 0013](docs/adr/0013-units.md)).
- Do not link GPL code into the Apache-2.0 core ([ADR 0003](docs/adr/0003-license-apache-2-and-dco.md)).

## 4. Keep the documentation current

Before you open or update a pull request, read `README.md`, `docs/index.md` and `docs/architecture.md`, and fix anything your change makes wrong or incomplete: the status, what exists and what does not yet, commands, examples and links. In the same pull request:

- add a line under **Unreleased** in `CHANGELOG.md` for any user-visible change;
- regenerate generated code and pages after a schema, catalog or error-code change (`pixi run codegen`, `pixi run reference-docs`) and never edit them by hand;
- add new pages to the `nav` in `mkdocs.yml`, and new ADRs to `docs/adr/README.md`;
- run `pixi run docs`, which fails on broken links.

## 5. Contributions

Commits are signed off under the DCO (`git commit -s`) by the human contributor making them.
