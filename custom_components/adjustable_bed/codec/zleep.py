"""ZLEEP AI, SLEEPONE AI and SE SLEEP messages, link handshake and advertisement record.

The app and the device exchange compact JSON messages that end in CR LF. ZLEEP AI
opens the link with a six-byte XOR handshake; SLEEPONE AI and SE SLEEP only
answer one. Every value is a property: a service number
(``siid``) and a property number (``piid``). The Sino codec addresses the same
kind of property, but its messages carry no device id, order their fields
differently, number the properties of a read and have no action message, so its
bytes differ from this app's.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, NamedTuple

from .json_record import compact_json

SERVICE: Final = "0000ffb1-0000-1000-8000-00805f9b34fb"
IO: Final = "0000ff0a-0000-1000-8000-00805f9b34fb"
ALTERNATE_SERVICE: Final = "00010203-0405-0607-0809-0a0b0c0d0808"
ALTERNATE_IO: Final = "00010203-0405-0607-0809-0a0b0c0d080a"
ROLES: Final = {SERVICE: IO, ALTERNATE_SERVICE: ALTERNATE_IO}
# The advertisement's service data, and the app's only scan filter.
ADVERTISEMENT: Final = "0000fec5-0000-1000-8000-00805f9b34fb"
# A manufacturer record may name the device's address too, and then comes first.
COMPANY: Final = 0xAA55
_COMPANY_LENGTHS: Final = (9, 10, 14)

_CHALLENGE: Final = 0x81
_RESULT: Final = 0x83
_MAX_BYTES: Final = 0x10000
_MAX_DEPTH: Final = 64
FRAGMENT_TIMEOUT: Final = 5.0

type Value = bool | int | str


class Property(NamedTuple):
    """One property address."""

    siid: int
    piid: int


def _message(method: str, **fields: object) -> bytes:
    return compact_json({"method": method, "clientToken": "", **fields}) + b"\r\n"


def control(target: Property, value: Value) -> bytes:
    """Write one property. A device used over Bluetooth alone has an empty ``did``."""
    item = {"did": "", "siid": target.siid, "value": value, "piid": target.piid}
    return _message("control", params=[item])


def action(siid: int, aiid: int) -> bytes:
    """Run one device action."""
    return _message("action", actionId="dev_action", params={"did": "", "siid": siid, "aiid": aiid})


def query(properties: Iterable[Property]) -> bytes:
    """Read properties. Unlike a write, a read names them as text."""
    return _message(
        "get_status",
        params=[{"siid": str(item.siid), "piid": str(item.piid)} for item in properties],
    )


def hello(address: bytes) -> bytes:
    """Open the handshake with the address the device advertises."""
    return b"\x80" + address


def answer(address: bytes, challenge: bytes) -> bytes:
    """Answer the device's challenge with its address under a rolling mask."""
    seed = challenge[1:]
    if len(seed) != 6:
        return b"\x82" + address
    mask = [seed[0] ^ seed[5], seed[1] ^ seed[0] ^ seed[5]]
    mask.extend(seed[index] ^ seed[index - 1] for index in range(2, 6))
    return b"\x82" + bytes(byte ^ key for byte, key in zip(address, mask, strict=True))


def is_challenge(data: bytes) -> bool:
    return data[:1] == bytes((_CHALLENGE,))


def handshake_result(data: bytes) -> bool | None:
    """Whether the device accepted the answer; None for any other notification."""
    if data[:1] != bytes((_RESULT,)):
        return None
    return data[1:2] == b"\x01"


@dataclass(frozen=True, slots=True)
class Alarm:
    """One stored alarm: five bytes in lower-case hex.

    ``days`` has bit 0 for Sunday to bit 6 for Saturday. A one-time alarm sets
    only the bit of the day it rings on.
    """

    enabled: bool
    repeat: bool
    days: int
    hour: int
    minute: int
    action: int

    def encode(self) -> str:
        return bytes((
            2 if self.enabled else 0, 0x80 * self.repeat | self.days,
            self.hour, self.minute, self.action,
        )).hex()

    @classmethod
    def parse(cls, text: str) -> Alarm | None:
        """Read a reported alarm; None when the slot holds none."""
        try:
            data = bytes.fromhex(text)
        except ValueError:
            return None
        if len(data) != 5 or not data[1] & 0x7F or data[2] > 23 or data[3] > 59:
            return None
        return cls(data[0] == 2, bool(data[1] & 0x80), data[1] & 0x7F, *data[2:])


class Report(NamedTuple):
    """One reported property value, before its product's type and range apply."""

    target: Property
    value: object


