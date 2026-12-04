"""Ordinary Sealy Smart Life China JSON records."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final, Literal

from . import sleep_assist_pro
from .json_record import compact_json

STOP: Final = "AA050805010000000200f7XX"
MASSAGE_OFF: Final = "AA040805010000000200f7XX"
STATUS: Final = "AA00030002XXXX"
DemoHeight = Literal["low", "medium", "high"]
DEMO_ENDINGS: Final[dict[DemoHeight, str]] = {"low": "22", "medium": "2C", "high": "3A"}


def key(word: int, receiver: str, epoch_seconds: int) -> bytes:
    """Encode an ordinary remote key using the byte-identical P5 builder."""
    return sleep_assist_pro.key("p5", word, receiver, epoch_seconds=epoch_seconds)


def literal(command: str, receiver: str) -> bytes:
    """Preserve the app's mixed-case STOP and massage-off literals."""
    return compact_json({"cmd": command, "id": receiver, "ts": 0, "type": 12})


def status(receiver: str) -> bytes:
    """Encode the separate polling record, which carries no timestamp."""
    return compact_json({"id": receiver, "cmd": STATUS, "type": 12})


def demo(height: DemoHeight, receiver: str, epoch_seconds: int) -> bytes:
    """Encode the local anti-snore demo for the app's chosen lift height."""
    command = f"AA020B080100000078010F5A{DEMO_ENDINGS[height]}xxxx"
    return compact_json({"cmd": command, "id": receiver, "ts": epoch_seconds, "type": 12})


@dataclass(frozen=True, slots=True)
class Feedback:
    light: bool
    head_level: int
    foot_level: int
    timer_minutes: int
    mode: int


def feedback(data: bytes) -> Feedback | None:
    """Decode a complete FF02 callback from either ordinary layout."""
    try:
        message = json.loads(data)
        if (
            not isinstance(message, dict)
            or "id" not in message
            or message.get("type") not in (12, "12")
            or "data" in message
            or not isinstance(text := message.get("data_hex"), str)
        ):
            return None
        frame = bytes.fromhex(text.replace(" ", ""))
    except ValueError, UnicodeError:
        return None
    if not frame or not 25 < frame[0] < 128:
        return None
    head = 12 if frame[0] == 46 else 19
    timer = head + 2
    if len(frame) < timer + 4:
        return None
    ticks = int.from_bytes(frame[timer : timer + 4], "little", signed=True)
    signed = memoryview(frame).cast("b")
    minutes = abs(ticks) // 6000
    return Feedback(
        frame[11] == 1,
        signed[head],
        signed[head + 1],
        -minutes if ticks < 0 else minutes,
        signed[-3],
    )
