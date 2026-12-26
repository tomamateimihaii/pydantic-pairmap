"""Exercise both OpenAI SDK parsers with synthetic replies and no network calls."""

import json

import httpx2
from openai import OpenAI, pydantic_function_tool
from pydantic import BaseModel

from pydantic_pairmap import PairMap


class Stock(BaseModel, extra="forbid"):
    counts: PairMap[int]


class Shipment(BaseModel, extra="forbid"):
    units: int
    depot: str


class PlanRestock(BaseModel, extra="forbid"):
    shipments: PairMap[Shipment]


STOCK = {"counts": [{"key": "mug-blue", "value": 2}, {"key": "tea-pot", "value": 7}]}
RESTOCK = {"shipments": [{"key": "mug-blue", "value": {"units": 3, "depot": "West"}}]}


def check_schema(schema, field):
    """Check the schema the SDK actually sent, including local model references."""

    def resolve(node):
        if "$ref" in node:
            return schema["$defs"][node["$ref"].removeprefix("#/$defs/")]
        return node

    assert schema["additionalProperties"] is False
    assert schema["required"] == [field]
    array = resolve(schema["properties"][field])
    assert array["type"] == "array"
    pair = resolve(array["items"])
    assert pair["type"] == "object" and pair["additionalProperties"] is False
    assert set(pair["required"]) == {"key", "value"}
    assert pair["properties"]["key"]["type"] == "string"
    return resolve(pair["properties"]["value"])


def reply(request: httpx2.Request) -> httpx2.Response:
    body = json.loads(request.content)
    if request.url.path == "/v1/responses":
        fmt = body["text"]["format"]
        assert fmt["type"] == "json_schema" and fmt["strict"] is True
        assert check_schema(fmt["schema"], "counts")["type"] == "integer"
        text = {"type": "output_text", "annotations": [], "text": json.dumps(STOCK)}
        message = {
            "id": "msg_demo",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [text],
        }
        return httpx2.Response(
            200,
            json={
                "id": "resp_demo",
                "object": "response",
                "model": body["model"],
                "created_at": 1700000000,
                "status": "completed",
                "output": [message],
                "parallel_tool_calls": False,
                "tools": [],
                "tool_choice": "auto",
            },
        )

    assert request.url.path == "/v1/chat/completions"
    function = body["tools"][0]["function"]
    assert function["name"] == "PlanRestock" and function["strict"] is True
    shipment = check_schema(function["parameters"], "shipments")
    assert shipment["additionalProperties"] is False
    assert set(shipment["required"]) == {"units", "depot"}
    call = {
        "id": "call_demo",
        "type": "function",
        "function": {"name": "PlanRestock", "arguments": json.dumps(RESTOCK)},
    }
    message = {"role": "assistant", "content": None, "tool_calls": [call]}
    return httpx2.Response(
        200,
        json={
            "id": "chatcmpl-demo",
            "object": "chat.completion",
            "model": body["model"],
            "created": 1700000000,
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": message}],
        },
    )


def main():
    with OpenAI(
        api_key="offline-example",
        base_url="https://example.invalid/v1",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(reply), trust_env=False),
    ) as client:
        response = client.responses.parse(
            model="offline-demo",
            input="Count stock by SKU. There are 2 mug-blue and 7 tea-pot.",
            text_format=Stock,
        )
        stock = response.output_parsed
        assert isinstance(stock, Stock)
        assert stock.counts == {"mug-blue": 2, "tea-pot": 7}
        assert stock.model_dump(mode="json") == STOCK
        print("Responses parsed stock", stock.counts)

        prompt = f"Stock is {stock.counts}. Plan shipments from West to reach 5 of each SKU."
        completion = client.chat.completions.parse(
            model="offline-demo",
            messages=[{"role": "user", "content": prompt}],
            tools=[pydantic_function_tool(PlanRestock)],
        )
        calls = completion.choices[0].message.tool_calls
        assert calls and len(calls) == 1 and calls[0].type == "function"
        plan = calls[0].function.parsed_arguments
        assert isinstance(plan, PlanRestock)
        assert plan.shipments == {"mug-blue": Shipment(units=3, depot="West")}
        assert plan.model_dump(mode="json") == RESTOCK
        print("Chat Completions parsed tool arguments", plan.shipments)


if __name__ == "__main__":
    main()
