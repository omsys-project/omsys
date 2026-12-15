"""Write the generated reference pages under docs/reference from their sources.

The physics catalog pages come from the schema (ADR 0047), the error-code page from
the error registry (ADR 0050) and the benchmark pages from the benchmark files
(ADR 0071). Run with ``pixi run reference-docs`` after
changing any of them. Tests fail when the committed pages differ from a fresh rendering.
"""

from pathlib import Path

import omsys.cli  # noqa: F401  (registers the error codes of every layer)
from omsys.model.catalog import render_catalog_docs
from omsys.model.errors import render_errors_markdown
from omsys.pipeline.internal.benchmark_pages import render_benchmark_pages

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = ROOT / "docs" / "reference"


def main() -> None:
    """Render every reference page, and remove generated pages whose source is gone."""
    catalog = REFERENCE / "catalog"
    catalog.mkdir(parents=True, exist_ok=True)
    pages = render_catalog_docs()
    for stale in {p.name for p in catalog.glob("*.md")} - pages.keys():
        (catalog / stale).unlink()
    for name, text in pages.items():
        (catalog / name).write_text(text, encoding="utf-8")
        print(f"wrote {catalog / name}")
    benchmarks = REFERENCE / "benchmarks"
    pages = render_benchmark_pages(ROOT / "benchmarks")
    for stale in benchmarks.rglob("*.md"):
        if stale.relative_to(benchmarks).as_posix() not in pages:
            stale.unlink()
    for folder in sorted(benchmarks.rglob("*"), reverse=True):  # deepest first
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    for name, text in pages.items():
        (benchmarks / name).parent.mkdir(parents=True, exist_ok=True)
        (benchmarks / name).write_text(text, encoding="utf-8")
        print(f"wrote {benchmarks / name}")
    errors = REFERENCE / "errors.md"
    errors.write_text(render_errors_markdown(), encoding="utf-8")
    print(f"wrote {errors}")


if __name__ == "__main__":
    main()
