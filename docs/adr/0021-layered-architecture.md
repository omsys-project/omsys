# 0021. Four-layer architecture enforced in CI

- Status: Accepted
- Date: 2026-12-13

## Decision

The code is organised in four layers. Each layer depends only on the layers inside it.

1. **`omsys.model`** (innermost): the schema-generated classes, the physics catalog, units and validation. Plain data and rules; no input/output, no knowledge of any engine.
2. **`omsys.pipeline`**: the steps of a run (check, mesh, translate, run, collect, verify). It defines the interfaces ("ports") that backends, meshers and result writers implement, but implements none of them.
3. **Implementations of those interfaces**: backend adapters, the Gmsh and meshio mesh tools, the result writers. In-repo ones live under e.g. `omsys.adapters`; third-party ones are separate packages.
4. **`omsys.cli` and the public Python API** (outermost).

**Public surface for plugins:** `omsys.model` and the interface module of `omsys.pipeline`. Nothing else is importable by adapters.

The import rules are enforced in CI with **import-linter**.

## Consequences

- The model and pipeline can be tested without any engine installed.
- A plugin that imports internals fails CI in this repo and is unsupported outside it.
