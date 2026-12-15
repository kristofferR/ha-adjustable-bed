"""Ordinary Bryte Balance consumer admission and session selection."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final


def short(value: str) -> str:
    return f"0000{value}-0000-1000-8000-00805f9b34fb"


@dataclass(frozen=True, slots=True)
class Route:
    service: str
    writer: str
    response: str
    broadcast: str
    info: str
    reads: tuple[str, ...]


V3: Final = Route(
    short("1234"),
    short("0002"),
    short("0001"),
    short("0003"),
    short("180a"),
    tuple(short(key) for key in ("2a24", "2a25", "2a29", "2a26", "2a28")),
)
V4: Final = Route(
    short("681e"),
    "4d7c694a-8068-4f46-9469-b623559a3e98",
    "c110e1db-ef2a-45ce-ab5c-de73552ebc21",
    "27ddd266-7539-42de-b6ac-e0264f0cfadc",
    "6a0b94d0-0676-459e-8e63-619bdf56b67a",
    (
        "e62856c0-3633-427a-9071-8f7689334267",
        "19cf6a2e-f2cc-4254-80f4-7148789e513e",
        "",
        "85249068-b12f-4db7-a4ca-629ae8aa237d",
        "bd98b491-e20b-4f53-9b90-dc3093676d7e",
    ),
)
MODELS: Final = ("S1", "S2", "S4", "S5")
LICENSES: Final = (2, 4, 6)
PREVIEW_DELAY: Final = 0.5
SAVE_DELAY: Final = 2
CONFIRM_TIMEOUT: Final = 30
RESPONSE_TIMEOUT: Final = 40
TIMELINE_TIMEOUT: Final = 120


@dataclass(frozen=True, slots=True)
class Identity:
    model: str
    serial: str
    license_id: int


def advertised(data: Mapping[str, bytes]) -> Identity | None:
    raw = next((value for key, value in data.items() if key.lower() == V4.service), b"")
    if len(raw) < 15 or raw[14] not in LICENSES:
        return None
    model = raw[3:5].decode("ascii", errors="replace")
    if model not in MODELS:
        return None
    return Identity(model, raw[5:13].hex().lstrip("0") or "0", raw[14])


def version(text: str) -> tuple[int, ...]:
    number = text.partition(" (")[0]
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", number):
        raise ValueError
    parts = tuple(map(int, number.split(".")))
    if max(parts) > 2147483647:
        raise ValueError
    return parts + (0,) * (3 - len(parts))


def validation_ids(firmware: tuple[int, ...]) -> tuple[int, ...]:
    if firmware < (0, 9):
        raise ValueError
    return (6, 10) if firmware >= (1, 0, 20) else (6,)


def environment(settings: Mapping[int, bytes]) -> tuple[str, bool]:
    value = settings.get(6, b"").decode("latin1")
    if value not in ("prod", "qa", "dev"):
        raise ValueError
    return value, settings.get(10, b"").lower() == b"yes"
