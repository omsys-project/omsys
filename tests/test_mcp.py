"""Tests for the MCP server: every tool, in-process, with the fake backend (ADR 0061)."""

import json
from pathlib import Path
from typing import Any

import anyio
import pytest
from jsonschema import Draft202012Validator
from mcp import Client

from omsys.cli import commands, components
from omsys.cli.commands import output_schema
from omsys.cli.mcp import TOOL_NAMES, build_server
from omsys.pipeline.internal.run import Component
from test_cli import BALANCED, CASE, FAKES, HERE, write_rule_benchmarks


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    installed = {"fake": Component("fake_backend:FakeBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:FakeMesher", FAKES))
    monkeypatch.setenv("OMSYS_CONFIG", str(tmp_path / "no-config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "case.yaml").write_text(CASE, encoding="utf-8")
    return tmp_path


def session(calls: list[tuple[str, dict[str, Any]]]) -> tuple[list[Any], list[dict[str, Any]]]:
    """Run one in-process MCP session: list the tools, then make ``calls``."""

    async def go() -> tuple[list[Any], list[dict[str, Any]]]:
        async with Client(build_server()) as client:
            tools = (await client.list_tools()).tools
            documents = []
            for name, arguments in calls:
                result = await client.call_tool(name, arguments)
                assert not result.is_error, result
                document = result.structured_content
                assert document is not None
                text = json.loads(result.content[0].text)  # the same document, as text
                assert text == document
                documents.append(document)
            return tools, documents

    return anyio.run(go)


def test_every_command_is_a_tool() -> None:
    tools, _ = session([])
    assert sorted(t.name for t in tools) == sorted(TOOL_NAMES)
    by_name = {t.name: t for t in tools}
    assert by_name["check"].input_schema["required"] == ["case"]
    assert by_name["run"].annotations.read_only_hint is False
    assert by_name["schema"].annotations.read_only_hint is True


def test_every_tool_returns_the_cli_document(fakes: Path) -> None:
    case = str(fakes / "case.yaml")
    calls = [
        ("errors", {}),
        ("schema", {"name": "run"}),
        ("schema", {"name": "manifest"}),
        ("catalog", {}),
        ("catalog", {"name": "heat_transfer"}),
        ("backends", {}),
        ("check", {"case": case, "backend": "fake"}),
        ("run", {"case": case, "output": str(fakes / "run")}),
        ("report", {"directory": str(fakes / "run")}),
        ("schema", {"at": "/geometry"}),
        ("inspect", {"file": case}),
        ("examples", {}),
        ("examples", {"name": "geo_file", "output": str(fakes / "example")}),
    ]
    _, documents = session(calls)
    validator = Draft202012Validator(output_schema())
    for (name, _), document in zip(calls, documents, strict=True):
        validator.validate(document)
        assert document["command"] == name
        assert document["ok"] is True, document["issues"]
    assert documents[1]["result"]["schema"] == commands.SCHEMAS["run"]()
    assert documents[7]["result"]["status"] == "succeeded"
    assert documents[7]["result"]["directory"] == str(fakes / "run")
    assert (fakes / "run" / "run.json").is_file()
    assert documents[9]["result"]["schema"]["title"] == "Geometry"
    assert documents[10]["result"]["entities"][0]["regions"] == ["domain"]
    assert (fakes / "example" / "plate_with_hole.geo").is_file()


def test_failures_are_documents_with_codes(fakes: Path) -> None:
    calls = [
        ("check", {"case": str(fakes / "missing.yaml")}),
        ("run", {"case": str(fakes / "case.yaml"), "backend": "nope"}),
        ("catalog", {"name": "heat"}),
        ("schema", {"name": "mesh"}),
        ("report", {"directory": str(fakes)}),
        ("verify", {"benchmark": str(fakes / "missing.yaml")}),
    ]
    _, documents = session(calls)
    codes = [[i["code"] for i in d["issues"]] for d in documents]
    assert codes == [
        ["cli.file_not_found"],
        ["cli.unknown_backend"],
        ["cli.unknown_physics"],
        ["cli.unknown_schema"],
        ["run.record_unreadable"],
        ["cli.file_not_found"],
    ]
    for document in documents:
        Draft202012Validator(output_schema()).validate(document)
        assert document["ok"] is False


def test_a_refusal_names_the_backends_that_can_run_the_case(
    fakes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = {
        "serial": Component("fake_backend:FakeBackend", FAKES),
        "parallel": Component("fake_backend:ParallelBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    config = fakes / "config.toml"
    config.write_text("[limits]\nranks = 8\n", encoding="utf-8")
    monkeypatch.setenv("OMSYS_CONFIG", str(config))
    case = fakes / "two_ranks.yaml"
    case.write_text(CASE + "resources: { ranks: 2 }\n", encoding="utf-8")
    _, documents = session(
        [
            ("check", {"case": str(case), "backend": "serial"}),
            ("run", {"case": str(case), "backend": "serial", "output": str(fakes / "out")}),
        ]
    )
    for document in documents:
        assert [(i["code"], i.get("alternatives", [])) for i in document["issues"]] == [
            ("backend.unsupported_resources", []),
            ("backend.cannot_run", ["parallel"]),
        ]
    assert documents[1]["result"]["status"] == "refused"


def test_a_failed_check_is_a_document_with_its_code(
    fakes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = {"fake": Component("fake_backend:UnbalancedBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SquareMesher", FAKES))
    (fakes / "case.yaml").write_text(BALANCED, encoding="utf-8")
    run = str(fakes / "run")
    _, (ran, checked) = session(
        [
            ("run", {"case": str(fakes / "case.yaml"), "output": run}),
            ("query", {"run": run, "kind": "checks"}),
        ]
    )
    for document in (ran, checked):
        Draft202012Validator(output_schema()).validate(document)
    assert ran["ok"] is False
    assert [(i["code"], i["pointer"]) for i in ran["issues"]] == [
        ("check.balance_failed", "/physics/body")
    ]
    assert [c["status"] for c in ran["result"]["checks"]] == ["passed", "failed"]
    assert checked["ok"] is True and checked["result"]["passed"] is False
    assert checked["result"]["checks"][1]["reason"].startswith("the energy balance is off by")


def test_check_reports_elasticity_codes() -> None:
    rejected = Path(__file__).parent / "model" / "cases" / "rejected"
    _, documents = session(
        [
            ("check", {"case": str(rejected / "elastic_z_component_in_2d.yaml")}),
            ("check", {"case": str(rejected / "elastic_plane_in_3d.yaml")}),
        ]
    )
    assert [[(i["code"], i["pointer"]) for i in d["issues"]] for d in documents] == [
        [
            ("model.component_out_of_plane", "/physics/plate/body_force/z"),
            ("model.component_out_of_plane", "/physics/plate/boundary_conditions/0/z"),
        ],
        [("model.plane_not_allowed", "/physics/plate/plane")],
    ]


def test_check_reports_flow_codes(fakes: Path) -> None:
    cases = Path(__file__).parent / "model" / "cases"
    unfinished = str(cases / "rejected" / "flow_boundary_without_condition.yaml")
    cavity = str(cases / "valid" / "lid_driven_cavity.yaml")
    _, documents = session(
        [
            ("check", {"case": unfinished}),
            ("check", {"case": cavity}),
            ("check", {"case": cavity, "backend": "fake"}),
            ("catalog", {"name": "incompressible_flow"}),
        ]
    )
    for document in documents:
        Draft202012Validator(output_schema()).validate(document)
    assert documents[3]["ok"] is True
    found = [[(i["code"], i["pointer"]) for i in d["issues"]] for d in documents]
    assert found[0] == [("model.boundary_without_condition", "/physics/cavity/boundary_conditions")]
    assert found[1] == []
    assert ("backend.unsupported_physics", "/physics/cavity/type") in found[2]


def test_check_reads_material_files_beside_the_case(fakes: Path) -> None:
    text = (fakes / "case.yaml").read_text("utf-8")
    materials = [line for line in text.splitlines() if line.startswith("materials:")]
    assert len(materials) == 1, text
    (fakes / "lib").mkdir()
    (fakes / "lib" / "steel.yaml").write_text("conductivity: 45 W/(m*K)\n", encoding="utf-8")
    name = materials[0].split("{", 1)[1].split(":", 1)[0].strip()
    with_file = text.replace(materials[0], f"materials: {{{name}: {{$ref: lib/steel.yaml}}}}")
    (fakes / "with_file.yaml").write_text(with_file, encoding="utf-8")
    (fakes / "missing_file.yaml").write_text(with_file.replace("lib/", "nowhere/"), "utf-8")
    _, documents = session(
        [
            ("check", {"case": str(fakes / "with_file.yaml")}),
            ("check", {"case": str(fakes / "missing_file.yaml")}),
        ]
    )
    assert documents[0]["ok"] is True and documents[0]["result"]["valid"] is True
    assert [(i["code"], i["pointer"]) for i in documents[1]["issues"]] == [
        ("material.file_not_found", f"/materials/{name}/$ref")
    ]


def test_unexpected_errors_are_documents_with_codes(
    fakes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(commands, "run", broken)
    monkeypatch.setattr(commands, "errors", broken)
    _, documents = session([("run", {"case": str(fakes / "case.yaml")}), ("errors", {})])
    for name, document in zip(("run", "errors"), documents, strict=True):
        Draft202012Validator(output_schema()).validate(document)
        assert document["command"] == name
        assert [i["code"] for i in document["issues"]] == ["cli.unexpected_error"]
        assert "No space left on device" in document["issues"][0]["message"]


def test_run_takes_a_wall_time(fakes: Path) -> None:
    (fakes / "no-config.toml").write_text('[limits]\nwall_time = "1 h"\n', "utf-8")
    case = str(fakes / "case.yaml")
    _, documents = session(
        [
            ("run", {"case": case, "output": str(fakes / "a"), "wall_time": "2 h"}),
            ("run", {"case": case, "output": str(fakes / "b"), "wall_time": 7200}),
        ]
    )
    for document in documents:
        assert [i["code"] for i in document["issues"]] == ["limits.wall_time_exceeded"]


def test_verify_reports_every_kind_of_rule(fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    installed = {"field": Component("fake_backend:FieldBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    write_rule_benchmarks(fakes)
    _, documents = session(
        [
            ("verify", {"benchmark": str(fakes / "single.yaml"), "output": str(fakes / "a")}),
            ("verify", {"benchmark": str(fakes / "temporal.yaml"), "output": str(fakes / "b")}),
            ("verify", {"benchmark": str(fakes / "published.yaml"), "output": str(fakes / "c")}),
            ("verify", {"benchmark": str(fakes / "profile.yaml"), "output": str(fakes / "d")}),
        ]
    )
    for document in documents:
        Draft202012Validator(output_schema()).validate(document)
    single, temporal, published, profile = (d["result"]["rules"] for d in documents)
    assert [r["status"] for r in single] == ["passed", "failed"]
    assert [i["code"] for i in documents[0]["issues"]] == [
        "verify.unsupported_result",
        "verify.rule_failed",
    ]
    assert documents[1]["ok"] is True
    assert temporal[0]["rates"] == pytest.approx([2])
    assert documents[2]["ok"] is True
    assert (published[0]["rule"], published[0]["values"]) == ("point_value", [2.0])
    assert (profile[0]["rule"], profile[0]["errors"]) == ("profile", [0.25])
    assert profile[0]["worst"] == [[1, 0, 0]]


def test_compare_runs_a_benchmark_on_each_backend(
    fakes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = {
        "a": Component("fake_backend:FieldBackend", FAKES),
        "b": Component("fake_backend:OffsetFieldBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    write_rule_benchmarks(fakes)
    benchmark = str(fakes / "published.yaml")
    _, documents = session(
        [
            ("compare", {"benchmark": benchmark, "output": str(fakes / "c")}),
            ("compare", {"benchmark": benchmark, "backends": ["a"]}),
        ]
    )
    for document in documents:
        Draft202012Validator(output_schema()).validate(document)
    both, one = documents
    assert both["ok"] is False  # b fails the rule; the spread itself never does
    assert [b["status"] for b in both["result"]["backends"]] == ["passed", "failed"]
    assert both["result"]["rules"][0]["by_backend"] == {"a": [2.0], "b": [2.25]}
    assert [i["code"] for i in one["issues"]] == ["compare.backends_required"]


def test_query_returns_the_cli_document(fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    installed = {"field": Component("fake_backend:FieldBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SquareMesher", FAKES))
    run = str(fakes / "run")
    field = {"run": run, "field": "temperature"}
    calls = [
        ("run", {"case": str(fakes / "case.yaml"), "output": run}),
        ("query", {"run": run, "kind": "contents"}),
        ("query", {"run": run, "kind": "stats", "field": "temperature", "region": "domain"}),
        ("query", {"run": run, "kind": "probe", "field": "temperature", "point": [0.5, "50 cm"]}),
        ("query", {"run": run, "kind": "integral", "field": "temperature", "region": "xmax"}),
        ("query", {"run": run, "kind": "convergence"}),
        ("query", {"run": run, "kind": "checks"}),
        ("query", {"run": run, "kind": "stats", "field": "temperature", "region": "x"}),
        ("query", {**field, "kind": "probe", "points": [[0.5, 0.5], ["1 m", 0]]}),
        ("query", {**field, "kind": "line", "start": [0, 0], "end": [1, "1 m"], "samples": 3}),
    ]
    _, documents = session(calls)
    validator = Draft202012Validator(output_schema())
    for (_, arguments), document in zip(calls[1:], documents[1:], strict=True):
        validator.validate(document)
        expected = commands.query(
            Path(run),
            arguments["kind"],
            field=arguments.get("field"),
            region=arguments.get("region"),
            points=[arguments["point"]] if "point" in arguments else arguments.get("points"),
            **{k: arguments.get(k) for k in ("start", "end", "samples")},
        )
        assert document["result"] == expected.result
        assert [i["code"] for i in document["issues"]] == [i.code for i in expected.issues]
    assert documents[3]["result"]["values"][0]["value"] == pytest.approx(1.5)
    assert [c["status"] for c in documents[6]["result"]["checks"]] == ["not_checked"] * 2
    assert [c["check"] for c in documents[0]["result"]["checks"]] == ["convergence", "balance"]
    assert [i["code"] for i in documents[7]["issues"]] == ["query.unknown_region"]
    assert [p["point"] for p in documents[8]["result"]["points"]] == [[0.5, 0.5, 0], [1, 0, 0]]
    assert documents[9]["result"]["samples"] == 3
    tools, _ = session([])
    query = next(t for t in tools if t.name == "query")
    assert query.annotations.read_only_hint is True
    assert query.input_schema["required"] == ["run", "kind"]


def test_dry_run_returns_the_cli_document(fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    installed = {"fake": Component("fake_backend:CountingBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SquareMesher", FAKES))
    case = str(fakes / "case.yaml")
    tools, documents = session([("dry_run", {"case": case}), ("dry_run", {"case": "none.yaml"})])
    validator = Draft202012Validator(output_schema())
    for document in documents:
        validator.validate(document)
    assert documents[0]["command"] == "dry-run"
    assert documents[0]["result"] == commands.dry_run(Path(case)).result
    assert documents[0]["result"]["dofs"] == {"temperature": 4}
    assert documents[1]["ok"] is False and documents[1]["issues"]
    tool = next(t for t in tools if t.name == "dry_run")
    assert tool.annotations.read_only_hint is True
    assert tool.input_schema["required"] == ["case"]


def test_backend_auto_returns_the_choice(fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    installed = {
        "picky": Component("fake_backend:MaterialRefusingBackend", FAKES),
        "plain": Component("fake_backend:FakeBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    case = str(fakes / "case.yaml")
    _, documents = session(
        [
            ("check", {"case": case, "backend": "auto"}),
            ("run", {"case": case, "backend": "auto", "output": str(fakes / "auto")}),
        ]
    )
    validator = Draft202012Validator(output_schema())
    for document in documents:
        validator.validate(document)
        assert document["ok"] is True, document["issues"]
        assert document["result"]["selection"]["chosen"] == "plain"
        assert document["result"]["selection"]["decided_by"] == "validate"
    assert documents[1]["result"]["backend"] == "plain"
    record = json.loads((fakes / "auto" / "run.json").read_text("utf-8"))
    assert record["selection"]["candidates"][0]["issues"][0]["code"] == "backend.not_well_posed"


def test_run_retries_alternatives_on_request(fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    installed = {"flaky": Component("fake_backend:FlakyBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    case = str(fakes / "case.yaml")
    tools, documents = session(
        [("run", {"case": case, "output": str(fakes / "retried"), "retry_alternatives": True})]
    )
    (document,) = documents
    Draft202012Validator(output_schema()).validate(document)
    assert document["ok"] is True, document["issues"]
    assert [a["status"] for a in document["result"]["attempts"]] == ["failed", "solved"]
    run = next(t for t in tools if t.name == "run")
    assert run.input_schema["properties"]["retry_alternatives"]["default"] is False


def test_a_scripted_agent_session_goes_from_a_case_to_a_checked_answer(
    fakes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent loop of milestone M3 in one session: read the catalog, write a case, fix
    what `check` reports from its pointer and alternatives alone, choose a backend with
    "auto", dry-run, run, and query the run for its checks and its numbers.

    The backends are fakes: the numbers are their fixtures, and only the loop is tested.
    The same loop on LE1 with the real engines is the milestone's acceptance test.
    """
    import yaml

    installed = {
        "reacting": Component("fake_backend:CountingReactingBackend", FAKES),
        "warning": Component("fake_backend:WarningBackend", FAKES),
    }
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    monkeypatch.setattr(components, "mesher", lambda: Component("fake_backend:SquareMesher", FAKES))
    validator = Draft202012Validator(output_schema())
    case = fakes / "agent.yaml"
    seen: list[str] = []

    async def script(client: Client) -> None:
        async def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
            result = await client.call_tool(tool, arguments)
            assert not result.is_error, result
            document = result.structured_content
            assert document is not None
            validator.validate(document)
            seen.append(tool)
            return document

        tools = {t.name: t for t in (await client.list_tools()).tools}
        kinds = tools["query"].input_schema["properties"]["kind"]["enum"]
        assert {"contents", "stats", "checks"} <= set(kinds)

        entry = await call("catalog", {"name": "heat_transfer"})
        assert entry["ok"], entry["issues"]

        # A first draft names a boundary the geometry does not have.
        case.write_text(BALANCED.replace("boundary: xmin", "boundary: left"), encoding="utf-8")
        checked = await call("check", {"case": str(case)})
        assert checked["ok"] is False
        (issue,) = checked["issues"]
        assert issue["code"] == "reference.unknown_region"
        # Fix it from the document alone: the pointer says where, the alternatives what.
        assert "xmin" in issue["alternatives"]
        document = yaml.safe_load(case.read_text("utf-8"))
        *path, last = issue["pointer"].strip("/").split("/")
        node = document
        for key in path:
            node = node[int(key)] if isinstance(node, list) else node[key]
        node[last] = "xmin"
        case.write_text(yaml.safe_dump(document), encoding="utf-8")

        checked = await call("check", {"case": str(case), "backend": "auto"})
        assert checked["ok"], checked["issues"]
        assert checked["result"]["selection"]["chosen"] == "reacting"  # fewer warnings

        counted = await call("dry_run", {"case": str(case), "backend": "auto"})
        assert counted["ok"], counted["issues"]
        assert counted["result"]["selection"]["chosen"] == "reacting"

        run = str(fakes / "agent-run")
        ran = await call("run", {"case": str(case), "backend": "auto", "output": run})
        assert ran["ok"], ran["issues"]
        assert ran["result"]["backend"] == "reacting"

        contents = await call("query", {"run": run, "kind": "contents"})
        assert "temperature" in [f["field"] for f in contents["result"]["fields"]]
        verdict = await call("query", {"run": run, "kind": "checks"})
        assert verdict["result"]["passed"] is True
        stats = await call(
            "query", {"run": run, "kind": "stats", "field": "temperature", "region": "xmax"}
        )
        assert stats["ok"] and stats["result"]["statistics"], stats["issues"]
        # A mistaken question is answered with a code and what would have been right.
        wrong = await call("query", {"run": run, "kind": "stats", "field": "heat"})
        assert wrong["ok"] is False
        assert "temperature" in wrong["issues"][0]["alternatives"]

    async def go() -> None:
        async with Client(build_server()) as client:
            await script(client)

    anyio.run(go)
    assert {"query", "dry_run", "run", "check"} <= set(seen)


def test_a_coupled_run_over_mcp(fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    installed = {"able": Component("fake_backend:CoupledBackend", FAKES)}
    monkeypatch.setattr(components, "backends", lambda: dict(installed))
    mesher = Component("fake_backend:PlatesMesher", FAKES)
    monkeypatch.setattr(components, "mesher", lambda: mesher)
    case = str(HERE / "model" / "cases" / "valid" / "coupled_plates.yaml")
    run = str(fakes / "run")
    _, documents = session(
        [
            ("run", {"case": case, "backend": "plate=able,block=able", "output": run}),
            ("query", {"run": run, "kind": "contents"}),
            ("query", {"run": run, "kind": "checks", "block": "plate"}),
            ("query", {"run": run, "kind": "checks"}),
        ]
    )
    assert documents[0]["ok"], documents[0]["issues"]
    assert set(documents[0]["result"]["blocks"]) == {"plate", "block"}
    assert [b["block"] for b in documents[1]["result"]["blocks"]] == ["plate", "block"]
    assert documents[2]["ok"]
    assert [i["code"] for i in documents[3]["issues"]] == ["query.block_required"]
