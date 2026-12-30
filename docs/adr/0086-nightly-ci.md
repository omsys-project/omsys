# 0086. The nightly CI tier

- Status: Accepted
- Date: 2026-12-30
- Refines: [0031](0031-ci.md), [0029](0029-fenicsx-version-pin.md), [0030](0030-supported-platforms.md)

## Context

[0031](0031-ci.md) names what runs each night: full-size benchmarks, the coupled case, macOS and new engine versions. Milestone task M4-4 adds the tier. The coupled case comes with M5.

Known when this was written:

- Every benchmark already runs on every pull request, on Linux, in about 15 minutes with the other tests. None is held back for its size.
- GitHub's Apple silicon runners have [no nested virtualization](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), so they cannot run a container, and OpenFOAM runs in one ([0084](0084-openfoam-backend.md)).
- `pixi install` keeps the locked version of a package whose pin is removed, since it still satisfies the manifest. A job that only removed the pin would test the old version and pass.
- With dolfinx 0.11.0 instead of the pinned 0.10, three transient benchmarks failed on macOS: `time_order_bdf2`, `time_order_crank_nicolson` and `time_order_implicit_euler`. dolfinx 0.11 refuses the way the adapter interpolates an expression ("Expression was created on a different mesh").

## Decision

`.github/workflows/nightly.yml` runs every night, by hand, and on a pull request that changes it. Its jobs:

- **Linux:** every test and every benchmark, on the locked environments, as on a pull request. No benchmark is moved out of the pull-request tier. One too slow for it would run here alone.
- **macOS, on Apple silicon:** the same, without OpenFOAM. The job names what its machine cannot have in `OMSYS_TESTS_WITHOUT`, and only those tests are skipped. Any other missing environment fails the job, as it does in all of CI ([0010](0010-verification-suite-gates-adapters.md)). So nothing tests OpenFOAM on macOS in CI.
- **Newest version of each engine, one job each:** dolfinx, PyMFEM, Gmsh and OpenFOAM. `tools/newest_engines.py` moves that engine's pin in the job's checkout, then the benchmarks run. The run records name the version that ran. When nothing is newer than the pin, the job says so in its summary and runs no benchmark.

**A new version may fail without failing the night.** An upstream release is not a fault in omsys. If it turned the workflow red, it would stay red until the pin moves, and hide a real failure. The job itself is shown as failed, and its summary names the benchmarks. The pin moves in a pull request, by decision, as [0029](0029-fenicsx-version-pin.md) says.

Only the benchmarks run on new versions. The adapters' own tests assert the pinned version.

## Consequences

- Someone has to read the jobs on new versions, at the latest when a release re-checks the pins.
- An engine's newest version comes with newer versions of its dependencies, so a failure may come from one of them.
- GitHub runs a schedule only from the default branch, so the tier starts once it is merged.
- 0031 also asks for this tier before a release. The release workflow does not run it yet.
