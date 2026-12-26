"""Public PairMap behavior with Pydantic models and standalone type adapters."""

import json
import random
import unittest
from collections import UserDict
from datetime import date
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_serializer
from pydantic_core import PydanticSerializationError

from pydantic_pairmap import PairMap


class Metric(BaseModel):
    day: date = Field(alias="recordedOn")
    count: int

    @field_serializer("count", when_used="json")
    def as_text(self, value: int) -> str:
        return str(value)


class Report(BaseModel):
    metrics: PairMap[Metric] = Field(alias="byName")


class Branch(BaseModel):
    label: str
    children: PairMap["Branch"]


class ModelTests(unittest.TestCase):
    def test_aliases_and_nested_field_serializer_round_trip(self):
        day = date(2024, 2, 29)
        metric = Metric(recordedOn=day, count=7)
        model = Report(byName={"widgets": metric})
        expected = {
            "byName": [{"key": "widgets", "value": {"recordedOn": "2024-02-29", "count": "7"}}]
        }
        self.assertEqual(model.metrics, {"widgets": metric})
        self.assertEqual(model.model_dump(), {"metrics": {"widgets": {"day": day, "count": 7}}})
        self.assertEqual(model.model_dump(mode="json", by_alias=True), expected)
        wire = model.model_dump_json(by_alias=True)
        self.assertEqual(json.loads(wire), expected)
        self.assertEqual(Report.model_validate_json(wire), model)
        self.assertEqual(Report.model_validate(expected), model)

    def test_schema_modes_follow_the_value_serializer_and_use_closed_entries(self):
        for mode, count_type in [("validation", "integer"), ("serialization", "string")]:
            schema = Report.model_json_schema(mode=mode, by_alias=True)
            self.assertEqual(schema["required"], ["byName"])
            field = schema["properties"]["byName"]
            self.assertEqual(field["type"], "array")
            item = field["items"]
            self.assertEqual(item["type"], "object")
            self.assertIs(item["additionalProperties"], False)
            self.assertEqual(set(item["required"]), {"key", "value"})
            self.assertEqual(set(item["properties"]), {"key", "value"})
            self.assertEqual(item["properties"]["key"]["type"], "string")
            ref = item["properties"]["value"]["$ref"]
            properties = schema["$defs"][ref.rsplit("/", 1)[-1]]["properties"]
            self.assertEqual(properties["recordedOn"]["format"], "date")
            self.assertEqual(properties["count"]["type"], count_type)

    def test_recursive_models_keep_finite_schema_and_typed_children(self):
        branch = Branch(label="root", children={"next": {"label": "leaf", "children": {}}})
        self.assertIsInstance(branch.children["next"], Branch)
        wire = branch.model_dump_json()
        self.assertEqual(json.loads(wire)["children"][0]["value"]["children"], [])
        self.assertEqual(Branch.model_validate_json(wire), branch)
        for mode in ("validation", "serialization"):
            schema = Branch.model_json_schema(mode=mode)
            ref = schema["$ref"]
            definition = schema["$defs"][ref.rsplit("/", 1)[-1]]
            item = definition["properties"]["children"]["items"]
            self.assertEqual(item["properties"]["value"]["$ref"], ref)

    def test_dictionary_keys_and_nested_fields_control_include_exclude(self):
        model = Report(
            byName={
                "one": Metric(recordedOn=date(2025, 1, 5), count=10),
                "two": Metric(recordedOn=date(2026, 2, 6), count=20),
            }
        )
        only_count = {"metrics": {"two": {"count"}}}
        self.assertEqual(model.model_dump(include=only_count), {"metrics": {"two": {"count": 20}}})
        selected = json.loads(model.model_dump_json(include=only_count, by_alias=True))
        self.assertEqual(selected, {"byName": [{"key": "two", "value": {"count": "20"}}]})
        excluded = model.model_dump(
            mode="json", exclude={"metrics": {"one": True, "two": {"count"}}}
        )
        self.assertEqual(excluded, {"metrics": [{"key": "two", "value": {"day": "2026-02-06"}}]})

    def test_container_settings_do_not_rewrite_distinct_keys(self):
        class Configured(BaseModel):
            model_config = ConfigDict(str_strip_whitespace=True, str_to_lower=True, extra="allow")
            values: PairMap[int]

        source = {"ABC": 1, "abc": 2, " abc ": 3}
        self.assertEqual(Configured(values=source).values, source)
        with self.assertRaises(ValidationError):
            Configured(values=[{"key": "ok", "value": 1, "extra": 0}])

    def test_post_validation_mutation_does_not_silently_stringify_keys(self):
        model = Report(byName={})
        model.metrics[1] = Metric(recordedOn=date.today(), count=1)
        with self.assertRaises(PydanticSerializationError):
            model.model_dump_json()


