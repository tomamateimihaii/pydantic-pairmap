"""Verify byte-level input handling separately from parsed dictionary validation."""

import json
import unittest
from datetime import date

from pydantic import BaseModel

from pydantic_pairmap import PairMap, WireError, parse_wire, replay
from pydantic_pairmap.demo import (
    DUPLICATE,
    GOOD,
    INVALID_TYPE,
    REPEATED_MEMBER,
    Inventory,
    Original,
)


class Schedule(BaseModel, extra="forbid"):
    days: PairMap[date]


class ReplayTests(unittest.TestCase):
    def assert_rejection(self, raw, expected):
        with self.assertRaises(WireError) as error:
            parse_wire(Inventory, raw)
        self.assertEqual(error.exception.code, expected)
        self.assertIsNone(error.exception.__context__)

    def test_strict_json_input_and_dates(self):
        for raw in [GOOD, GOOD.encode()]:
            self.assertEqual(parse_wire(Inventory, raw).counts["tea-pot"], 7)
        data = '{"days":[{"key":"due","value":"2024-02-29"}]}'
        self.assertEqual(parse_wire(Schedule, data).days["due"], date(2024, 2, 29))
        self.assert_rejection('{"counts":{"abc":2}}', "validation_error")
        coerced = '{"counts":[{"key":"x","value":"3"}]}'
        self.assert_rejection(coerced, "validation_error")
        self.assertEqual(parse_wire(Inventory, coerced, strict=False).counts["x"], 3)

    def test_duplicate_member_and_duplicate_key_have_separate_codes(self):
        self.assert_rejection(DUPLICATE, "pairmap_duplicate_key")
        self.assert_rejection(REPEATED_MEMBER, "duplicate_member")
        self.assert_rejection(r'{"counts":[],"coun\u0074s":[]}', "duplicate_member")
        self.assert_rejection('{"counts":[{"key":"x","key":"y","value":2}]}', "duplicate_member")

    def test_invalid_unicode_malformed_numbers_and_trailing_content(self):
        for raw in [b"[\xff", "", GOOD + GOOD, "   ", '{"counts":']:
            self.assert_rejection(raw, "invalid_json")
        for value in ("NaN", "Infinity", "-Infinity", "1e9999", "-1e400"):
            self.assert_rejection('{"counts":' + value + "}", "non_finite_number")
        self.assert_rejection(INVALID_TYPE, "validation_error")

    def test_report_does_not_repeat_input_or_exception_details(self):
        sample = '{"counts":[{"key":"private-identifier","value":"hidden-message"}]}'
        lines = [GOOD, DUPLICATE, "bad\n", REPEATED_MEMBER, sample, "\n"]
        report = replay(Inventory, (s.encode() for s in lines))
        self.assertEqual(report["total"], 6)
        self.assertEqual(report["accepted"], 1)
        self.assertEqual(report["rejected"], 5)
        self.assertEqual(
            report["counts"],
            {
                "invalid_json": 2,
                "validation_error": 1,
                "duplicate_member": 1,
                "pairmap_duplicate_key": 1,
            },
        )
        self.assertEqual([x["line"] for x in report["failures"]], [2, 3, 4, 5, 6])
        for token in ("private-identifier", "hidden-message", "mug-blue", "tea-pot"):
            self.assertNotIn(token, json.dumps(report))

    def test_bounds_diagnostics_and_requires_data(self):
        result = replay(Inventory, (DUPLICATE for _ in range(150)))
        self.assertEqual(len(result["failures"]), 20)
        self.assertEqual(result["counts"], {"pairmap_duplicate_key": 150})
        with self.assertRaisesRegex(WireError, "empty_input"):
            replay(Inventory, [])
        with self.assertRaises(TypeError):
            replay(Inventory, GOOD)
        with self.assertRaises(TypeError):
            replay(Inventory, [GOOD], strict="true")
        with self.assertRaises(TypeError):
            parse_wire(Inventory, json.loads(GOOD))

    def test_incompatible_schema_fails_even_when_all_samples_parse(self):
        result = replay(Original, ['{"counts":{"a":1}}'])
        self.assertEqual(result["accepted"], 1)
        self.assertFalse(result["ok"])
        self.assertEqual(result["schema_issues"][0]["code"], "dynamic_map")
        self.assertTrue(replay(Inventory, [GOOD, '{"counts":[]}'])["ok"])
