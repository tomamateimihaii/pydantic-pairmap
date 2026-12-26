"""Independent draft 2020-12 checks for the JSON produced by PairMap."""

import json
import unittest
from typing import Annotated

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from pydantic_pairmap import PairMap, audit, parse_wire
from pydantic_pairmap.demo import DUPLICATE, Inventory

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None


class Metric(BaseModel, extra="forbid"):
    passed: bool
    durations: PairMap[Annotated[int, Field(ge=0)] | None]


class Run(BaseModel, extra="forbid"):
    results: PairMap[Metric] = Field(min_length=1, max_length=2)


class ContractTests(unittest.TestCase):
    def test_map_length_applies_to_python_and_json(self):
        for mode in ("validation", "serialization"):
            schema = Run.model_json_schema(mode=mode)
            self.assertEqual(audit(schema), [])
            array = schema["properties"]["results"]
            self.assertEqual((array["minItems"], array["maxItems"]), (1, 2))
        one = Metric(passed=True, durations={})
        for n in (0, 3):
            with self.assertRaises(ValidationError):
                Run(results={str(i): one for i in range(n)})
            raw = {
                "results": [{"key": str(i), "value": one.model_dump(mode="json")} for i in range(n)]
            }
            with self.assertRaises(ValidationError):
                Run.model_validate_json(json.dumps(raw))
        self.assertEqual(Run(results={"x": one}).results["x"], one)

    def test_key_cannot_coerce_even_with_non_strict_values(self):
        adapter = TypeAdapter(PairMap[int])
        for data in ({b"xyz": 1}, [{"key": b"xyz", "value": "1"}]):
            with self.assertRaises(ValidationError):
                adapter.validate_python(data, strict=False)

    @unittest.skipUnless(Draft202012Validator, "install the checks extra")
    def test_schema_accepts_roundtrip_and_rejects_malformed_structure(self):
        metric = Metric(passed=True, durations={"p/99": 89, "雪": None})
        run = Run(results={"trial-1": metric, "trial-2": metric})
        valid = json.loads(run.model_dump_json())
        self.assertEqual(parse_wire(Run, run.model_dump_json()), run)
        for mode in ("validation", "serialization"):
            schema = Run.model_json_schema(mode=mode)
            Draft202012Validator.check_schema(schema)
            validator = Draft202012Validator(schema)
            validator.validate(valid)
            for bad in [
                {"results": []},
                {"results": {"trial-1": metric.model_dump(mode="json")}},
                {"results": [{"key": 3, "value": metric.model_dump(mode="json")}]},
                {"results": [{"key": "a", "value": metric.model_dump(mode="json"), "extra": 42}]},
                {
                    "results": [
                        {
                            "key": "a",
                            "value": {"passed": True, "durations": [{"key": "x", "value": -1}]},
                        }
                    ]
                },
            ]:
                self.assertFalse(validator.is_valid(bad))

    @unittest.skipUnless(Draft202012Validator, "install the checks extra")
    def test_key_uniqueness_requires_runtime_validation(self):
        Draft202012Validator(Inventory.model_json_schema()).validate(json.loads(DUPLICATE))
        with self.assertRaises(ValidationError):
            Inventory.model_validate_json(DUPLICATE)
