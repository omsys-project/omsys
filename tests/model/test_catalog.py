"""Tests for the physics catalog held in the schema (ADR 0047)."""

import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from omsys.model.catalog import CATALOG_KEY, catalog_entries, render_catalog_docs
from omsys.model.dimensions import ANY, DIMENSIONS, OF_THE_UNKNOWN
from omsys.model.schema import load_schema

DOCS = Path(__file__).resolve().parents[2] / "docs" / "reference" / "catalog"


def walk(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


def resolve(schema: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    ref: str = node["$ref"]
    resolved: dict[str, Any] = schema["$defs"][ref.removeprefix("#/$defs/")]
    return resolved


def test_catalog_entries() -> None:
    assert list(catalog_entries()) == [
        "heat_transfer",
        "hyperelasticity",
        "incompressible_flow",
        "linear_elasticity",
        "plasticity",
        "thermal_flow",
        "weak_form",
    ]


def test_physics_block_branches_are_exactly_the_catalog_entries() -> None:
    schema = load_schema()
    branches = [resolve(schema, b) for b in schema["$defs"]["physics_block"]["oneOf"]]
    types = [b["properties"]["type"]["const"] for b in branches]
    assert all(CATALOG_KEY in b for b in branches)
    assert sorted(types) == list(catalog_entries())
    for branch, type_ in zip(branches, types, strict=True):
        assert branch[CATALOG_KEY]["name"] == type_


def test_every_dimension_name_is_known() -> None:
    schema = load_schema()
    used = {n["x-omsys-dimension"] for n in walk(schema) if "x-omsys-dimension" in n}
    for entry in catalog_entries(schema).values():
        catalog = entry[CATALOG_KEY]
        for key in ("parameters", "material_properties", "fields"):
            used |= {item["dimension"] for item in catalog[key]}
    used -= {ANY, OF_THE_UNKNOWN}  # those a weak form gives itself (ADR 0129)
    assert used, "no dimensions found"
    assert used <= DIMENSIONS.keys(), used - DIMENSIONS.keys()


@pytest.mark.parametrize("name", list(catalog_entries()))
def test_catalog_matches_schema_shape(name: str) -> None:
    schema = load_schema()
    definition = catalog_entries(schema)[name]
    catalog = definition[CATALOG_KEY]
    properties = definition["properties"]

    for parameter in catalog["parameters"]:
        prop = properties[parameter["name"]]
        assert prop["x-omsys-dimension"] == parameter["dimension"]

    bc_items = resolve(schema, properties["boundary_conditions"]["items"])
    bc_types = [resolve(schema, b)["properties"]["type"]["const"] for b in bc_items["oneOf"]]
    assert bc_types == [bc["type"] for bc in catalog["boundary_conditions"]]

    field_names = {f["name"] for f in catalog["fields"]}
    # What a block exchanges is a result of it, or what acts on it (ADR 0125).
    acting = {"force", *(["displacement"] if "mesh_displacement" in field_names else [])}
    assert set(catalog["coupling_fields"]) <= field_names | acting
    assert catalog["character"]
    assert set(catalog["character"]) <= {"steady", "transient"}

    for option in catalog.get("options", []):
        assert properties[option["name"]]["enum"] == option["values"]
    for prop in catalog["material_properties"]:
        assert set(prop.get("range", {})) <= {
            "minimum",
            "exclusive_minimum",
            "exclusive_maximum",
        }


@pytest.mark.parametrize("name", list(catalog_entries()))
def test_catalog_examples_are_valid_physics_blocks(name: str) -> None:
    schema = load_schema()
    case = {
        "schema": "omsys/v0.1",
        "problem": {"kind": "field"},
        "geometry": {"shape": "rectangle", "min": [0, 0], "max": [1, 1]},
        "mesh": {"generator": "gmsh", "size": 0.1},
        "physics": {},
    }
    validator = Draft202012Validator(schema)
    examples = catalog_entries(schema)[name]["examples"]
    assert examples
    for example in examples:
        case["physics"] = {"body": copy.deepcopy(example)}
        validator.validate(case)


def test_catalog_docs_are_up_to_date() -> None:
    pages = render_catalog_docs()
    committed = {p.name: p.read_text("utf-8") for p in DOCS.glob("*.md")}
    assert committed.keys() == pages.keys(), "run `pixi run reference-docs`"
    for name, text in pages.items():
        assert committed[name] == text, f"{name} is stale; run `pixi run reference-docs`"
