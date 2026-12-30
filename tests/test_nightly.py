"""The nightly CI tier (ADR 0086): how it moves an engine's pin, and what it leaves out."""

import importlib.util
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = (ROOT / "pixi.toml").read_text("utf-8")
CONTAINER = (ROOT / "src/omsys/adapters/openfoam/container.py").read_text("utf-8")
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/nightly.yml").read_text("utf-8"))


def _tool() -> Any:
    spec = importlib.util.spec_from_file_location(
        "newest_engines", ROOT / "tools/newest_engines.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TOOL = _tool()


def test_an_engine_is_unpinned_and_nothing_else() -> None:
    before = tomllib.loads(MANIFEST)
    after = tomllib.loads(TOOL.unpin(MANIFEST, "fenics-dolfinx"))
    assert before["feature"]["fenicsx"]["dependencies"].pop("fenics-dolfinx") != "*"
    assert after["feature"]["fenicsx"]["dependencies"].pop("fenics-dolfinx") == "*"
    assert after == before
    mfem = tomllib.loads(TOOL.unpin(MANIFEST, "mfem"))
    assert mfem["feature"]["mfem"]["pypi-dependencies"] == {"mfem": "*"}
    assert mfem["environments"] == before["environments"]
    with pytest.raises(ValueError, match="no version of nothing"):
        TOOL.unpin(MANIFEST, "nothing")


def test_the_newest_openfoam_release_is_found_by_its_tag() -> None:
    names = ("latest", "2512", "2606", "2106", "2606-rc1")
    tags = [{"name": name, "digest": f"sha256:{name}"} for name in names]
    tags.append({"name": "1906"})  # Docker Hub gives no digest for some old tags
    assert TOOL.newest_release(tags) == ("v2606", "sha256:2606")
    with pytest.raises(ValueError, match="no release tag"):
        TOOL.newest_release([{"name": "latest", "digest": "sha256:0"}])


def test_the_openfoam_image_moves_in_both_places() -> None:
    digest = "sha256:" + "0" * 64
    scope: dict[str, Any] = {"__name__": "container"}
    exec(TOOL.move_image(CONTAINER, "v2606", digest), scope)
    assert (scope["OPENFOAM_VERSION"], scope["IMAGE"]) == (
        "v2606",
        f"opencfd/openfoam-run@{digest}",
    )
    assert "/openfoam2606/" in scope["_SCRIPT"]
    assert scope["IMAGE"] in TOOL.move_image(MANIFEST, "v2606", digest)


def test_every_engine_has_a_job_on_its_newest_version() -> None:
    engines = {row["engine"] for row in WORKFLOW["jobs"]["newest"]["strategy"]["matrix"]["include"]}
    assert engines == {*TOOL.PACKAGES, "openfoam"}


def test_only_new_versions_may_fail_without_failing_the_night() -> None:
    allowed = {name for name, job in WORKFLOW["jobs"].items() if job.get("continue-on-error")}
    assert allowed == {"newest"}
