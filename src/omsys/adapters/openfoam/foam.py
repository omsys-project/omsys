"""Writing an OpenFOAM case, and reading its fields and residuals back (ADR 0084).

Files are plain text in OpenFOAM's own formats. The mesh is written face by face, so
the order of its cells and boundary faces is known here, and values go in and come out
without a search.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

EMPTY = "planes"
"""The patch of the two sides of the one-cell layer, across which nothing is solved."""


def patch(tag: int) -> str:
    """Return the patch of a boundary: by tag, since region names are the user's own."""
    return f"boundary_{tag}"


@dataclass(frozen=True)
class PlaneMesh:
    """A mesh of triangles in the plane z = 0, with its boundary edges by condition."""

    points: np.ndarray
    """points x 3"""
    triangles: np.ndarray
    """cells x 3, counterclockwise"""
    boundaries: dict[int, np.ndarray]
    """By tag, edges x 2: each with its cell on the left."""
    owners: dict[int, np.ndarray]
    """By tag, the cell of each edge."""
    internal: np.ndarray
    """edges x 4: the two points, with the first cell on the left, and both cells."""


def _vectors(rows: Iterable[Sequence[float]]) -> str:
    return "\n".join("(" + " ".join(f"{v:.17g}" for v in row) + ")" for row in rows)


