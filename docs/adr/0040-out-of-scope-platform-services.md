# 0040. No web app, database or cluster platform in the core

- Status: Accepted
- Date: 2026-12-13

## Decision

Out of scope for the core project:

- a web frontend,
- a database server (e.g. PostgreSQL),
- Kubernetes, Prometheus and similar platform services,
- a library of engineering design codes and standards.

A web interface or hosted service can be built later as a **separate project** on the Python API and MCP server.

Optimisation and uncertainty quantification stay deferred ([0025](0025-deferred-features.md)) but go on the post-release roadmap, built on **OpenMDAO** and **OpenTURNS**.

## Consequences

- The core stays a library, a CLI and an MCP server that one small team can maintain.
- Run data lives in files (neutral formats and `run.json`, [0014](0014-neutral-formats-and-run-record.md)).
