# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability** ([direct link](https://github.com/omsys-project/omsys/security/advisories/new)). Do not open a public issue.

Reports are acknowledged as soon as possible. omsys is at an early stage and maintained by a small team, so there is no fixed response time yet.

## Scope

omsys runs simulation engines on case files that may come from people or AI agents. Issues of particular interest:

- a case file or `backend_options` value that leads to command execution or file access outside the run directory ([ADR 0028](docs/adr/0028-resource-limits-and-no-command-execution.md));
- a way to bypass the configured resource limits;
- leaks of credentials or tokens through logs, reports or `run.json`.

## Supported versions

Before the first release, only the `main` branch is supported.
