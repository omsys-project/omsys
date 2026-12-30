"""Move one engine to its newest version in this checkout, for the nightly CI (ADR 0086).

    python3 tools/newest_engines.py fenicsx|gmsh|mfem|openfoam

omsys supports one pinned version of each engine (ADR 0029). This changes the pin, in
``pixi.toml`` and ``pixi.lock``, or in the OpenFOAM adapter's container module, so that
the benchmarks run on the newest version and their run records name what really ran. It
edits the checkout: run it in one you can throw away.

It prints both versions. In GitHub Actions it also writes them to the job's summary, and
``newer=true`` or ``newer=false`` to the step's output, so that a job with nothing newer
to test says so instead of passing.
"""

import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = {"fenicsx": "fenics-dolfinx", "gmsh": "python-gmsh", "mfem": "mfem"}
"""The package that is the engine, in the pixi environment of the same name."""
TAGS = "https://hub.docker.com/v2/repositories/opencfd/openfoam-run/tags?page_size=100"


def unpin(manifest: str, package: str) -> str:
    """Return the text of ``pixi.toml`` with ``package`` at any version."""
    pattern = rf'^({re.escape(package)} = )"[^"]*"'
    text, count = re.subn(pattern, r'\1"*"', manifest, flags=re.MULTILINE)
    if count == 0:
        raise ValueError(f"pixi.toml has no version of {package}")
    return text


def newest_release(tags: list[dict[str, str]]) -> tuple[str, str]:
    """Return the newest OpenFOAM release among the image's tags, such as v2512, and its digest.

    A release is tagged with its year and month; other tags, such as ``latest``, are not.
    """
    releases = {
        t["name"]: t["digest"]  # some old tags have none
        for t in tags
        if re.fullmatch(r"\d{4}", t["name"]) and t.get("digest")
    }
    if not releases:
        raise ValueError("the image has no release tag")
    name = max(releases)
    return f"v{name}", releases[name]


def move_image(text: str, version: str, digest: str) -> str:
    """Return ``text`` with the OpenFOAM image's digest and, where it is named, its version."""
    text, count = re.subn(r"openfoam-run@sha256:[0-9a-f]{64}", f"openfoam-run@{digest}", text)
    if count == 0:
        raise ValueError("no OpenFOAM image to move")
    return re.sub(
        r'^OPENFOAM_VERSION = "[^"]*"', f'OPENFOAM_VERSION = "{version}"', text, flags=re.M
    )


def _locked(environment: str, package: str) -> str:
    """Return the version of ``package`` the lockfile gives the environment."""
    command = ["pixi", "list", "-e", environment, "--json", "--no-install"]
    listed = subprocess.run(command, cwd=ROOT, capture_output=True, check=True, text=True).stdout
    return next(str(p["version"]) for p in json.loads(listed) if p["name"] == package)


def _move_package(engine: str) -> tuple[str, str]:
    package = PACKAGES[engine]
    before = _locked(engine, package)
    manifest = ROOT / "pixi.toml"
    manifest.write_text(unpin(manifest.read_text("utf-8"), package), "utf-8")
    # `pixi install` would keep the locked version, which still satisfies the manifest.
    subprocess.run(["pixi", "update", "-e", engine], cwd=ROOT, check=True)
    return before, _locked(engine, package)


def _move_openfoam() -> tuple[str, str]:
    container = ROOT / "src" / "omsys" / "adapters" / "openfoam" / "container.py"
    found = re.search(r'^OPENFOAM_VERSION = "([^"]*)"', container.read_text("utf-8"), re.MULTILINE)
    assert found is not None
    with urllib.request.urlopen(TAGS, timeout=60) as response:
        version, digest = newest_release(json.load(response)["results"])
    for path in (container, ROOT / "pixi.toml"):
        path.write_text(move_image(path.read_text("utf-8"), version, digest), "utf-8")
    return found[1], version


def main(engine: str) -> None:
    """Move ``engine`` and say what moved."""
    pinned, newest = _move_openfoam() if engine == "openfoam" else _move_package(engine)
    newer = newest != pinned
    line = (
        f"{engine}: {newest} is available and the pin is {pinned}; the benchmarks run on {newest}."
        if newer
        else f"{engine}: nothing newer than the pin, {pinned}. Nothing was tested."
    )
    print(line)
    for variable, text in (
        ("GITHUB_STEP_SUMMARY", line),
        ("GITHUB_OUTPUT", f"newer={str(newer).lower()}"),
    ):
        if os.environ.get(variable):
            with open(os.environ[variable], "a", encoding="utf-8") as file:
                file.write(text + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {*PACKAGES, "openfoam"}:
        sys.exit(__doc__)
    main(sys.argv[1])
