"""Audit generated schemas and inspect precise locations, never instance data."""

import json
import unittest
from copy import deepcopy
from typing import Any

from pydantic import BaseModel, ConfigDict, TypeAdapter

from pydantic_pairmap import PairMap
from pydantic_pairmap.audit import audit


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Branch(Closed):
    weights: PairMap[float]
    children: list["Branch"]


class Tree(Closed):
    root: Branch
    tables: PairMap[PairMap[str] | None]


class RecursiveInput(Closed):
    raw: dict[str, int]
    children: list["RecursiveInput"]


class Loose(Closed):
    labels: PairMap[Any]
    nested: PairMap[dict[str, int]]
    field: int | None = None


def closed(**fields):
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": fields,
        "required": list(fields),
    }


def findings(schema):
    return [(entry["pointer"], entry["code"]) for entry in audit(schema)]


class AuditTests(unittest.TestCase):
    def test_closed_recursive_and_nested_pairmaps_work_in_both_modes(self):
        for model in (Branch, Tree):
            for mode in ("serialization", "validation"):
                self.assertEqual(audit(model.model_json_schema(mode=mode)), [])

    def test_bad_values_inside_pairmap_and_an_optional_field(self):
        self.assertEqual(
            findings(Loose.model_json_schema()),
            [
                ("", "optional_properties"),
                ("/properties/labels/items/properties/value", "untyped_value"),
                ("/properties/nested/items/properties/value", "dynamic_map"),
            ],
        )

    def test_root_must_be_an_object_even_for_well_typed_array(self):
        for schema in (
            TypeAdapter(PairMap[str]).json_schema(),
            {},
            {"type": "string"},
            {"type": ["object", "null"], "additionalProperties": False},
        ):
            self.assertEqual(findings(schema), [("", "root_not_object")])
        with self.assertRaises(TypeError):
            audit([])

    def test_recursive_definitions_are_reported_just_once(self):
        self.assertEqual(
            findings(RecursiveInput.model_json_schema()),
            [("/$defs/RecursiveInput/properties/raw", "dynamic_map")],
        )
        self.assertEqual(audit(closed(again={"$ref": "#"})), [])

    def test_open_dynamic_and_pattern_shapes_are_distinct(self):
        schema = closed(
            arbitrary={"type": "object", "additionalProperties": True},
            implicit={"type": "object"},
            dictionary={"type": "object", "additionalProperties": {"type": "string"}},
            regex={
                "type": "object",
                "additionalProperties": False,
                "patternProperties": {"a/b": {"type": "object"}},
            },
        )
        self.assertEqual(
            findings(schema),
            [
                ("/properties/arbitrary", "open_object"),
                ("/properties/dictionary", "dynamic_map"),
                ("/properties/implicit", "open_object"),
                ("/properties/regex", "pattern_properties"),
                ("/properties/regex/patternProperties/a~1b", "open_object"),
            ],
        )
        self.assertIn("PairMap", audit(schema)[1]["hint"])

    def test_nullable_is_separate_from_optional(self):
        schema = closed(value={"anyOf": [{"type": "null"}, {"type": "integer"}]})
        self.assertEqual(audit(schema), [])
        del schema["required"]
        self.assertEqual(findings(schema), [("", "optional_properties")])

    def test_combinators_untyped_arrays_and_nested_values(self):
        schema = closed(
            examples={
                "allOf": [
                    {"anyOf": [True, {"type": "null"}]},
                    {"oneOf": [{"type": "array", "items": {}}, {"type": "string"}]},
                    {"type": "array", "prefixItems": [{"type": "integer"}, {"title": "Any"}]},
                    {"type": "array"},
                ]
            }
        )
        prefix = "/properties/examples/allOf/"
        self.assertEqual(
            findings(schema),
            [
                (prefix + "0/anyOf/0", "untyped_value"),
                (prefix + "1/oneOf/0/items", "untyped_value"),
                (prefix + "2/prefixItems/1", "untyped_value"),
                (prefix + "3", "untyped_value"),
            ],
        )

    def test_reference_fragments_and_rfc6901_escaping(self):
        ref = {"$ref": "#/$defs/a~1b%20~0"}
        schema = closed(a=ref, b=ref)
        schema["$defs"] = {"a/b ~": closed(**{"~/": {}, "": True})}
        self.assertEqual(
            findings(schema),
            [
                ("/$defs/a~1b ~0/properties/", "untyped_value"),
                ("/$defs/a~1b ~0/properties/~0~1", "untyped_value"),
            ],
        )
        # A local fragment can also point outside standard definition containers.
        custom = {"$ref": "#/custom/0", "custom": [{"type": "object"}]}
        self.assertEqual(findings(custom), [("/custom/0", "open_object")])

    def test_bad_and_external_refs_and_reference_cycle(self):
        for ref in (
            "https://example.invalid/model",
            "#/missing",
            "#/custom/00",
            "#/bad~2",
            "#/%ff",
        ):
            schema = closed(child={"$ref": ref})
            schema["custom"] = [{"type": "integer"}]
            self.assertEqual(findings(schema), [("/properties/child", "unresolved_ref")])
        cycle = {"$ref": "#/$defs/loop", "$defs": {"loop": {"$ref": "#"}}}
        self.assertEqual(findings(cycle), [("", "root_not_object")])

    def test_no_mutation_or_annotation_values_in_report(self):
        schema = closed(
            z={"type": "object", "additionalProperties": {"type": "object"}},
            a={"type": "string", "default": "private text", "enum": ["private text"]},
        )
        schema.update(
            title="private title",
            examples=[{"type": "object", "properties": {"private name": {}}}],
            default={"type": "object", "additionalProperties": True},
            description="private note",
        )
        original = deepcopy(schema)
        first = audit(schema)
        self.assertEqual(first, audit(schema))
        self.assertEqual(schema, original)
        self.assertEqual(
            findings(schema),
            [
                ("/properties/z", "dynamic_map"),
                ("/properties/z/additionalProperties", "open_object"),
            ],
        )
        self.assertNotIn("private", json.dumps(first))
        for entry in first:
            self.assertEqual(set(entry), {"pointer", "code", "hint"})
            self.assertTrue(entry["hint"])
