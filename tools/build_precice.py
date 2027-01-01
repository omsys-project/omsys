"""Build preCICE and its Python bindings into the `fenicsx` environment (ADR 0090).

conda-forge has no preCICE for macOS or for Linux on Arm, so omsys builds the pinned
release from source: `pixi run precice`. What is built is kept in ``.cache/precice``,
named by what it was built from, so a recreated environment gets it back in seconds.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

VERSION = "3.5.0"
SOURCES = {
    "precice": ("https://github.com/precice/precice", "e72f2ffe90094fa3516aee4f5115fb38a65543e9"),
    "python-bindings": (
        "https://github.com/precice/python-bindings",
        "24b701646d98de72e0b2fc7c35a3ff93e031654c",
    ),
}
"""Each repository, and the commit its v`VERSION` tag names."""
OPTIONS = {
    "CMAKE_BUILD_TYPE": "Release",
    "BUILD_SHARED_LIBS": "ON",
    "BUILD_TESTING": "OFF",
    "PRECICE_FEATURE_MPI_COMMUNICATION": "OFF",  # solvers are started apart, and use sockets
    "PRECICE_FEATURE_PETSC_MAPPING": "OFF",
    "PRECICE_FEATURE_PYTHON_ACTIONS": "OFF",
}
BUILT_WITH = ("cxx-compiler", "eigen", "libboost", "libxml2", "mpich", "numpy", "python")
"""The packages whose version the built files depend on."""
CACHE = Path(__file__).resolve().parent.parent / ".cache" / "precice"


def environment_key(prefix: Path) -> str:
    """Name what a build depends on: this script, the platform and the packages it uses."""
    records = (prefix / "conda-meta").glob("*.json")
    found = sorted(r.stem for r in records if r.stem.rsplit("-", 2)[0] in BUILT_WITH)
    text = Path(__file__).read_text("utf-8") + sys.platform + "\n".join(found)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def run(*command: str | Path, cwd: Path | None = None, **variables: str) -> None:
    """Run a command, with more environment variables, and stop if it fails."""
    subprocess.run([str(c) for c in command], cwd=cwd, check=True, env={**os.environ, **variables})


def fetch(name: str, directory: Path) -> Path:
    """Check out the pinned commit, which git verifies by its hash."""
    url, commit = SOURCES[name]
    source = directory / name
    run("git", "init", "--quiet", source)
    run("git", "fetch", "--quiet", "--depth=1", url, commit, cwd=source)
    run("git", "checkout", "--quiet", "FETCH_HEAD", cwd=source)
    return source


def build(prefix: Path, archive: Path) -> None:
    """Build both, install them into ``prefix`` and keep the installed files in ``archive``."""
    with tempfile.TemporaryDirectory(prefix="omsys-precice-") as scratch:
        directory = Path(scratch)
        source, work = fetch("precice", directory), directory / "build"
        options = [f"-D{name}={value}" for name, value in OPTIONS.items()]
        run("cmake", "-GNinja", "-S", source, "-B", work, f"-DCMAKE_INSTALL_PREFIX={prefix}",
            f"-DCMAKE_PREFIX_PATH={prefix}", *options)  # fmt: skip
        run("cmake", "--build", work)
        run("cmake", "--install", work)
        installed = (work / "install_manifest.txt").read_text("utf-8").split("\n")
        bindings = fetch("python-bindings", directory)
        wheels = directory / "wheels"
        run(sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
            "--wheel-dir", wheels, bindings,
            PKG_CONFIG_PATH=str(prefix / "lib" / "pkgconfig"),
            SETUPTOOLS_SCM_PRETEND_VERSION=VERSION)  # fmt: skip
        (wheel,) = wheels.glob("*.whl")
        archive.parent.mkdir(parents=True, exist_ok=True)
        partial = archive.with_suffix(".partial")
        with tarfile.open(partial, "w:gz") as tar:
            for name in filter(None, installed):
                tar.add(name, arcname=Path(name).relative_to(prefix))
            tar.add(wheel, arcname=wheel.name)
        partial.replace(archive)


def install(prefix: Path, archive: Path) -> None:
    """Put the files of ``archive`` into ``prefix``."""
    with tarfile.open(archive) as tar, tempfile.TemporaryDirectory() as scratch:
        for member in tar.getmembers():
            wheel = member.name.endswith(".whl")
            tar.extract(member, scratch if wheel else prefix, filter="tar")
        (built,) = Path(scratch).glob("*.whl")
        run(sys.executable, "-m", "pip", "install", "--quiet", "--no-deps", "--no-index",
            "--force-reinstall", built)  # fmt: skip


def main() -> None:
    """Build preCICE unless it is cached, install it and check that Python loads it."""
    prefix = Path(os.environ["CONDA_PREFIX"])
    archive = CACHE / f"precice-{VERSION}-{environment_key(prefix)}.tar.gz"
    if not archive.exists():
        build(prefix, archive)
    install(prefix, archive)
    check = "import precice; print('preCICE', precice.get_version_information())"
    # It starts MPI, whose first choice, UCX, fails to on some Linux machines (ADR 0057).
    run(sys.executable, "-c", check, MPIR_CVAR_CH4_NETMOD="ofi")


if __name__ == "__main__":
    main()
