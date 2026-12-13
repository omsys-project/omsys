# 0045. Docs theme for now, and publishing on GitHub Pages

- Status: Accepted
- Date: 2026-12-13
- Refines: [0034](0034-development-tooling.md)

## Context

[0034](0034-development-tooling.md) chose MkDocs Material for the documentation site. As of 2026-12-13:

- Material for MkDocs reaches **end of life on 5 May 2027**; it gets critical and security fixes until then.
- Its successor from the same team, **Zensical**, is MIT-licensed, on conda-forge and actively developed, but at version **0.1.6**. It reads existing `mkdocs.yml` files.
- The omsys site is plain Markdown pages, so switching later is cheap.

The site content (architecture, ADRs, roadmap, plan) is already public in the repository, and agents benefit from a stable URL to read it.

## Decision

- **Stay on Material for MkDocs for now.** Decide again by **March 2027**, before its end of life, and record the outcome as a new ADR ([issue #58](https://github.com/omsys-project/omsys/issues/58)).
- **Publish the site on GitHub Pages** at `https://omsys-project.github.io/omsys/`, built with `mkdocs build --strict` and deployed by GitHub's official Pages actions on every push to `main`.

## Consequences

- The site always matches `main`; a broken link fails the build before it deploys.
- The theme decision has a deadline instead of being forgotten.
