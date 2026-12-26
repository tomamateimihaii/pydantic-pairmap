"""Give Pydantic dictionary fields an array representation for structured outputs."""

from collections.abc import Mapping
from typing import Annotated, Any, TypeAlias, TypeVar

from pydantic import GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import PydanticCustomError, PydanticSerializationError
from pydantic_core import core_schema as cs

_V = TypeVar("_V")


def _entries(value: Any) -> Any:
    if isinstance(value, Mapping):
        return [{"key": k, "value": v} for k, v in value.items()]
    return value


def _check_key(value: Any) -> str:
    # A caller's strict=False must not coerce two different keys to one.
    if not isinstance(value, str):
        raise PydanticCustomError("string_type", "PairMap keys must be strings")
    return value


def _collect(entries: list[dict[str, Any]]) -> dict[str, Any]:
    result = {}
    for i, entry in enumerate(entries):
        key = entry["key"]
        if key in result:
            raise PydanticCustomError(
                "pairmap_duplicate_key",
                "Entry {index} repeats an earlier key (zero-based index)",
                {"index": i},
            )
        result[key] = entry["value"]
    return result


def _dump(value: Any, handler: cs.SerializerFunctionWrapHandler, info: cs.SerializationInfo) -> Any:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise PydanticSerializationError("PairMap requires a dictionary with string keys")
    data = handler(value)
    return _entries(data) if info.mode == "json" else data


class _Pairs:
    def __get_pydantic_core_schema__(
        self, source: Any, handler: GetCoreSchemaHandler
    ) -> cs.CoreSchema:
        native = handler(source)
        if native["type"] != "dict":
            raise TypeError("PairMap requires a dictionary schema")
        value = native["values_schema"]
        key = cs.no_info_before_validator_function(
            _check_key,
            cs.str_schema(strict=True, strip_whitespace=False, to_lower=False, to_upper=False),
        )
        item = cs.typed_dict_schema(
            {
                "key": cs.typed_dict_field(key, required=True),
                "value": cs.typed_dict_field(value, required=True),
            },
            extra_behavior="forbid",
        )
        pairs = cs.list_schema(
            item,
            strict=True,
            min_length=native.get("min_length"),
            max_length=native.get("max_length"),
        )
        parse = cs.no_info_after_validator_function(_collect, pairs)
        return cs.json_or_python_schema(
            json_schema=parse,
            python_schema=cs.no_info_before_validator_function(_entries, parse),
            serialization=cs.wrap_serializer_function_ser_schema(
                _dump, info_arg=True, schema=native
            ),
        )

    def __get_pydantic_json_schema__(
        self, schema: cs.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        # In both schema modes, describe the list rather than the Python dict.
        assert schema["type"] == "json-or-python"
        result = handler(schema["json_schema"])
        # Early Pydantic 2.11 releases enforced extra_behavior for typed
        # dictionaries but omitted it from the generated JSON Schema.
        result["items"]["additionalProperties"] = False
        return result


PairMap: TypeAlias = Annotated[dict[str, _V], _Pairs()]
