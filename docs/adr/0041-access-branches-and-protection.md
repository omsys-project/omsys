# 0041. Access, branches and protection of `main`

- Status: Accepted
- Date: 2026-12-13
- Refines: [0015](0015-name-hosting-governance.md)

## Decision

### Access

| Who | Org role | Repository access |
|---|---|---|
| The founder | Owner (the only owner for now) | Admin |
| `maintainers` team | Member | Maintain: merge pull requests, manage issues and releases |
| `triagers` team (optional) | Member | Triage: label, assign and close issues and pull requests |
| Everyone else | none | Read (public): fork and open pull requests |

Organisation settings: two-factor authentication required for all members; base permission for members is Read; only owners can create repositories. Org membership is for people who regularly review and merge; outside contributors work from forks and need no access.

### Branches

- **`main`** is the only long-lived branch. It always passes CI, and releases are cut from it.
- Work happens on **short-lived branches** named by type: `feat/…`, `fix/…`, `docs/…`, `adr/NNNN-…`, `chore/…`. They are squash-merged and then deleted.
- There is **no `develop` branch**.
- A **`release/X.Y`** branch is created only when an older release needs a patch while `main` has moved on. It is cut from that release's tag.

### Protection of `main`

A repository ruleset ("Protect main") applies to the default branch:

- changes only through pull requests,
- required checks: the CI job "Lint, types, layers, tests, docs" and the "DCO sign-off" job; the branch must be up to date with `main` before merging,
- review threads must be resolved,
- no force pushes and no deletion,
- **squash merge only**; the squash commit takes the pull request title and keeps the commit messages, so the `Signed-off-by` lines reach `main`,
- merged branches are deleted automatically,
- **no bypass**, including for owners,
- required approvals: **0 while there is a single maintainer**, raised to 1 when a second maintainer joins.

## Consequences

- Nobody, including the owner, can push directly to `main`.
- With a single owner there is no recovery path if that account is lost; adding a second owner is recommended once a trusted maintainer exists.
