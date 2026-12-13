# 0042. Versioning and releases

- Status: Accepted
- Date: 2026-12-13

## Decision

### Version numbers

- omsys uses **Semantic Versioning** (`MAJOR.MINOR.PATCH`).
- It stays at **0.x** until the schema and the backend contract are stable. In 0.x, a minor version may contain breaking changes.
- The first release (end of M5) is **0.1.0**. **1.0.0** means a commitment not to break the schema and backend contract within a major version.
- The **case-file schema is versioned separately** (`omsys/vX.Y`, [0005](0005-yaml-and-json-schema.md)). Each release states which schema versions it reads.

### Changelog

- `CHANGELOG.md` follows the Keep a Changelog format.
- Every pull request with a user-visible change adds a line under **Unreleased**.

### Release process

Releases are driven by pushing a tag:

1. A pull request moves the Unreleased entries under the new version in `CHANGELOG.md` and sets the version in `pyproject.toml`.
2. After it merges, the maintainer tags that commit on `main` (`git tag -s vX.Y.Z`) and pushes the tag.
3. The `release.yml` workflow:
   - checks that the tag matches the version in `pyproject.toml`,
   - re-runs the checks,
   - builds the sdist and wheel,
   - publishes to **PyPI through Trusted Publishing** (no stored API tokens), from a protected `pypi` environment,
   - creates the **GitHub Release** with that version's changelog section.
4. **conda-forge:** a recipe is submitted once; after that, conda-forge's bot opens an update pull request for each new PyPI release, which a maintainer merges.
5. Backend **container images** are published to the GitHub Container Registry once backends exist.

The PyPI project name is reserved before the first release by registering a *pending publisher* for this repository's `release.yml`.

## Consequences

- Releases need no secrets in the repository.
- A release can only come from a commit already on `main`, which has passed the required checks ([0041](0041-access-branches-and-protection.md)).
- The release workflow is only exercised by an actual tag push.
