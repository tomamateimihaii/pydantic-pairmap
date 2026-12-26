"""Public command workflows on temporary UTF-8 data."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from pydantic_pairmap.cli import main
from pydantic_pairmap.demo import GOOD

MODEL = "pydantic_pairmap.demo:Inventory"


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name) / "sample"

    def run_cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            actual = main(list(map(str, args)))
        self.assertEqual(actual, status, (out.getvalue(), err.getvalue()))
        if status == 2:
            self.assertFalse(out.getvalue())
            return err.getvalue()
        self.assertFalse(err.getvalue())
        return out.getvalue()

    def test_demo_writes_reusable_inputs_and_never_overwrites(self):
        self.assertIn("PASS", self.run_cli("demo", "--dir", self.folder))
        self.assertIn("exists", self.run_cli("demo", "--dir", self.folder, status=2))
        data = json.loads(self.run_cli("demo", "--json"))
        self.assertTrue(data["ok"])
        self.assertEqual(data["controls"]["rejected"], 3)
        before = self.run_cli("audit", self.folder / "before.json", status=1)
        self.assertIn("/properties/counts", before)
        self.assertIn("PairMap", before)
        self.assertIn("PASS", self.run_cli("audit", self.folder / "after.json"))
        for path, status in [("cases.jsonl", 1), ("valid.jsonl", 0)]:
            report = json.loads(
                self.run_cli(
                    "replay", self.folder / path, "--model", MODEL, "--json", status=status
                )
            )
            self.assertEqual(report["ok"], status == 0)
            self.assertEqual(report["accepted"], 1)

    def test_stdin_and_value_coercion(self):
        row = GOOD.replace('":2}', '":"2"}')
        for args, status in [([], 1), (["--coerce"], 0)]:
            stdin = io.TextIOWrapper(io.BytesIO(row.encode()))
            with patch("sys.stdin", stdin):
                text = self.run_cli("replay", "-", "--model", MODEL, *args, status=status)
            self.assertNotIn("mug-blue", text)
            self.assertIn("FAIL" if status else "PASS", text)

    def test_invalid_input_and_unknown_model(self):
        for body in ["", "false", '{"x": 1, "x": 2}', "NaN", "untrusted_payload"]:
            self.folder.write_text(body, encoding="utf-8")
            report = self.run_cli("audit", self.folder, "--json", status=2)
            self.assertIn("error", json.loads(report))
            self.assertNotIn("untrusted_payload", report)
        for spec in ("invalid", "pkg/../../:Thing", "nosuchpkg_generated:Order", "json:loads"):
            self.run_cli("replay", self.folder, "--model", spec, status=2)

    def test_empty_files_missing_files_and_blank_lines(self):
        self.run_cli("audit", self.folder, status=2)
        self.folder.write_bytes(b"")
        self.assertIn(
            "empty_input", self.run_cli("replay", self.folder, "--model", MODEL, status=2)
        )
        self.folder.write_bytes(b"\n" * 100)
        human = self.run_cli("replay", self.folder, "--model", MODEL, status=1)
        self.assertIn("first 20", human)
        self.assertIn("100 rejected", human)
        self.assertNotIn("Line 21", human)
