"""The sleep reports a ZLEEP AI, SLEEPONE AI or SE SLEEP product stores.

One text property carries them. The app asks for the number of reports, then for
a report's size and its parts by offset; an empty part ends it. The joined text
is one JSON object. Its times are Unix seconds and its durations seconds.

SLEEPONE AI and SE SLEEP can also delete a side's reports. That request is left
out on purpose: Home Assistant only reads.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from .json_record import compact_json

MAX_SIZE: Final = 0x100000
# A device puts a part into its reply without escaping it.
_PART: Final = ',"data":"'
_IN_BED: Final = re.compile(r'"inbedTime":\s*"?(\d+)(?=\D)')


class Ask(StrEnum):
    COUNT = "count"
    SIZE = "size"
    DATA = "data"


@dataclass(frozen=True, slots=True)
class Request:
    """One read. ``number`` runs from 1 to the count, ``bed`` is 0 for left."""

    ask: Ask
    bed: int
    number: int | None = None
    offset: int | None = None
    # SLEEPONE AI and SE SLEEP repeat the size with a report's first part.
    size: int | None = None

    def encode(self) -> str:
        fields = {
            "cmd": self.ask.value, "bed": self.bed, "rpt": self.number,
            "offset": self.offset, "size": self.size,
        }
        return compact_json({k: v for k, v in fields.items() if v is not None}).decode()

    def answered_by(self, reply: Reply) -> bool:
        return (
            reply.ask == self.ask
            and reply.bed in (None, self.bed)
            and reply.number in (None, self.number)
            and reply.offset == self.offset
        )


@dataclass(frozen=True, slots=True)
class Reply:
    ask: str
    bed: int | None
    number: int | None
    offset: int | None
    # The count or the size.
    amount: int | None
    part: str = field(default="", repr=False)


def number(value: object) -> int | None:
    """A whole number, which a device may send as text; None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return int(float(value))
    except (ValueError, OverflowError):
        return None


def parse_reply(text: str) -> Reply | None:
    """Read one reply; None when it is no report message."""
    part = None
    try:
        message = json.loads(text)
    except ValueError:
        head, mark, part = text.partition(_PART)
        if not mark or not part.endswith('"}'):
            return None
        part = part[:-2]
        try:
            message = json.loads(head + "}")
        except ValueError:
            return None
    if not isinstance(message, dict):
        return None
    ask = message.get("cmd")
    if ask not in Ask:
        return None
    if part is None:
        part = message.get("data") if ask == Ask.DATA else ""
    if not isinstance(part, str):
        return None
    return Reply(
        ask, number(message.get("bed")), number(message.get("rpt")),
        number(message.get("offset")) if ask == Ask.DATA else None,
        number(message.get(ask)) if ask != Ask.DATA else None, part,
    )


def in_bed_time(text: str) -> int | None:
    """When a report's night began, once its text has come that far."""
    found = _IN_BED.search(text)
    return None if found is None else int(found[1])


def parse_report(text: str, bed: int, size: int, *, strict: bool) -> Mapping[str, Any] | None:
    """Read a joined report; None when it is cut off or holds no night.

    ZLEEP AI is ``strict``: it refuses one of another length, without an end or
    for another side. The other apps show what there is, and write the side they
    asked for over the report's own.
    """
    if strict and len(text) != size:
        return None
    try:
        report = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(report, dict):
        return None
    start, end = number(report.get("inbedTime")), number(report.get("outbedTime"))
    if not start or start < 0:
        return None
    if strict and (
        end is None or end < start
        or any(key in report and number(report[key]) != bed for key in ("bed", "type"))
    ):
        return None
    return report
