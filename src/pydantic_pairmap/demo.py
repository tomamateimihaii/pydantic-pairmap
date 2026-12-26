"""A synthetic inventory with identifiers that are unknown at schema generation."""

from pydantic import BaseModel, Field

from .fields import PairMap


class Original(BaseModel, extra="forbid"):
    counts: dict[str, int]


class Inventory(BaseModel, extra="forbid"):
    counts: PairMap[int] = Field(description="Stock per SKU. Include each SKU once.")


GOOD = '{"counts":[{"key":"mug-blue","value":2},{"key":"tea-pot","value":7}]}'
DUPLICATE = '{"counts":[{"key":"mug-blue","value":2},{"key":"mug-blue","value":7}]}'
REPEATED_MEMBER = '{"counts":[{"key":"tea-pot","value":2,"value":7}]}'
INVALID_TYPE = '{"counts":[{"key":"mug-blue","value":"many"}]}'
