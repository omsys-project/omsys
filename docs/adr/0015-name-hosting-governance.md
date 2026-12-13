# 0015. Name, hosting and governance

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0041](0041-access-branches-and-protection.md)

## Decision

- **Name:** `omsys`. It is used for the Python package, the CLI command and the schema identifier (`omsys/v0.1`). As of 2026-12-13 the name was free on PyPI; a GitHub account named `omsys` already exists, so `github.com/omsys` is not available.
- **Hosting:** the GitHub organisation **`omsys-project`**, with the main repository at `github.com/omsys-project/omsys`. Adapter packages, the docs site and benchmark data live under the same organisation. The founder owns the organisation. (`github.com/omsys` belongs to an inactive organisation created in 2019; if it ever becomes available, the organisation can be renamed and GitHub redirects the old URLs.)
- **Governance:** the founder is the final decision-maker (benevolent dictator) until there are other regular maintainers.
- **Design proposals:** changes to the schema, the physics catalog or the backend contract go through a lightweight written proposal before implementation, and result in a new ADR and, where needed, a schema version bump.

## Consequences

- Trademark and conda-forge name availability should be checked before the first public release.
- A first-pass name search on 2026-12-13 (not legal clearance; the USPTO, EUIPO and WIPO registers themselves could not be queried) found no exact OMSYS trademark. The closest registered mark is OM SYSTEM (OM Digital Solutions, cameras, class 9). The main confusion risk is OpenModelica's "OM*" tool family, especially OMSysIdent. omsys.com is for sale; .org, .net, .io and .dev are registered by others. The PyPI and npm names were free. The name was confirmed after this search. To limit confusion with OM SYSTEM and OpenModelica, it is always written `omsys` (lowercase), never "OM-SYS" or "OMSys".
- Outside adapter authors get a stable, documented contract to build against.
