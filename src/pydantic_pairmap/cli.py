"""Preflight one JSON Schema or replay JSONL through a trusted Pydantic model."""

import argparse
import importlib
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from . import demo
from .audit import audit
from .replay import WireError, _read_json, parse_wire, replay


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pairmap", description="Check dynamic fields in agent schemas"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    example = commands.add_parser(
        "demo", help="compare two schemas and test four synthetic records"
    )
    example.add_argument("--dir", type=Path, help="write the example data to a new directory")
    check = commands.add_parser(
        "audit", help="inspect one JSON Schema, without importing your code"
    )
    check.add_argument("path", help="UTF-8 schema file or - for stdin")
    run = commands.add_parser("replay", help="validate raw JSONL with a trusted Python model")
    run.add_argument("path", help="one JSON value per line or - for stdin")
    run.add_argument("--model", required=True, help="import a trusted module:ModelName")
    run.add_argument(
        "--coerce", action="store_true", help="allow Pydantic's non-strict value conversions"
    )
    for command in (example, check, run):
        command.add_argument("--json", action="store_true", help="write a machine-readable report")
    return parser


def _model(spec: str) -> type[BaseModel]:
    module, _, name = spec.partition(":")
    if not name.isidentifier() or not all(part.isidentifier() for part in module.split(".")):
        raise WireError("expected module:ModelName")
    try:
        candidate = getattr(importlib.import_module(module), name)
    except (Exception, SystemExit):
        raise WireError("could not import the selected model") from None
    if not isinstance(candidate, type) or not issubclass(candidate, BaseModel):
        raise WireError("select a Pydantic BaseModel subclass")
    return candidate


def _sample(folder: Path | None) -> dict[str, Any]:
    original = demo.Original.model_json_schema()
    fixed = demo.Inventory.model_json_schema()
    lines = [demo.GOOD, demo.DUPLICATE, demo.REPEATED_MEMBER, demo.INVALID_TYPE]
    before = audit(original)
    result = replay(demo.Inventory, lines)
    data = parse_wire(demo.Inventory, demo.GOOD)
    ok = (
        [item["code"] for item in before] == ["dynamic_map"]
        and not result["schema_issues"]
        and result["counts"]
        == {"pairmap_duplicate_key": 1, "duplicate_member": 1, "validation_error": 1}
        and data.counts == {"mug-blue": 2, "tea-pot": 7}
        and json.loads(data.model_dump_json()) == json.loads(demo.GOOD)
    )
    if folder is not None and ok:
        folder.mkdir()
        for name, value in [("before", original), ("after", fixed)]:
            (folder / f"{name}.json").write_text(
                json.dumps(value, indent=2) + "\n", encoding="utf-8"
            )
        (folder / "cases.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (folder / "valid.jsonl").write_text(demo.GOOD + "\n", encoding="utf-8")
    return {
        "ok": ok,
        "original": before,
        "python": data.model_dump(),
        "wire": data.model_dump(mode="json"),
        "controls": result,
    }


def _run(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "demo":
        return _sample(args.dir)
    stream = nullcontext(sys.stdin.buffer) if args.path == "-" else Path(args.path).open("rb")
    with stream as source:
        if args.command == "audit":
            schema = _read_json(source.read())
            if not isinstance(schema, dict):
                raise WireError("schema must be a JSON object")
            issues = audit(schema)
            return {"ok": not issues, "schema_issues": issues}
        return replay(_model(args.model), source, strict=not args.coerce)


def _show(command: str, report: dict[str, Any]) -> None:
    if command == "demo":
        print(
            "Before |",
            report["original"][0]["pointer"] if report["original"] else "no finding",
            "| dynamic dictionary",
        )
        print("Python |", report["python"])
        print("JSON   |", json.dumps(report["wire"], separators=(",", ":")))
        print(
            "Replay |",
            report["controls"]["accepted"],
            "accepted,",
            report["controls"]["rejected"],
            "expected rejections",
        )
    else:
        for issue in report["schema_issues"]:
            pointer = json.dumps(issue["pointer"]) if issue["pointer"] else "(root)"
            print(f"{issue['code']} at {pointer} | {issue['hint']}")
        if command == "replay":
            print(f"{report['accepted']}/{report['total']} accepted, {report['rejected']} rejected")
            for failure in report["failures"]:
                print(f"  Line {failure['line']} | {failure['code']}")
            if report["rejected"] > len(report["failures"]):
                print("Showing the first 20 rejected rows.")
    print("PASS" if report["ok"] else "FAIL")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        report = _run(args)
    except WireError as exc:
        error = exc.code
    except FileExistsError:
        error = "output exists, choose a new directory"
    except OSError:
        error = "cannot read input or write demo files"
    except Exception:
        # A custom validator can include sample contents in its exception.
        error = "model or schema processing failed"
    else:
        if args.json:
            print(json.dumps(report, sort_keys=True))
        else:
            _show(args.command, report)
        return 0 if report["ok"] else 1
    print(json.dumps({"error": error}) if args.json else f"pairmap: {error}", file=sys.stderr)
    return 2
