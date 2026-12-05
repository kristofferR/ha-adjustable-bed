"""Compact JSON property frames for Sino bed frames and mattresses."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import NamedTuple

type PropertyValue = str | int | float
type Property = tuple[int, int] | tuple[int, int, PropertyValue]


def frame(method: str, properties: Sequence[Property]) -> bytes:
    params = [dict(zip(("siid", "piid", "value"), item, strict=False)) for item in properties]
    message = {"method": method, "clientToken": "", "params": params}
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode() + b"\r\n"


def control(service: int, property_id: int, value: PropertyValue) -> bytes:
    return frame("control", ((service, property_id, value),))


def query(*properties: tuple[int, int]) -> bytes:
    return frame("get_status", properties)


class Reply(NamedTuple):
    service: int
    property_id: int
    value: PropertyValue
    method: str
    has_value: bool = True


class Replies:
    """Reassemble CRLF records and adjacent JSON objects on a live connection."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._decoder = json.JSONDecoder()
        self._last_frame = 0.0

    def feed(self, data: bytes, now: float) -> tuple[Reply, ...]:
        if now - self._last_frame >= 5 or len(self._buffer) + len(data) > 8192:
            self._buffer.clear()
        self._last_frame = now
        self._buffer.extend(data)
        messages = []
        while self._buffer:
            # Convert only complete UTF-8 prefixes, retaining any fragmented tail.
            text = self._buffer.decode("utf-8", errors="surrogateescape")
            start = len(text) - len(text.lstrip())
            try:
                message, end = self._decoder.raw_decode(text, start)
            except ValueError:
                if (separator := self._buffer.find(b"\r\n")) < 0:
                    break
                del self._buffer[:separator + 2]
                continue
            del self._buffer[:len(text[:end].encode("utf-8", errors="surrogateescape"))]
            if isinstance(message, dict):
                messages.extend(self._properties(message))
        return tuple(messages)

    @staticmethod
    def _properties(message: dict[str, object]) -> tuple[Reply, ...]:
        params = message.get("params")
        if not isinstance(params, list):
            return ()
        method = message.get("method", "")
        results = []
        for item in params:
            if not isinstance(item, dict) or item.get("code", 0) not in (0, "0"):
                continue
            service, number = item.get("siid"), item.get("piid")
            value = item.get("value", item.get("code", 0))
            if isinstance(value, bool):
                value = int(value)
            if isinstance(value, float) and not math.isfinite(value):
                continue
            if isinstance(service, int) and isinstance(number, int) and isinstance(value, (int, float, str)):
                results.append(Reply(service, number, value, method if isinstance(method, str) else "", "value" in item))
        return tuple(results)