def _write(path: Path, kind: str, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = f"FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {kind};\n"
    path.write_text(f"{header}    object {path.name};\n}}\n\n{body}\n", encoding="ascii")


def write_mesh(directory: Path, mesh: PlaneMesh) -> None:
    """Write ``constant/polyMesh``: the triangles as a layer of prisms, one cell thick."""
    n = len(mesh.points)
    edges = np.concatenate([mesh.internal[:, :2], *mesh.boundaries.values()])
    lengths = np.linalg.norm(mesh.points[edges[:, 1]] - mesh.points[edges[:, 0]], axis=1)
    above = mesh.points + np.array([0.0, 0.0, float(lengths.mean())])
    order = np.lexsort((mesh.internal[:, 3], mesh.internal[:, 2]))  # OpenFOAM's upper order
    internal = mesh.internal[order]

    def upright(edge: np.ndarray) -> str:  # seen from outside the cell on the left
        a, b = int(edge[0]), int(edge[1])
        return f"4({a} {b} {b + n} {a + n})"

    faces = [upright(e) for e in internal]
    owner = internal[:, 2].tolist()
    patches = []
    for tag, boundary in mesh.boundaries.items():
        patches.append((patch(tag), "patch", len(boundary), len(faces)))
        faces += [upright(e) for e in boundary]
        owner += mesh.owners[tag].tolist()
    patches.append((EMPTY, "empty", 2 * len(mesh.triangles), len(faces)))
    faces += [f"3({a} {c} {b})" for a, b, c in mesh.triangles.tolist()]
    faces += [f"3({a + n} {b + n} {c + n})" for a, b, c in mesh.triangles.tolist()]
    owner += 2 * list(range(len(mesh.triangles)))

    poly = directory / "constant" / "polyMesh"
    points = np.concatenate([mesh.points, above])
    _write(poly / "points", "vectorField", f"{len(points)}\n(\n{_vectors(points)}\n)")
    _write(poly / "faces", "faceList", f"{len(faces)}\n(\n" + "\n".join(faces) + "\n)")
    for name, cells in (("owner", owner), ("neighbour", internal[:, 3].tolist())):
        listed = "\n".join(str(c) for c in cells)
        _write(poly / name, "labelList", f"{len(cells)}\n(\n{listed}\n)")
    body = "".join(
        f"    {name}\n    {{\n        type {kind};\n        nFaces {count};\n"
        f"        startFace {start};\n    }}\n"
        for name, kind, count, start in patches
    )
    _write(poly / "boundary", "polyBoundaryMesh", f"{len(patches)}\n(\n{body})")


def write_case(
    directory: Path,
    velocities: dict[int, np.ndarray],
    kinematic_viscosity: float,
    tolerance: float,
    max_iterations: int,
) -> None:
    """Write everything but the mesh: fields, properties, schemes and solver settings.

    ``velocities`` holds, by tag, the velocity on each boundary face, faces x 3.
    """
    fixed = "".join(
        f"    {patch(tag)}\n    {{\n        type fixedValue;\n"
        f"        value nonuniform List<vector>\n{len(values)}\n(\n{_vectors(values)}\n);\n    }}\n"
        for tag, values in velocities.items()
    )
    free = "".join(
        f"    {patch(tag)}\n    {{\n        type {PRESSURE_CONDITION};\n    }}\n"
        for tag in velocities
    )
    empty = f"    {EMPTY}\n    {{\n        type empty;\n    }}\n"
    _write(
        directory / "0" / "U",
        "volVectorField",
        "dimensions [0 1 -1 0 0 0 0];\ninternalField uniform (0 0 0);\n"
        f"boundaryField\n{{\n{fixed}{empty}}}",
    )
    _write(
        directory / "0" / "p",
        "volScalarField",
        "dimensions [0 2 -2 0 0 0 0];\ninternalField uniform 0;\n"
        f"boundaryField\n{{\n{free}{empty}}}",
    )
    _write(
        directory / "constant" / "transportProperties",
        "dictionary",
        f"transportModel Newtonian;\nnu {kinematic_viscosity:.17g};",
    )
    _write(directory / "constant" / "turbulenceProperties", "dictionary", "simulationType laminar;")
    _write(
        directory / "system" / "controlDict",
        "dictionary",
        "application simpleFoam;\nstartFrom startTime;\nstartTime 0;\nstopAt endTime;\n"
        f"endTime {max_iterations};\ndeltaT 1;\nwriteControl timeStep;\n"
        f"writeInterval {max_iterations};\nwriteFormat ascii;\nwritePrecision 16;\n"
        "timePrecision 12;\nrunTimeModifiable false;",
    )
    _write(directory / "system" / "fvSchemes", "dictionary", _SCHEMES)
    _write(
        directory / "system" / "fvSolution",
        "dictionary",
        _SOLUTION.replace("TOLERANCE", f"{tolerance:.17g}"),
    )


PRESSURE_CONDITION = "zeroGradient"
"""OpenFOAM's condition where the velocity is given. It is exact for the flux through the
face but not for the pressure on it, so the pressure is less accurate along a boundary that
the pressure gradient crosses (ADR 0084)."""

_SCHEMES = """ddtSchemes { default steadyState; }
gradSchemes { default pointCellsLeastSquares; }
divSchemes
{
    default none;
    div(phi,U) Gauss skewCorrected linear;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear corrected; }
interpolationSchemes { default skewCorrected linear; }
snGradSchemes { default corrected; }"""

_SOLUTION = """solvers
{
    p { solver GAMG; smoother GaussSeidel; tolerance 1e-14; relTol 0.01; }
    U { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-14; relTol 0.1; }
}
SIMPLE
{
    consistent yes;
    nNonOrthogonalCorrectors 1;
    pRefCell 0;
    pRefValue 0;
    residualControl { p TOLERANCE; U TOLERANCE; }
}
relaxationFactors { equations { U 0.9; } }"""


# --- reading ---------------------------------------------------------------------------------

_SOLVE = re.compile(r"Solving for (\w+), Initial residual = (\S+), Final residual")


@dataclass(frozen=True)
class Iterations:
    """What ``simpleFoam.log`` says of the last iteration."""

    count: int
    residuals: dict[str, float]
    """The initial residual by equation, ``Ux``, ``Uy`` and ``p``: of the first solve of
    each in the iteration, which is the one OpenFOAM's ``residualControl`` compares."""


def read_iterations(log: str) -> Iterations:
    """Return the number of iterations and the last one's initial residuals."""
    parts = re.split(r"^Time = (\S+)\s*$", log, flags=re.MULTILINE)
    for time, text in zip(parts[-2:0:-2], parts[:0:-2], strict=False):
        found: dict[str, float] = {}
        for name, value in _SOLVE.findall(text):
            found.setdefault(name, float(value))
        if "p" in found:  # the last block is empty when the solver stopped at its start
            return Iterations(int(float(time)), found)
    return Iterations(0, {})


def last_time(directory: Path) -> Path | None:
    """Return the folder of the last fields written, or None when there are none."""
    times = [p for p in directory.iterdir() if p.is_dir() and p.name.isdigit() and p.name != "0"]
    return max(times, key=lambda p: int(p.name), default=None)


def read_internal(path: Path, cells: int, components: int) -> np.ndarray:
    """Return a field's cell values, cells x components, from an ASCII field file."""
    text = path.read_text("ascii")
    given = re.search(r"internalField\s+(uniform|nonuniform)\s+", text)
    if given is None:
        raise ValueError(f"{path} has no internalField")
    if given[1] == "uniform":
        numbers = text[given.end() : text.index(";", given.end())]
        row = [float(v) for v in numbers.replace("(", " ").replace(")", " ").split()]
        return np.tile(np.array(row, dtype=float), (cells, 1))
    start = text.index("(", given.end())
    body = text[start : text.index(";", start)]  # on one line when the list is short
    values = np.array(body.replace("(", " ").replace(")", " ").split(), dtype=float)
    return values.reshape(cells, components)
