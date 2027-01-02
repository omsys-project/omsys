"""Where a physics block is solved, and of what each part is made (ADR 0111)."""

from typing import Any

from .pointers import escape


def domains_of(block: dict[str, Any]) -> dict[str, str]:
    """Return the material of each domain region of a schema-valid physics block.

    A weak form has none, and its domain the empty name (ADR 0129).
    """
    several = block.get("materials")
    if several is not None:
        return {str(region): str(material) for region, material in several.items()}
    return {str(block["region"]): str(block.get("material", ""))}


def domain_pointers(base: str, block: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Return the JSON pointers to each domain's name and to its material, by domain."""
    if block.get("materials") is not None:
        pointers = {r: f"{base}/materials/{escape(r)}" for r in domains_of(block)}
        return {region: (pointer, pointer) for region, pointer in pointers.items()}
    return {region: (f"{base}/region", f"{base}/material") for region in domains_of(block)}
