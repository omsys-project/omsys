"""Write the physics catalog pages under docs/reference/catalog from the schema.

Run with ``pixi run catalog-docs`` after changing a catalog entry. A test fails
when the committed pages differ from a fresh rendering (ADR 0047).
"""

from pathlib import Path

from omsys.model.catalog import render_catalog_docs

OUT = Path(__file__).resolve().parent.parent / "docs" / "reference" / "catalog"


def main() -> None:
    """Render every catalog page and remove pages of entries that no longer exist."""
    OUT.mkdir(parents=True, exist_ok=True)
    pages = render_catalog_docs()
    for stale in set(p.name for p in OUT.glob("*.md")) - pages.keys():
        (OUT / stale).unlink()
    for name, text in pages.items():
        (OUT / name).write_text(text, encoding="utf-8")
        print(f"wrote {OUT / name}")


if __name__ == "__main__":
    main()