class AdapterTests(unittest.TestCase):
    def test_mapping_and_list_inputs_but_only_arrays_on_the_wire(self):
        adapter = TypeAdapter(PairMap[int])
        wire = [{"key": "b", "value": 2}, {"key": "a", "value": 1}]
        for value in (UserDict({"b": "2", "a": 1}), wire):
            parsed = adapter.validate_python(value)
            self.assertIs(type(parsed), dict)
            self.assertEqual(list(parsed.items()), [("b", 2), ("a", 1)])
            self.assertEqual(adapter.dump_python(parsed), parsed)
            self.assertEqual(adapter.dump_python(parsed, mode="json"), wire)
            self.assertEqual(json.loads(adapter.dump_json(parsed)), wire)
            self.assertEqual(adapter.validate_json(json.dumps(wire)), parsed)
        for value in ({}, {"a": 1}):
            with self.assertRaises(ValidationError):
                adapter.validate_json(json.dumps(value))

    def test_dates_under_strict_json_validation_preserve_wire_format(self):
        adapter = TypeAdapter(PairMap[date])
        raw = b'[{"key":"due","value":"2024-02-29"}]'
        parsed = adapter.validate_json(raw, strict=True)
        self.assertEqual(parsed, {"due": date(2024, 2, 29)})
        self.assertEqual(json.loads(adapter.dump_json(parsed)), json.loads(raw))
        with self.assertRaises(ValidationError):
            adapter.validate_json(b'[{"key":"due","value":"2025-02-29"}]')

    def test_nested_and_nullable_maps_distinguish_null_and_empty(self):
        adapter = TypeAdapter(PairMap[PairMap[int | None] | None] | None)
        source = {"none": None, "empty": {}, "filled": {"n": None, "x": 1}}
        expected = [
            {"key": "none", "value": None},
            {"key": "empty", "value": []},
            {"key": "filled", "value": [{"key": "n", "value": None}, {"key": "x", "value": 1}]},
        ]
        self.assertIsNone(adapter.validate_json(b"null"))
        self.assertEqual(adapter.dump_json(None), b"null")
        self.assertEqual(adapter.validate_python(source), source)
        self.assertEqual(json.loads(adapter.dump_json(source)), expected)
        self.assertEqual(adapter.validate_json(json.dumps(expected)), source)
        filtered = adapter.dump_json(source, include={"filled": {"x"}})
        self.assertEqual(
            json.loads(filtered), [{"key": "filled", "value": [{"key": "x", "value": 1}]}]
        )

    def test_typed_values_preserve_constraints_and_error_locations(self):
        adapter = TypeAdapter(PairMap[Annotated[int, Field(gt=0)]])
        for mode in ("validation", "serialization"):
            value = adapter.json_schema(mode=mode)["items"]["properties"]["value"]
            self.assertEqual(value["exclusiveMinimum"], 0)
        with self.assertRaises(ValidationError) as caught:
            adapter.validate_python({"a": 1, "b": 0})
        self.assertEqual(caught.exception.errors()[0]["loc"], (1, "value"))

    def test_duplicate_keys_rejected_even_for_equal_or_null_values(self):
        adapter = TypeAdapter(PairMap[int | None])
        for value in (None, 42):
            wire = [
                {"key": "a", "value": None},
                {"key": "b", "value": 8},
                {"key": "a", "value": value},
            ]
            for parse, raw in [
                (adapter.validate_python, wire),
                (adapter.validate_json, json.dumps(wire)),
            ]:
                with self.assertRaises(ValidationError) as caught:
                    parse(raw)
                error = caught.exception.errors()[0]
                self.assertEqual(error["type"], "pairmap_duplicate_key")
                self.assertEqual(error["ctx"]["index"], 2)

    def test_non_string_keys_rejected_in_maps_and_entries(self):
        adapter = TypeAdapter(PairMap[int])
        for key in [0, 3.5, True, None, b"abc", ("tuple",)]:
            with self.subTest(key=key):
                for raw in ({key: 1}, [{"key": key, "value": 1}]):
                    with self.assertRaises(ValidationError):
                        adapter.validate_python(raw)
                with self.assertRaises(PydanticSerializationError):
                    adapter.dump_json({key: 1})

    def test_malformed_entries_rejected_in_both_input_modes(self):
        adapter = TypeAdapter(PairMap[int])
        for raw in [
            None,
            False,
            1,
            "abc",
            [None],
            [[]],
            [["a", 1]],
            [{}],
            [{"key": "a"}],
            [{"value": 1}],
            [{"key": "a", "value": 1, "unknown": 2}],
            [{"key": "a", "value": "abc"}],
            [{"key": 123, "value": 1}],
        ]:
            with self.subTest(raw=raw):
                with self.assertRaises(ValidationError):
                    adapter.validate_python(raw)
                with self.assertRaises(ValidationError):
                    adapter.validate_json(json.dumps(raw))

    def test_generated_cases_match_independent_wire_format_and_reject_inserted_duplicates(self):
        adapter = TypeAdapter(PairMap[list[int] | None])
        rng = random.Random(37)
        alphabet = 'Aaz0é\u0301#/?_\t\n\x00東京🙂\\" '
        for _ in range(125):
            rows = {}
            for _ in range(rng.randrange(32)):
                key = "".join(rng.choices(alphabet, k=rng.randrange(12)))
                rows[key] = (
                    [rng.randint(-1000, 1000) for _ in range(rng.randrange(7))]
                    if rng.randrange(3)
                    else None
                )
            expected = [{"key": key, "value": val} for key, val in rows.items()]
            self.assertEqual(json.loads(adapter.dump_json(rows)), expected)
            wire = json.dumps(expected, ensure_ascii=True)
            self.assertEqual(list(adapter.validate_json(wire).items()), list(rows.items()))
            self.assertEqual(adapter.validate_python(expected), rows)
            if expected:
                expected.insert(rng.randrange(len(expected) + 1), rng.choice(expected).copy())
                with self.assertRaises(ValidationError):
                    adapter.validate_json(json.dumps(expected))
