# 0016. Five-step backend adapter contract and plugin discovery

- Status: Accepted
- Date: 2026-12-13
- Amended by: [0039](0039-run-report-and-diagnostics.md) (sixth step, `diagnostics()`), [0051](0051-backend-contract-v1.md) (stateless signatures, typed messages)

## Decision

Every backend adapter implements five steps:

1. `capabilities()` returns the capability manifest ([0008](0008-capability-manifests-fail-fast.md)).
2. `validate(model)` checks a model against that manifest and reports unsupported items.
3. `translate(model) -> native case` writes the engine's own inputs (a dolfinx script, an OpenFOAM case folder, an MFEM setup) to disk.
4. `run(native case, resources)` launches the solver in its isolated environment ([0012](0012-isolated-backend-runners.md)), under MPI if requested ([0009](0009-mpi-from-first-release.md)).
5. `collect() -> neutral results` converts the output to the neutral formats with catalog field names ([0014](0014-neutral-formats-and-run-record.md)).

Adapters are discovered through Python **entry points** in the group `omsys.backends`, so anyone can publish an `omsys-backend-<name>` package that omsys finds automatically.

All inputs and outputs of the five steps are serializable, so they can cross process boundaries.

## Consequences

- The native case written by `translate` is always inspectable, so users and developers can see exactly what the engine received.
- Adapters may import only the public surface: `omsys.model` and the interfaces in `omsys.pipeline` ([0021](0021-layered-architecture.md)).
- The contract is versioned; adapters declare which contract version they implement.
