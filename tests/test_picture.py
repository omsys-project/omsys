"""Pictures of result fields (ADR 0127), of hand-made fields that no solver computed."""

import base64
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import anyio
import numpy as np
import pytest
from jsonschema import Draft202012Validator
from mcp import Client
from mcp.types import ImageContent

from omsys.cli import components, main
from omsys.cli.mcp import build_server
from omsys.pipeline.internal.elements import KINDS, Kind
from omsys.pipeline.internal.pictures import BAR, INSIDE, MARGIN, _picture, _surface, _triangles
from omsys.pipeline.internal.query import Cells, FieldOf, Read
from omsys.pipeline.internal.run import Component
from test_cli import FAKES, codes, output_schema
from test_sweep import CASE

DARK, LIGHT = (68, 1, 84), (253, 231, 37)
SOLID = [kind for kind in KINDS if kind.dimension == 3]


def pixels(png: bytes) -> np.ndarray:
    """Read a PNG of 8-bit red, green and blue whose rows are not filtered."""
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    at, data, size = 8, b"", (0, 0)
    while at < len(png):
        length = struct.unpack(">I", png[at : at + 4])[0]
        kind, body = png[at + 4 : at + 8], png[at + 8 : at + 8 + length]
        assert struct.unpack(">I", png[at + 8 + length : at + 12 + length])[0] == zlib.crc32(
            kind + body
        )
        if kind == b"IHDR":
            size = struct.unpack(">II", body[:8])
            assert body[8:] == bytes((8, 2, 0, 0, 0))
        if kind == b"IDAT":
            data += body
        at += 12 + length
    width, height = size
    rows = np.frombuffer(zlib.decompress(data), np.uint8).reshape(height, 1 + 3 * width)
    assert not rows[:, 0].any()
    return rows[:, 1:].reshape(height, width, 3)


