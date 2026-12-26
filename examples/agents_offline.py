"""Exercise an OpenAI Agents SDK tool directly, without a model or network."""

import asyncio
import json

from agents import ModelBehaviorError, function_tool, set_tracing_disabled
from agents.tool_context import ToolContext

from pydantic_pairmap import PairMap


async def main():
    set_tracing_disabled(True)
    calls = []

    # Surface validation errors to the caller instead of generating a tool reply.
    @function_tool(failure_error_function=None)
    def total_units(counts: PairMap[int]) -> int:
        """Sum the inventory counts by SKU."""
        calls.append(counts)
        return sum(counts.values())

    schema = total_units.params_json_schema
    assert total_units.strict_json_schema
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["counts"]
    field = schema["properties"]["counts"]
    assert field["type"] == "array"
    item = field["items"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == {"key", "value"}
    assert item["properties"]["key"]["type"] == "string"
    assert item["properties"]["value"]["type"] == "integer"

    async def invoke(call_id, entries):
        raw = json.dumps({"counts": entries})
        ctx = ToolContext(
            context=None,
            tool_name=total_units.name,
            tool_call_id=call_id,
            tool_arguments=raw,
        )
        return await total_units.on_invoke_tool(ctx, raw)

    entries = [{"key": "mug-blue", "value": 2}, {"key": "tea-pot", "value": 7}]
    total = await invoke("call_valid", entries)
    assert total == 9
    assert calls == [{"mug-blue": 2, "tea-pot": 7}]
    assert type(calls[0]) is dict
    print("Tool received", calls[0], "and returned", total)

    try:
        await invoke("call_duplicate", [*entries, {"key": "mug-blue", "value": 5}])
    except ModelBehaviorError:
        assert len(calls) == 1
        print("Duplicate key rejected before tool execution")
    else:
        raise AssertionError("Expected the SDK to reject the duplicate key")


if __name__ == "__main__":
    asyncio.run(main())
