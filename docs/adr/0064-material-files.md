# 0064. Material files by `$ref`

- Status: Accepted
- Date: 2026-12-14
- Refines: [0023](0023-materials.md), [0046](0046-schema-v0-1-part-1.md), [0063](0063-parameters-and-placeholders.md)
- Refined by: [0065](0065-trusted-input-files-and-whole-run-limits.md)

## Context

[0023](0023-materials.md) lets a case reuse a material from a separate file with `$ref`, as in `materials: {steel: {$ref: lib/steel.yaml}}`. [0046](0046-schema-v0-1-part-1.md) left `$ref` for the loader that resolves it (issue #62). [0063](0063-parameters-and-placeholders.md) left open whether a material file can use the case's parameters.

Four constraints shape the loader:

- **Paths are data.** Case files may come from untrusted sources and never run commands ([0028](0028-resource-limits-and-no-command-execution.md)). A reference reads a local file and nothing else.
- **Validation has no folder of its own.** `validate_case_text` takes text. A relative path needs the case file's folder, given by the caller.
- **One schema, two readers.** Editors and agents validate the file as written, with `$ref`. Backends receive the case with the material in place ([0048](0048-generated-python-classes.md)).
- **The run record names every input.** [0058](0058-run-directory-and-record.md) records each file the case refers to with its digest.

## Decision

### The reference

- **Form:** a material is either a map of properties, as before, or exactly `{$ref: path}`. Nothing else may stand beside `$ref`. `{$ref: steel.yaml, density: 7800 kg/m^3}` is refused with `schema.unknown_key`; properties are not merged.
- **Path:** a local path ending in `.yaml`, `.yml` or `.json`. It is relative to the case file, as `geometry.file` and `mesh.file` are, and may be absolute or go up with `..`. A URL scheme (`https:`, `file:`) or a `#` fragment fails the schema pattern, with `schema.invalid_format`.
- **No placeholder:** `$ref` is not a quantity, so `${name}` cannot stand there ([0063](0063-parameters-and-placeholders.md)); it gives `parameter.misplaced`.

### The file

A material file holds what an inline material holds, a map from property names to quantities, and nothing else:

```yaml
# lib/steel.yaml
conductivity: 45 W/(m*K)
density: 7850 kg/m^3
```

- **No `$ref` of its own.** A file that refers on, to another file or to itself, is refused with `material.invalid_file`. This rules out chains and cycles without tracking them.
- **No placeholders.** The case's parameters do not reach material files. This settles [0063](0063-parameters-and-placeholders.md)'s open scope bullet. A material file is a reusable record of one material, and the same file must mean the same material in every case. A material that varies with the case is written inline, where placeholders work. A placeholder in a material file gives `material.invalid_file`.
- **Extra properties are allowed**, as in an inline material: a file can hold `density` for a steady case that does not use it, so one file serves many cases.
- **Syntax:** YAML or JSON, read as case files are. Invalid syntax or a value that is not a map gives `material.invalid_file`.

### Reading

The loader runs inside validation, between substitution and the second schema pass of [0063](0063-parameters-and-placeholders.md):

1. The file as written is checked against the schema, `$ref` included.
2. Placeholders are replaced.
3. **Each material file is read** from the case file's folder and replaces its `{$ref: path}`.
4. The resolved case is checked against the schema again, then cross-field rules, units, expressions and time.

`validate_case_text` and `validate_case` take a `directory`, the case file's folder:

- `omsys check` passes the case file's folder.
- A run passes its source folder, the case file's folder by default. The verification harness passes the benchmark case's folder ([0062](0062-verification-harness.md)).
- Without a folder, a relative reference gives `material.file_not_found`. It is never skipped.

### Issues

| Code | When |
|---|---|
| `material.file_not_found` | The file does not exist, is a folder, cannot be read, or the case was given as text with no folder |
| `material.invalid_file` | The file is not valid YAML or JSON, is not a map, or holds a `$ref` or a placeholder |

- **Pointers:** an issue about a property read from a file points at the case's `/materials/<name>/$ref`, which exists in the file as written. Its message names the property and the file: `'kg' is not a unit of thermal conductivity (at /conductivity in the material file lib/steel.yaml)`.
- **Codes:** the properties are checked as an inline material's are, with the same codes: a wrong unit is still `units.wrong_dimension`, and an empty file is still `schema.out_of_range`.

### After validation

Everything after validation sees the material in place, as for parameters:

- the SI case, the backends and the case hash: a case with a material file hashes like its inline twin;
- the values in `check` and `run.json`, whose pointers are into the resolved case (`/materials/steel/conductivity`), and whose `as_written` is the value in the material file.

`ValidationResult.material_files` lists each file read: the material, the pointer of its `$ref`, the path as written, and the SHA-256 of the bytes read. The run record adds each one to `case.inputs` beside the geometry and mesh files, with that digest. The case is reproducible from the run directory together with these inputs.

## Consequences

- The generated `Materials` type becomes `Material | MaterialFile`. A backend that reads a material narrows it to `Material`. A `MaterialFile` never reaches a backend, since validation reads every file first.
- Material libraries can be shared between cases and kept under version control. The run record says which version of each file a run read.
- Tables and expressions as material properties ([0023](0023-materials.md)) stay deferred.
- **Reading is not executing:** a case can point `$ref` at any local `.yaml`, `.yml` or `.json` file the process can read. Values from that file can then be quoted back in issue messages and their `found` field, which `check` returns, including over MCP. Nothing in the file is run, so [0028](0028-resource-limits-and-no-command-execution.md) holds. A server that checks case files from untrusted sources limits which files the process can read.
- Issues raised after validation, by a mesher or a backend, about a property read from a file are pointed at its `$ref` in the run record in the same way.

## Alternatives rejected

- **Full JSON Schema `$ref` resolution** (fragments, URLs, nested references): fetching URLs breaks [0028](0028-resource-limits-and-no-command-execution.md), and nested references need cycle tracking with no current use.
- **Parameters inside material files:** the same file would mean different materials in different cases, and its digest would no longer identify the material.
- **Merging properties beside `$ref`:** a local override hides which value is used, and a file plus an override reads as two sources for one material.
- **Resolving at load time, before validation:** the schema could then never see the file as written, and editors would disagree with omsys about the same file.