def is_near(colour: np.ndarray, wanted: tuple[int, int, int]) -> bool:
    return bool(np.abs(colour.astype(int) - wanted).max() <= 6)


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A run whose temperature is 1 + x + h² on the unit square, at the corners."""
    installed = {"only": Component("fake_backend:SizedBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SizedMesher", FAKES))
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.chdir(tmp_path)
    Path("case.yaml").write_text(CASE, "utf-8")
    assert main(["run", "case.yaml", "-o", "out"]) == 0
    return tmp_path / "out"


def picture(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    capsys.readouterr()
    main(["picture", *argv, "--json"])
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    Draft202012Validator(output_schema()).validate(document)
    return document


def test_a_run_draws_its_fields_and_its_report_shows_them(ran: Path) -> None:
    record = json.loads((ran / "run.json").read_text("utf-8"))
    assert record["pictures"]["left_out"] == []
    (shown,) = record["pictures"]["drawn"]
    assert (shown["file"], shown["view"]) == ("pictures/temperature.png", "plane")
    data = (ran / shown["file"]).read_bytes()
    image = pixels(data)
    assert image.shape[:2] == (shown["height"], shown["width"])
    middle, right = image.shape[0] // 2, image.shape[1] - 2 * MARGIN - BAR
    assert is_near(image[middle, MARGIN + 2], DARK)  # low at x = 0
    assert is_near(image[middle, right - 3], LIGHT)  # high at x = 1
    assert is_near(image[MARGIN + 1, -MARGIN - 2], LIGHT)  # the strip: high at the top
    assert is_near(image[-MARGIN - 2, -MARGIN - 2], DARK)
    assert "![temperature](pictures/temperature.png)" in (ran / "report.md").read_text("utf-8")
    page = (ran / "report.html").read_text("utf-8")
    assert base64.b64encode(data).decode("ascii") in page  # one page, no outside files
    assert "http" not in page.split("Pictures")[1].split("</figure>")[0]


def test_a_report_without_its_picture_file_keeps_the_caption(ran: Path) -> None:
    (ran / "pictures/temperature.png").unlink()
    assert main(["report", str(ran)]) == 0
    page = (ran / "report.html").read_text("utf-8")
    assert "<img" not in page
    assert "<figcaption>temperature" in page


def test_a_field_is_drawn_on_request(ran: Path, capsys: pytest.CaptureFixture[str]) -> None:
    first = (ran / "pictures/temperature.png").read_bytes()
    document = picture(capsys, str(ran), "temperature")
    assert document["ok"], document["issues"]
    shown = document["result"]["picture"]
    assert shown["file"] == "pictures/temperature.png"
    assert (ran / shown["file"]).read_bytes() == first  # the same picture, the same bytes
    document = picture(capsys, str(ran), "temperature", "--time", "0")
    assert document["result"]["picture"]["file"] == "pictures/temperature-at-0.0s.png"
    assert main(["picture", str(ran), "temperature"]) == 0
    assert "(dark) to" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (["pressure"], "query.unknown_field"),
        (["temperature", "--component", "x"], "query.unknown_component"),
        (["temperature", "--view", "inside"], "query.unknown_view"),
        (["temperature", "--time", "3"], "query.no_step_at_time"),
        (["temperature", "--block", "heat"], "query.unknown_block"),
    ],
)
def test_what_cannot_be_drawn_is_refused(
    ran: Path, capsys: pytest.CaptureFixture[str], argv: list[str], code: str
) -> None:
    document = picture(capsys, str(ran), *argv)
    assert codes(document) == [code]
    assert document["result"] is None


def test_an_agent_gets_the_image_over_mcp(ran: Path) -> None:
    async def ask() -> list[Any]:
        async with Client(build_server()) as client:
            return [
                await client.call_tool("picture", {"run": str(ran), "field": name})
                for name in ("temperature", "pressure")
            ]

    drawn, refused = anyio.run(ask)
    for answer in (drawn, refused):
        Draft202012Validator(output_schema()).validate(answer.structured_content)
        assert json.loads(answer.content[0].text) == answer.structured_content
    image = drawn.content[1]
    assert isinstance(image, ImageContent)
    assert image.mime_type == "image/png"
    assert base64.b64decode(image.data) == (ran / "pictures/temperature.png").read_bytes()
    assert len(refused.content) == 1


# --- meshes made by hand -------------------------------------------------------------------


def field(rank: str = "scalar") -> FieldOf:
    return FieldOf("made_up", "none", "K", "temperature", rank, Path("none"))


def two_cells(kind: Kind) -> Read:
    """Two cells of a kind that share the side the second is mirrored in; values are y."""
    corners = np.array(kind.places, dtype=float)
    first = np.array([*corners, *(corners[list(m)].mean(axis=0) for m in kind.middles)])
    first = first * [5, 1, 1]  # thinner along y than along x, so it is opened across y
    second = first * [1, -1, 1]
    points, back = np.unique(np.concatenate([first, second]), axis=0, return_inverse=True)
    nodes = back.reshape(2, -1)
    return Read(points, points[:, 1:2], 0.0, [Cells(kind.dimension, nodes)], kind.dimension)


@pytest.mark.parametrize("kind", SOLID, ids=lambda k: f"{k.nodes} nodes")
def test_a_solid_is_seen_from_outside_only(kind: Kind) -> None:
    data = two_cells(kind)
    surface = _surface(data)
    assert sum(len(nodes) for nodes, _ in surface) == 2 * (len(kind.facets) - 1)
    for nodes, flat in surface:  # no facet lies in the shared side, and each is whole
        assert not (data.points[nodes][:, :, 1] == 0).all(axis=1).any()
        corners = data.points[_triangles(nodes, flat)]
        area = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        assert (np.linalg.norm(area, axis=1) > 0).all()


@pytest.mark.parametrize("kind", SOLID, ids=lambda k: f"{k.nodes} nodes")
def test_the_inside_shows_the_farther_half(kind: Kind) -> None:
    outside, _ = _picture(field(), two_cells(kind), None, None)
    inside, _ = _picture(field(), two_cells(kind), None, INSIDE)
    assert (outside.low, outside.high) == (-1, 1)
    assert (inside.low, inside.high) == (0, 1)  # who looks is at -y
    assert (outside.file, inside.file) == ("made_up.png", "made_up-inside.png")


def test_the_nearer_of_two_faces_is_seen() -> None:
    """The cube's value is 1 on the side toward who looks and 0 on the far one."""
    kind = next(k for k in SOLID if k.nodes == 8)
    points = np.array(kind.places, dtype=float)
    near = (points[:, 1:2] == 0).astype(float)
    data = Read(points, near, 0.0, [Cells(3, np.arange(8)[None, :])], 3)
    _, png = _picture(field(), data, None, None)
    image = pixels(png)
    drawn = image[MARGIN:-MARGIN, MARGIN : -2 * MARGIN - BAR].reshape(-1, 3)
    light = sum(is_near(colour, LIGHT) for colour in drawn[::7])
    dark = sum(is_near(colour, DARK) for colour in drawn[::7])
    assert light > 10 * max(dark, 1)


def test_components_and_even_fields() -> None:
    kind = next(k for k in KINDS if (k.dimension, k.nodes) == (2, 4))
    points = np.array([[*place, 0] for place in kind.places], dtype=float)
    cells = [Cells(2, np.arange(4)[None, :])]
    vector = Read(points, np.tile([3.0, -4.0, 0.0], (4, 1)), 0.0, cells, 2)
    size, png = _picture(field("vector"), vector, None, None)
    assert (size.component, size.low, size.high) == ("magnitude", 5, 5)
    image = pixels(png)
    inner = image[2 * MARGIN : -2 * MARGIN, 2 * MARGIN : -3 * MARGIN - BAR]
    assert (inner == inner[0, 0]).all()  # one value, one colour
    y, _ = _picture(field("vector"), vector, "y", None)
    assert (y.low, y.file) == (-4, "made_up.y.png")


def test_a_thin_mesh_is_stretched_and_said_to_be() -> None:
    kind = next(k for k in KINDS if (k.dimension, k.nodes) == (2, 4))
    points = np.array([[100 * x, y, 0] for x, y in kind.places], dtype=float)
    data = Read(points, points[:, :1], 0.0, [Cells(2, np.arange(4)[None, :])], 2)
    thin, _ = _picture(field(), data, None, None)
    assert thin.stretched
    assert thin.height > 2 * MARGIN + 50