class Replies:
    """Split the notification stream into JSON messages by their brackets.

    Bytes before an opening brace are skipped. An overlong, too deep or
    unbalanced message is dropped, and an unfinished one after five seconds.
    """

    def __init__(self) -> None:
        self._last = 0.0
        self._reset()

    def _reset(self) -> None:
        self._buffer = bytearray()
        self._closers = bytearray()
        self._quoted = self._escaped = False

    @property
    def pending(self) -> bool:
        """Whether a message is still incomplete."""
        return bool(self._buffer)

    def feed(self, data: bytes, now: float) -> list[tuple[bytes, dict[str, Any]]]:
        if self._buffer and now - self._last >= FRAGMENT_TIMEOUT:
            self._reset()
        self._last = now
        messages = []
        for byte in data:
            if not self._buffer and byte != 0x7B:
                continue
            self._buffer.append(byte)
            if len(self._buffer) > _MAX_BYTES or not self._track(byte):
                self._reset()
                break
            if not self._closers:
                raw = bytes(self._buffer)
                self._reset()
                try:
                    message = json.loads(raw)
                except ValueError:
                    continue
                messages.append((raw, message))
        return messages

    def _track(self, byte: int) -> bool:
        """Follow strings and brackets; False when the message is malformed."""
        if self._quoted:
            if self._escaped:
                self._escaped = False
            elif byte == 0x5C:
                self._escaped = True
            elif byte == 0x22:
                self._quoted = False
        elif byte == 0x22:
            self._quoted = True
        elif byte in b"{[":
            self._closers.append(byte + 2)
            return len(self._closers) <= _MAX_DEPTH
        elif byte in b"}]":
            return self._closers.pop() == byte
        return True


def whole_message(data: bytes) -> tuple[bytes, dict[str, Any]] | None:
    """Read a notification that holds one whole message, or return None.

    SLEEPONE AI mends a comma left before the closing brackets.
    """
    raw = data.strip()
    for text in (raw, raw.replace(b",]}", b"]}")):
        try:
            message = json.loads(text)
        except ValueError:
            continue
        return (raw, message) if isinstance(message, dict) else None
    return None


def addressed(message: Mapping[str, Any]) -> list[Property]:
    """Every property a message names, whether or not it reports a value."""
    params = message.get("params")
    found = []
    for item in params if isinstance(params, list) else [params]:
        if isinstance(item, dict):
            siid, piid = _integer(item.get("siid")), _integer(item.get("piid"))
            if siid is not None and piid is not None:
                found.append(Property(siid, piid))
    return found


def is_answer(message: Mapping[str, Any]) -> bool:
    """Whether a message answers a read, as opposed to a write or an action."""
    method = str(message.get("method"))
    return "reply" in method and method not in ("control_reply", "action_reply")


def firmware_revision(text: str) -> int | None:
    """The number after an R, or else the largest number in a firmware version."""
    if (named := re.search(r"[rR]\s*(\d+)", text)) is not None:
        return int(named[1])
    return max(map(int, re.findall(r"\d+", text)), default=None)


def reports(message: Mapping[str, Any]) -> list[Report]:
    """The property values one message reports.

    Any message with parameters updates the app's state, except the
    acknowledgements of its own writes and actions.
    """
    params = message.get("params")
    if message.get("method") in ("control_reply", "action_reply") or not isinstance(params, list):
        return []
    found = []
    for item in params:
        if not isinstance(item, dict) or "value" not in item:
            continue
        code = _integer(item.get("code", 0))
        siid, piid = _integer(item.get("siid")), _integer(item.get("piid"))
        if siid is not None and piid is not None and (code is None or code >= 0):
            found.append(Report(Property(siid, piid), item["value"]))
    return found


def _integer(value: object) -> int | None:
    try:
        return int(str(value))
    except ValueError:
        return None


def convert(value: object, kind: type[Value], low: int | None, high: int | None) -> Value | None:
    """Apply a property's type, then the range the app clamps reports to."""
    text = str(value)
    if kind is str:
        return text
    if kind is bool:
        return {"1": True, "0": False, "true": True, "false": False}.get(text.lower())
    number = _integer(text)
    if number is None:
        return None
    if low is not None:
        number = max(low, number)
    return number if high is None else min(high, number)


@dataclass(frozen=True, slots=True)
class Advertised:
    """What a device's service data says about it."""

    # Eight digits that name the product.
    program: str
    address: bytes
    # A secondary module reads one property per message.
    main: bool


def advertised(
    service_data: Mapping[str, bytes] | None, manufacturer_data: Mapping[int, bytes] | None = None
) -> Advertised | None:
    """Read the FEC5 service data; None when it has another layout."""
    data = next(
        (value for uuid, value in (service_data or {}).items() if uuid.lower() == ADVERTISEMENT),
        b"",
    )
    if len(data) != 22 or data[0] not in (1, 3):
        return None
    program = data[12:16].hex()
    record = (manufacturer_data or {}).get(COMPANY, b"")
    if len(record) in _COMPANY_LENGTHS:
        return Advertised(program, bytes(record[2:8]), True)
    main = data[0] == 1 or data[2:6] != b"\xff" * 4
    return Advertised(program, bytes(data[6:12]), main)
