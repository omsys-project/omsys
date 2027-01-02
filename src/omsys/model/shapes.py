"""The dimension and the sides of built-in shapes and templates (ADR 0024, ADR 0117, ADR 0123)."""

from __future__ import annotations

from typing import Any, Literal

OPERATIONS = ("add", "subtract", "intersect")
"""What a part can do to the parts before it."""

SIDES: dict[str, tuple[str, ...]] = {
    "rectangle": ("xmin", "xmax", "ymin", "ymax"),
    "box": ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax"),
    "disk": ("edge",),
    "cylinder": ("side", "start", "end"),
}
"""The boundaries of each shape."""

DIMENSION: dict[str, Literal[2, 3]] = {"rectangle": 2, "disk": 2, "box": 3, "cylinder": 3}


TEMPLATES: dict[str, tuple[str, ...]] = {
    "plate_with_hole": ("hole", "right", "top", "left", "bottom"),
    "l_bracket": (
        "back",
        "base",
        "top",
        "tip",
        "inner_vertical",
        "inner_horizontal",
        "fillet",
    ),
    "pipe_sector": ("inner", "outer", "start", "end"),
}
"""The boundaries of each template; all of them are in 2D (ADR 0123)."""
QUARTER = ("hole", "right", "top", "x_symmetry", "y_symmetry")
"""Those of a quarter of a plate with a hole."""


def parts_of(geometry: Any) -> list[tuple[str, str, dict[str, Any]]]:
    """Return the parts of a combined shape as name, operation and shape; none for others."""
    if not isinstance(geometry, dict):
        return []
    return [
        (part["name"], operation, part[operation])
        for part in geometry.get("parts", [])
        for operation in OPERATIONS
        if operation in part
    ]


def shape_dimension(geometry: Any) -> Literal[2, 3] | None:
    """Return the dimension of the built-in shape or shapes, or None for a file."""
    if not isinstance(geometry, dict):
        return None
    if "template" in geometry:
        return 2
    parts = parts_of(geometry)
    shape = parts[0][2]["shape"] if parts else geometry.get("shape")
    return DIMENSION.get(shape) if isinstance(shape, str) else None


def sides(geometry: Any) -> tuple[str, ...]:
    """Return the names a built-in shape, or several combined, can give its boundaries.

    A side of a part that another covers or cuts away is not in the geometry.
    """
    if not isinstance(geometry, dict):
        return ()
    if "template" in geometry:
        return QUARTER if geometry.get("part") == "quarter" else TEMPLATES[geometry["template"]]
    parts = parts_of(geometry)
    if parts:
        return tuple(f"{name}_{side}" for name, _, one in parts for side in SIDES[one["shape"]])
    return SIDES.get(geometry.get("shape", ""), ())
