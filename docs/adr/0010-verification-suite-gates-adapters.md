# 0010. Shared verification suite gates every adapter

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0032](0032-benchmark-tolerances.md), [0062](0062-verification-harness.md), [0071](0071-benchmarks-for-every-end-to-end-check.md)

## Context

An orchestrator's credibility rests on whether its answers are right. Showing the same case on several engines with matching answers is the project's strongest trust signal.

## Decision

- Each physics in the catalog has canonical benchmarks: **manufactured solutions** (exact solutions built for testing), **convergence-rate checks**, and **standard benchmarks** (e.g. NAFEMS, Ghia lid-driven cavity, the Turek cylinder-flow benchmark).
- Every backend claiming a capability must pass the benchmarks for it before the adapter is accepted.
- Results are compared across backends as well as against references.
- Small versions run in CI on every change; larger versions run on a schedule.
- Every new capability lands together with its verification benchmark.

## Consequences

- Benchmarks are written as ordinary omsys case files plus expected results and tolerances, so they double as examples.
- Benchmark tolerances need agreed rules (set in [0032](0032-benchmark-tolerances.md)).
