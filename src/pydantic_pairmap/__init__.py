"""Type-safe dictionary fields for closed structured output schemas."""

from .audit import audit
from .fields import PairMap
from .replay import WireError, parse_wire, replay

__all__ = ["PairMap", "WireError", "audit", "parse_wire", "replay"]
