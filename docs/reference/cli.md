# Command line

Every command prints text for people. With `--json`, it prints one JSON document following the output schema `omsys-output/v1` instead, which `omsys schema output` returns ([ADR 0060](../adr/0060-cli-commands.md)).

```text
omsys check CASE [--backend NAME] [--strict]   validate a case; with --backend, check it against that backend and the limits
omsys run CASE [--backend NAME] [--output DIR]  run a case into a new run directory
omsys report DIR                               write a run's report again from its run.json
omsys verify BENCHMARK [--backend NAME] [--output DIR]
                                               run a verification benchmark and judge its rules
omsys schema [case|run|output|benchmark]       print a published schema
omsys catalog [NAME]                           list the physics catalog, or show one entry
omsys backends                                 list the installed backends and their capabilities
omsys errors                                   list every error code, with how to fix it
omsys mcp                                      serve these commands as MCP tools over stdio
```

## Examples

```bash
omsys check case.yaml --backend fenicsx
omsys run case.yaml
omsys run case.yaml --json
```

`omsys run` writes into `runs/<case name>-<n>` under the current folder unless `--output` names a new directory. A run never overwrites another. The [run directory](run-record.md) holds `run.json` and the report.

`omsys verify` runs a [verification benchmark](verification.md) once per refinement level, into `runs/<benchmark name>-<n>` unless `--output` names a new directory, and reports each rule as passed or failed.

`check` never meshes or solves. It reads the case's [material files](materials.md) from beside the case file. With `--backend`, it also applies the [limits](configuration.md) and the backend's own checks.

When `--backend` is left out and only one backend is installed, that backend is used. When several are installed, name one.

## JSON output

```json
{
  "output": "omsys-output/v1",
  "omsys": "0.1.0",
  "command": "run",
  "ok": true,
  "result": {
    "status": "succeeded",
    "directory": "/home/me/work/runs/case-1",
    "record": "run.json",
    "report": {"markdown": "report.md", "html": "report.html"}
  },
  "issues": []
}
```

- **`ok`** is false when any issue is an error.
- **`result`** has one form per command, and is null when the command could not produce one, such as for a missing case file.
- **`issues`** each carry a stable [error code](errors.md), a JSON pointer into the case file, and, where possible, the accepted alternatives and a fix.
- **Command-line errors:** a command line that does not parse gives command `omsys` and the code `cli.usage`.
- **Unexpected errors:** an error omsys did not expect gives `cli.unexpected_error`, never a traceback.
- **Paths:** `directory` is absolute, and the files in `result` are relative to it.

Under `--json`, standard output holds only that document.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | No issue is an error |
| 1 | An issue is an error, including a run that did not succeed and a benchmark that failed |
| 2 | The command line is not valid |
| 130 | Interrupted |
