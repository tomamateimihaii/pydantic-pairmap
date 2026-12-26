"""Structural preflight for one generated schema, not a full provider validator."""

from collections.abc import Iterator
from typing import Any
from urllib.parse import unquote

_Node = dict[str, Any] | bool
_HINTS = {
    "root_not_object": "Wrap the result in a model with an object root.",
    "dynamic_map": "Use PairMap[T] for dynamic keys and give T a concrete type.",
    "pattern_properties": "Use PairMap[T] and validate key patterns after parsing.",
    "open_object": "Close fixed models with extra='forbid' or use PairMap[T] for arbitrary keys.",
    "optional_properties": "Require every field. For absent values use a nullable type without a default.",
    "untyped_value": "Replace Any or an unconstrained value with a concrete type.",
    "unresolved_ref": "Use a local JSON Pointer to a schema in this document.",
}
_GROUPS = ("$defs", "definitions", "properties", "patternProperties", "dependentSchemas")
_BRANCHES = ("allOf", "anyOf", "oneOf", "prefixItems")
_SINGLE = ("items", "contains", "not", "if", "then", "else", "propertyNames")
_SHAPE = {
    "type",
    "enum",
    "const",
    "$ref",
    "additionalProperties",
    "properties",
    "patternProperties",
    *_BRANCHES,
    *_SINGLE,
}


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _local(root: dict[str, Any], ref: Any) -> tuple[str, _Node] | None:
    """Only follow same-document fragments. Retain the target's physical pointer."""
    if not isinstance(ref, str) or not ref.startswith("#"):
        return None
    try:
        pointer = unquote(ref[1:], errors="strict")
    except UnicodeDecodeError:
        return None
    if pointer == "":
        return "", root
    if not pointer.startswith("/"):
        return None
    value: Any = root
    for part in pointer[1:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if _escape(key) != part:
            return None
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and key.isascii() and key.isdecimal():
            if len(key) > len(str(len(value))) or (len(key) > 1 and key[0] == "0"):
                return None
            index = int(key)
            if index >= len(value):
                return None
            value = value[index]
        else:
            return None
    return (pointer, value) if isinstance(value, (dict, bool)) else None


def _object_root(schema: dict[str, Any]) -> bool:
    node: _Node = schema
    seen = {""}
    while isinstance(node, dict):
        if "type" in node:
            return node["type"] in ("object", ["object"])
        target = _local(schema, node.get("$ref"))
        if target is None or target[0] in seen:
            break
        seen.add(target[0])
        node = target[1]
    return False


def _children(path: str, node: dict[str, Any]) -> Iterator[tuple[str, _Node]]:
    # Examples, default objects, enums and other annotation values are data.
    for keyword in _GROUPS:
        group = node.get(keyword)
        if isinstance(group, dict):
            for name, child in group.items():
                if isinstance(child, (dict, bool)):
                    yield f"{path}/{keyword}/{_escape(name)}", child
    for keyword in (*_BRANCHES, *_SINGLE, "additionalProperties"):
        value = node.get(keyword)
        prefix = f"{path}/{keyword}"
        if isinstance(value, list):
            for index, child in enumerate(value):
                if isinstance(child, (dict, bool)):
                    yield f"{prefix}/{index}", child
        elif isinstance(value, dict) or (keyword != "additionalProperties" and value is True):
            yield prefix, value


def _issues(node: dict[str, Any]) -> Iterator[str]:
    kind = node.get("type")
    types = kind if isinstance(kind, list) else [kind]
    if "array" in types and "items" not in node and "prefixItems" not in node:
        yield "untyped_value"
    if "patternProperties" in node:
        yield "pattern_properties"
    if "object" not in types and node.keys().isdisjoint(
        {"properties", "patternProperties", "additionalProperties"}
    ):
        return
    extra = node.get("additionalProperties", True)
    if isinstance(extra, dict):
        yield "dynamic_map"
    elif extra is not False:
        yield "open_object"
    else:
        properties = node.get("properties", {})
        required = node.get("required", [])
        if isinstance(properties, dict) and properties:
            names = (
                {key for key in required if isinstance(key, str)}
                if isinstance(required, list)
                else set()
            )
            if not properties.keys() <= names:
                yield "optional_properties"


def audit(schema: dict[str, Any]) -> list[dict[str, str]]:
    """Find object-shape issues once per schema location, without resolving remote refs.

    Pointers identify schema nodes in the input document, with "" for the root.
    A clean result does not guarantee API acceptance or validate instance values.
    """
    if not isinstance(schema, dict):
        raise TypeError("schema must be a JSON object")
    issues: list[tuple[str, str]] = []
    if not _object_root(schema):
        issues.append(("", "root_not_object"))
    visited: set[str] = set()
    pending: list[tuple[str, _Node]] = [("", schema)]
    while pending:
        path, node = pending.pop()
        if path in visited:
            continue
        visited.add(path)
        if node is False:
            continue
        if node is True or _SHAPE.isdisjoint(node):
            if path:
                issues.append((path, "untyped_value"))
        if isinstance(node, dict):
            issues.extend((path, code) for code in _issues(node))
            pending.extend(_children(path, node))
            if "$ref" in node:
                target = _local(schema, node["$ref"])
                if target is None:
                    issues.append((path, "unresolved_ref"))
                else:
                    pending.append(target)
    return [{"pointer": path, "code": code, "hint": _HINTS[code]} for path, code in sorted(issues)]
