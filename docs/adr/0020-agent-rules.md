# 0020. Rules for AI agents, including no attribution

- Status: Accepted
- Date: 2026-12-13
- Amended by: [0043](0043-agents-md-only.md) (no `CLAUDE.md`; `AGENTS.md` only)

## Decision

- The repository has an `AGENTS.md` with instructions for all AI agents. `CLAUDE.md` only imports it, so there is one source.
- Its first rule: **agents never add their name as an author or contributor anywhere**: no co-author trailers or "generated with" lines in commits or pull requests, no entries in contributor or citation files, no attribution in file headers or docs.
- It also states the main architecture rules: the layering and public plugin surface ([0021](0021-layered-architecture.md)), schema changes only through proposal and version bump ([0005](0005-yaml-and-json-schema.md), [0015](0015-name-hosting-governance.md)), and every new capability with a verification benchmark ([0010](0010-verification-suite-gates-adapters.md)).

## Consequences

- Authorship in git history and project metadata reflects only human contributors, who sign off under the DCO ([0003](0003-license-apache-2-and-dco.md)).
