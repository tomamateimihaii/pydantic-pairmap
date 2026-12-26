"""Replay raw model output without recording the contents of any sample."""

import json
import math
from collections import Counter
from collections.abc import Iterable
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from .audit import audit

_Model = TypeVar("_Model", bound=BaseModel)


class WireError(ValueError):
    """A stable error code safe to include in a replay report."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise WireError("duplicate_member")
        result[key] = value
    return result


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise WireError("non_finite_number")
    return value


def _read_json(raw: str | bytes) -> Any:
    if not isinstance(raw, (str, bytes)):
        raise TypeError("expected str or bytes containing JSON")
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        return json.loads(
            text, object_pairs_hook=_members, parse_constant=_finite, parse_float=_finite
        )
    except WireError as exc:
        code = exc.code
    except (ValueError, RecursionError):
        code = "invalid_json"
    # JSONDecodeError retains the entire source text. Drop the exception chain.
    raise WireError(code)


def parse_wire(model: type[_Model], raw: str | bytes, *, strict: bool = True) -> _Model:
    """Check raw JSON members first, then run Pydantic in JSON mode.

    The first pass sees repeated members before a JSON decoder can collapse
    them. Keeping the original bytes for validation preserves JSON-specific
    Pydantic rules for arrays and typed values such as dates.
    """
    if type(strict) is not bool:
        raise TypeError("strict must be a boolean")
    _read_json(raw)
    try:
        return model.model_validate_json(raw, strict=strict)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        types = {error["type"] for error in errors}
        if "pairmap_duplicate_key" in types:
            code = "pairmap_duplicate_key"
        elif "json_invalid" in types:
            code = "invalid_json"
        else:
            code = "validation_error"
    except (UnicodeError, RecursionError):
        code = "invalid_json"
    raise WireError(code)


def replay(
    model: type[BaseModel], lines: Iterable[bytes | str], *, strict: bool = True
) -> dict[str, Any]:
    """Check a model's schema and one JSON document per line. Keep 20 examples."""
    if isinstance(lines, (bytes, str)):
        raise TypeError("pass an iterable of lines, such as a file or a list")
    if type(strict) is not bool:
        raise TypeError("strict must be a boolean")
    issues = audit(model.model_json_schema(mode="validation"))
    counts: Counter[str] = Counter()
    failures: list[dict[str, int | str]] = []
    total = 0
    for total, raw in enumerate(lines, start=1):
        try:
            parse_wire(model, raw, strict=strict)
        except WireError as error:
            counts[error.code] += 1
            if len(failures) < 20:
                failures.append({"line": total, "code": error.code})
    if total == 0:
        raise WireError("empty_input")
    return {
        "ok": not counts and not issues,
        "schema_issues": issues,
        "strict": strict,
        "total": total,
        "accepted": total - counts.total(),
        "rejected": counts.total(),
        "counts": dict(sorted(counts.items())),
        "failures": failures,
    }
