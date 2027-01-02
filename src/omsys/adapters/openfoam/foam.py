"""Writing an OpenFOAM case, and reading its fields and residuals back (ADR 0084, ADR 0093).

Files are plain text in OpenFOAM's own formats. The mesh is written face by face, so
the order of its cells and boundary faces is known here, and values go in and come out
without a search.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

EMPTY = "planes"
"""The patch of the two sides of the one-cell layer, across which nothing is solved."""


_ABSCISSAE, _WEIGHTS = np.polynomial.legendre.leggauss(8)
"""The rule a boundary value is averaged with over a face, exact to degree 15."""


def patch(tag: int) -> str:
    """Return the patch of a boundary: by tag, since region names are the user's own."""
    return f"boundary_{tag}"


@dataclass(frozen=True)
class PlaneMesh:
    """A mesh in the plane z = 0, and the cells OpenFOAM solves on (ADR 0096)."""

    points: np.ndarray
    """The mesh nodes, points x 3."""
    triangles: np.ndarray
    """triangles x 3, counterclockwise: what the cells are built from. A quadrilateral is two of
    them (ADR 0115)."""
    edges: dict[int, np.ndarray]
    """By tag of a boundary, its mesh edges, edges x 2."""
    corners: np.ndarray
    """The corners of the cells, points x 3."""
    cells: list[list[int]]
    """The corners of each cell, counterclockwise."""
    nodes: np.ndarray
    """The mesh node in each cell."""
    areas: np.ndarray
    """The area of each cell."""
    centres: np.ndarray
    """The centroid of each cell, cells x 3."""
    boundaries: dict[int, np.ndarray]
    """By tag, the faces, faces x 2: two corners, with the cell on the left."""
    owners: dict[int, np.ndarray]
    """By tag, the cell of each face."""
    internal: np.ndarray
    """faces x 4: the two corners, with the first cell on the left, and both cells."""

    @property
    def count(self) -> int:
        """Return the number of cells."""
        return len(self.cells)

    def pairs(self) -> np.ndarray:
        """Return the two cells of each inner face."""
        return self.internal[:, 2:]

    def sizes(self) -> np.ndarray:
        """Return the length of each inner face."""
        a, b = self.internal[:, 0], self.internal[:, 1]
        return np.asarray(np.linalg.norm(self.corners[b] - self.corners[a], axis=1))

    def rule(self, tag: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Return points on a boundary to integrate with, and the area vectors of its faces.

        The points are rows, with the face each is on and its share of that face. The area is
        a length here.
        """
        edges = self.boundaries[tag]
        a, b = self.corners[edges[:, 0]], self.corners[edges[:, 1]]
        along = b - a
        places = [a + (s + 1) / 2 * along for s in _ABSCISSAE]
        shares = np.repeat(_WEIGHTS / 2, len(edges))
        across = np.stack([along[:, 1], -along[:, 0], np.zeros(len(edges))], axis=1)
        return (
            np.concatenate(places),
            np.tile(np.arange(len(edges)), len(places)),
            shares,
            across,
        )

    def write(self, directory: Path, thickness: float | None = None) -> None:
        """Write ``constant/polyMesh``: the cells as a layer of prisms, one cell thick.

        ``thickness`` is that of the layer, by default the mean length of a face.
        """
        n = len(self.corners)
        edges = np.concatenate([self.internal[:, :2], *self.boundaries.values()])
        lengths = np.linalg.norm(self.corners[edges[:, 1]] - self.corners[edges[:, 0]], axis=1)
        above = self.corners + np.array([0.0, 0.0, thickness or float(lengths.mean())])
        # OpenFOAM's upper order
        internal = self.internal[np.lexsort((self.internal[:, 3], self.internal[:, 2]))]

        def upright(edge: np.ndarray) -> str:  # seen from outside the cell on the left
            a, b = int(edge[0]), int(edge[1])
            return f"4({a} {b} {b + n} {a + n})"

        faces = [upright(e) for e in internal]
        owner = internal[:, 2].tolist()
        patches = []
        for tag, boundary in self.boundaries.items():
            patches.append((patch(tag), "patch", len(boundary), len(faces)))
            faces += [upright(e) for e in boundary]
            owner += self.owners[tag].tolist()
        patches.append((EMPTY, "empty", 2 * len(self.cells), len(faces)))
        faces += [f"{len(c)}({' '.join(str(i) for i in reversed(c))})" for c in self.cells]
        faces += [f"{len(c)}({' '.join(str(i + n) for i in c)})" for c in self.cells]
        owner += 2 * list(range(len(self.cells)))
        points = np.concatenate([self.corners, above])
        write_faces(directory, points, faces, owner, internal[:, 3].tolist(), patches)


def vectors(rows: Iterable[Sequence[float]]) -> str:
    """Return rows of three numbers as OpenFOAM writes vectors."""
    return "\n".join("(" + " ".join(f"{v:.17g}" for v in row) + ")" for row in rows)


def write(path: Path, kind: str, body: str) -> None:
    """Write an OpenFOAM file: the header every one has, then ``body``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    header = f"FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {kind};\n"
    path.write_text(f"{header}    object {path.name};\n}}\n\n{body}\n", encoding="ascii")


def listed_scalars(values: np.ndarray) -> str:
    """Return one number for each face or cell, as the value of a field."""
    rows = "\n".join(f"{v:.17g}" for v in values.ravel())
    return f"nonuniform List<scalar>\n{values.size}\n(\n{rows}\n)"


def listed_vectors(values: np.ndarray) -> str:
    """Return one vector for each face or cell, as the value of a field."""
    return f"nonuniform List<vector>\n{len(values)}\n(\n{vectors(values)}\n)"


def empty_planes(flat: bool) -> str:
    """Return the condition on the two sides of the layer a flow in a plane is solved in."""
    return f"    {EMPTY}\n    {{\n        type empty;\n    }}\n" if flat else ""


def write_faces(
    directory: Path,
    points: np.ndarray,
    faces: list[str],
    owner: list[int],
    neighbour: list[int],
    patches: list[tuple[str, str, int, int]],
) -> None:
    """Write ``constant/polyMesh``; a patch is its name, its type, its faces and the first."""
    poly = directory / "constant" / "polyMesh"
    write(poly / "points", "vectorField", f"{len(points)}\n(\n{vectors(points)}\n)")
    write(poly / "faces", "faceList", f"{len(faces)}\n(\n" + "\n".join(faces) + "\n)")
    for name, cells in (("owner", owner), ("neighbour", neighbour)):
        listed = "\n".join(str(c) for c in cells)
        write(poly / name, "labelList", f"{len(cells)}\n(\n{listed}\n)")
    body = "".join(
        f"    {name}\n    {{\n        type {kind};\n        nFaces {count};\n"
        f"        startFace {start};\n    }}\n"
        for name, kind, count, start in patches
    )
    write(poly / "boundary", "polyBoundaryMesh", f"{len(patches)}\n(\n{body})")


def write_case(
    directory: Path,
    velocity: str,
    pressure: str,
    kinematic_viscosity: float,
    tolerance: float,
    max_iterations: int,
    flat: bool,
) -> None:
    """Write everything but the mesh: fields, properties, schemes and solver settings.

    ``velocity`` and ``pressure`` hold the conditions on every patch of a boundary. ``flat``
    says that the flow is in a plane.
    """
    empty = empty_planes(flat)
    write(
        directory / "0" / "U",
        "volVectorField",
        "dimensions [0 1 -1 0 0 0 0];\ninternalField uniform (0 0 0);\n"
        f"boundaryField\n{{\n{velocity}{empty}}}",
    )
    write(
        directory / "0" / "p",
        "volScalarField",
        "dimensions [0 2 -2 0 0 0 0];\ninternalField uniform 0;\n"
        f"boundaryField\n{{\n{pressure}{empty}}}",
    )
    write(
        directory / "constant" / "transportProperties",
        "dictionary",
        f"transportModel Newtonian;\nnu {kinematic_viscosity:.17g};",
    )
    write(directory / "constant" / "turbulenceProperties", "dictionary", "simulationType laminar;")
    write(
        directory / "system" / "controlDict",
        "dictionary",
        "application simpleFoam;\nstartFrom startTime;\nstartTime 0;\nstopAt endTime;\n"
        f"endTime {max_iterations};\ndeltaT 1;\nwriteControl timeStep;\n"
        f"writeInterval {max_iterations};\nwriteFormat ascii;\nwritePrecision 16;\n"
        "timePrecision 12;\nrunTimeModifiable false;",
    )
    write(directory / "system" / "fvSchemes", "dictionary", _SCHEMES)
    write(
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


@dataclass(frozen=True)
class TimeStep:
    """What the log of a transient solver says of one time step."""

    time: float
    residuals: list[dict[str, float]]
    """The initial residual by equation, in each outer iteration."""


def read_steps(log: str) -> list[TimeStep]:
    """Return the time steps of a PIMPLE solver's log, in order.

    A step solved again, as in a coupled run, counts as it was solved last.
    """
    found: dict[str, TimeStep] = {}
    parts = re.split(r"^Time = (\S+)\s*$", log, flags=re.MULTILINE)
    for time, text in zip(parts[1::2], parts[2::2], strict=True):
        iterations = re.split(r"^PIMPLE: iteration \d+\s*$", text, flags=re.MULTILINE)[1:]
        residuals: list[dict[str, float]] = []
        for iteration in iterations:
            residuals.append({})
            for name, value in _SOLVE.findall(iteration):
                residuals[-1].setdefault(name, float(value))
        found[time] = TimeStep(float(time), residuals)
    return list(found.values())


def judged(step: TimeStep) -> tuple[int, dict[str, float]]:
    """Return the iteration a time step is judged by, counted from 1, and its residuals.

    OpenFOAM makes one more iteration after the one that met the tolerance. Near a steady
    state the residuals of that one are round-off and can be above the tolerance again, so
    the better of the last two counts. Without an iteration it is 0 with no residuals.
    """
    count = len(step.residuals)
    if count == 0:
        return 0, {}
    last = range(max(count - 1, 1), count + 1)
    best = min(last, key=lambda n: largest(step.residuals[n - 1]))
    return best, step.residuals[best - 1]


def largest(residuals: dict[str, float]) -> float:
    """Return the largest residual: 0 without any, infinite when one is not a number."""
    values = residuals.values()
    return max(values, default=0.0) if all(map(math.isfinite, values)) else math.inf


def times_written(directory: Path) -> list[Path]:
    """Return the folders of the fields written after the start, in order of time."""
    found = []
    for path in directory.iterdir():
        try:
            time = float(path.name)
        except ValueError:
            continue
        if path.is_dir() and time > 0:
            found.append((time, path))
    return [path for _, path in sorted(found)]


def last_time(directory: Path) -> Path | None:
    """Return the folder of the last fields written, or None when there are none."""
    times = [p for p in directory.iterdir() if p.is_dir() and p.name.isdigit() and p.name != "0"]
    return max(times, key=lambda p: int(p.name), default=None)


def read_points(path: Path, count: int) -> np.ndarray:
    """Return the first ``count`` points of an ASCII ``points`` file, points x 3."""
    text = path.read_text("ascii")
    body = text[text.index("(", text.index("}")) + 1 : text.rindex(")")]
    numbers = np.array(body.replace("(", " ").replace(")", " ").split(), dtype=float)
    return numbers.reshape(-1, 3)[:count]


def read_patch(path: Path, name: str, faces: int) -> np.ndarray:
    """Return a vector field's values on a patch, faces x 3, from an ASCII field file."""
    text = path.read_text("ascii")
    start = re.compile(rf"^\s*{re.escape(name)}\s*\{{", re.MULTILINE).search(
        text, text.index("boundaryField")
    )
    if start is None:
        raise ValueError(f"{path} has no patch {name}")
    given = re.compile(r"\bvalue\s+(uniform|nonuniform)\b").search(text, start.end())
    if given is None:
        raise ValueError(f"{path} has no value on {name}")
    body = text[text.index("(", given.end()) : text.index(";", given.end())]
    values = np.array(body.replace("(", " ").replace(")", " ").split(), dtype=float).reshape(-1, 3)
    return np.tile(values, (faces, 1)) if given[1] == "uniform" else values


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
