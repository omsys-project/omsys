# Contributing to omsys

Thank you for your interest. omsys is at an early stage; the design is recorded in [docs/adr](docs/adr/).

## Sign off your commits (DCO)

Contributions are accepted under the [Developer Certificate of Origin](https://developercertificate.org/). Sign off every commit:

```bash
git commit -s
```

This adds a `Signed-off-by:` line with your name and email. CI checks every commit in a pull request for it.

Authorship reflects human contributors only. Do not add AI tools or agents as authors or co-authors anywhere (see [AGENTS.md](AGENTS.md)).

## Development setup

omsys uses [pixi](https://pixi.sh) for environments and lockfiles ([ADR 0034](docs/adr/0034-development-tooling.md)).

```bash
pixi install
pixi install -e gmsh   # the mesher's own environment, for the Gmsh tests
pixi install -e fenicsx  # the FEniCSx backend's own environment, for its tests
pixi run precice         # builds preCICE into it, for the coupling tests
pixi install -e openfoam # the OpenFOAM backend's, whose tests also need Docker and:
pixi run openfoam-image  # the OpenFOAM container image
pixi run openfoam-precice  # builds preCICE for that container, for the coupled tests
pixi install -e vtk      # VTK alone, to open result files in tests
pixi run pre-commit install
```

Common tasks:

| Command | What it does |
|---|---|
| `pixi run check` | lint, type checks, import-layer checks, generated-code check and tests |
| `pixi run lint` | ruff lint and format check |
| `pixi run format` | apply ruff formatting and fixes |
| `pixi run typecheck` | mypy (strict on `omsys.model` and `omsys.pipeline`) |
| `pixi run imports` | import-linter layer contracts |
| `pixi run test` | pytest |
| `pixi run codegen` | regenerate the Python classes from the schema after a schema change |
| `pixi run codegen-check` | fail if the committed generated classes are out of date (part of `check` and CI) |
| `pixi run reference-docs` | regenerate the reference pages (physics catalog, error codes) after changing the catalog or the error codes |
| `pixi run docs` | build the documentation site with strict link checks |
| `pixi run docs-serve` | preview the documentation locally |

## Branches and pull requests

Nobody pushes to `main` directly, maintainers included ([ADR 0041](docs/adr/0041-access-branches-and-protection.md)). The workflow:

1. Create a short-lived branch from `main`, named by type: `feat/…`, `fix/…`, `docs/…`, `adr/NNNN-…` or `chore/…`. Outside contributors work from a fork.
2. Commit with sign-off (`git commit -s`) and run `pixi run check` before pushing.
3. If the change is visible to users, add a line under **Unreleased** in [CHANGELOG.md](CHANGELOG.md), and update `README.md` and the docs wherever they no longer match.
4. Open a pull request. It can merge once the required checks pass (CI and DCO sign-off), the branch is up to date with `main`, and review threads are resolved.
   Each night CI also runs every test on macOS and the benchmarks on the newest version of each engine ([ADR 0086](docs/adr/0086-nightly-ci.md)). A pull request that changes `.github/workflows/nightly.yml` runs that tier too.
5. Pull requests are squash-merged: the title becomes the commit title on `main`, so write it as a clear summary. The branch is deleted automatically.

## Releases

Releases are cut from `main` by pushing a signed tag `vX.Y.Z`; a workflow checks, builds and publishes to PyPI, and creates the GitHub Release from the changelog. See [ADR 0042](docs/adr/0042-versioning-and-releases.md).

## Architecture rules

Read [docs/architecture.md](docs/architecture.md) first. In short:

- Four layers, each importing only the ones inside it: `omsys.model` ← `omsys.pipeline` ← `omsys.adapters` ← `omsys.cli` ([ADR 0021](docs/adr/0021-layered-architecture.md)). CI enforces this.
- Adapters import only `omsys.model` and `omsys.pipeline.interfaces`. Pipeline code that is not part of the public interfaces goes under `omsys.pipeline.internal`, which adapters are forbidden to import.
- Changes to the schema, the physics catalog or the backend contract start with a written proposal and end with a new ADR.
- Every new capability lands with its verification benchmark ([ADR 0010](docs/adr/0010-verification-suite-gates-adapters.md)).

## Architecture decision records

To change a decision, add a new ADR under `docs/adr/` that supersedes or amends the old one, and add it to the index in `docs/adr/README.md`. Accepted ADRs are not rewritten.
