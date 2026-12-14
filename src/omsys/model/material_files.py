"""Materials read from files by ``$ref`` (ADR 0023, ADR 0064).

``materials: {steel: {$ref: lib/steel.yaml}}`` reads the material's properties from
``lib/steel.yaml``, relative to the case file. The file holds what an inline material
holds, a map of property names to quantities, and nothing else: no ``$ref`` of its own
and no placeholders. Paths are data: a local file is read, never a URL (ADR 0028).

Files are read once the case passes the schema as written and its placeholders are
replaced; everything after sees the materials inline. An issue about a property read
from a file points at the case's ``$ref`` and names the file and the property.
"""

from __future__ import annotations

import dataclasses
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from omsys.model.case_text import parse_case_text
from omsys.model.errors import Issue

REF = "$ref"


@dataclass(frozen=True)
class MaterialFile:
    """One material file read for a case."""

    name: str
    """The material's name in the case."""
    pointer: str
    """JSON pointer of the ``$ref`` in the case."""
    file: str
    """The path as written in the case."""
    path: Path
    sha256: str
    """Digest of the bytes read."""


@dataclass
class Resolved:
    """The case with its material files read in, and the files read."""

    data: Any
    issues: list[Issue] = field(default_factory=list)
    files: list[MaterialFile] = field(default_factory=list)


def _escape(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


def _placeholders(node: Any, pointer: str = "") -> list[str]:
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in _placeholders(v, f"{pointer}/{_escape(k)}")]
    if isinstance(node, list):
        return [p for i, v in enumerate(node) for p in _placeholders(v, f"{pointer}/{i}")]
    return [pointer] if isinstance(node, str) and "${" in node else []


def read_material_files(case: dict[str, Any], directory: Path | None) -> Resolved:
    """Replace each ``{$ref: path}`` material with the material its file holds."""
    materials = case.get("materials")
    result = Resolved(case)
    if not isinstance(materials, dict) or not any(
        isinstance(m, dict) and REF in m for m in materials.values()
    ):
        return result
    resolved = dict(materials)
    for name, entry in materials.items():
        if not (isinstance(entry, dict) and REF in entry):
            continue
        pointer = f"/materials/{_escape(name)}/{REF}"
        written = str(entry[REF])
        content = _read(name, pointer, written, directory, result)
        if content is not None:
            resolved[name] = content
    result.data = {**case, "materials": resolved}
    return result


def _read(
    name: str, pointer: str, written: str, directory: Path | None, result: Resolved
) -> dict[str, Any] | None:
    def problem(code: str, message: str, fix: str) -> None:
        result.issues.append(Issue(code, pointer, message, found=written, fix=fix))

    if directory is None and not Path(written).is_absolute():
        problem(
            "material.file_not_found",
            f"material {name!r} names the file {written}, but the case was given as text, "
            "with no folder to find it in",
            "check the case file itself, so its material files can be found beside it",
        )
        return None
    path = Path(written) if Path(written).is_absolute() else Path(directory or ".") / written
    try:
        raw = path.read_bytes()
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        problem(
            "material.file_not_found",
            f"the material file {written} of {name!r} does not exist",
            "give the path of a material file, relative to the case file",
        )
        return None
    except OSError as err:
        problem(
            "material.file_not_found",
            f"the material file {written} of {name!r} cannot be read: {err.strerror}",
            "give the path of a readable material file",
        )
        return None
    try:
        data = parse_case_text(raw.decode("utf-8"))
    except UnicodeDecodeError as err:
        problem(
            "material.invalid_file",
            f"the material file {written} is not UTF-8 text: {err}",
            "save the material file as UTF-8",
        )
        return None
    except yaml.YAMLError as err:
        mark = getattr(err, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        problem(
            "material.invalid_file",
            f"the material file {written} is not valid YAML or JSON{where}: "
            f"{getattr(err, 'problem', None) or err}",
            "fix the material file's syntax",
        )
        return None
    if not isinstance(data, dict):
        problem(
            "material.invalid_file",
            f"the material file {written} holds {type(data).__name__}, not a map of properties",
            "write the material's properties as `name: quantity` lines",
        )
        return None
    if isinstance(data, dict) and REF in data:
        problem(
            "material.invalid_file",
            f"the material file {written} refers to another file; a material file holds "
            "properties only",
            "write the properties out in this file, or refer the case to the other file",
        )
        return None
    # The properties themselves are checked with the case, as an inline material is.
    if _placeholders(data):
        problem(
            "material.invalid_file",
            f"the material file {written} holds a placeholder at {_placeholders(data)[0]}; "
            "a material file holds no placeholders",
            "write the value out, or give the material inline in the case to use a parameter",
        )
        return None
    result.files.append(MaterialFile(name, pointer, written, path, hashlib.sha256(raw).hexdigest()))
    return data


def from_file(issue: Issue, files: list[MaterialFile]) -> Issue:
    """Point an issue about a property read from a file at the case's ``$ref``."""
    for file in files:
        prefix = f"/materials/{_escape(file.name)}"
        if issue.pointer == prefix or issue.pointer.startswith(prefix + "/"):
            inner = issue.pointer[len(prefix) :]
            where = f"at {inner} in" if inner else "in"
            return dataclasses.replace(
                issue,
                pointer=file.pointer,
                message=f"{issue.message} ({where} the material file {file.file})",
            )
    return issue
