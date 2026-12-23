"""Mianchong Sleep (Ogawa) frames for its bed base and its air mattress.

``7E AA AA 01 01 command payload sum 7E``. The sum is the low byte of every byte
from the first ``AA`` to the end of the payload. In the payload and the sum, ``7E``
is sent as ``5E 7D`` and ``5E`` as ``5E 5D``. Replies use the same frame, with the
product model in place of ``01 01``. One notification carries one whole frame.

Both products use commands 20 and 21, with different payloads.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Final

SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fff2-0000-1000-8000-00805f9b34fb"

CLOCK: Final = 0x00
PAIR: Final = 0x01
HEARTBEAT: Final = 0x02
CONTROL: Final = 0x20
ALARM_SAVE: Final = 0x21
MATTRESS_STATUS: Final = 0x21
ALARM_READ: Final = 0x22
VITALS: Final = 0x14
# Stored nights: sleep and snoring, then heart and breathing rate.
SLEEP_START, SLEEP_DAY, SLEEP_TODAY = 0x10, 0x11, 0x13
RATES_START, RATES_DAY, RATES_TODAY = 0x15, 0x16, 0x18

# Replies with health readings or alarm times.
_PRIVATE: Final = frozenset({
    VITALS, SLEEP_START, SLEEP_DAY, SLEEP_TODAY, RATES_START, RATES_DAY, RATES_TODAY, ALARM_READ,
})

ALARM_SLOTS: Final = 5
ZONES: Final = 6
MINUTES: Final = 1440

_FLAG, _ESCAPE = 0x7E, 0x5E
_HEAD: Final = b"\xaa\xaa\x01\x01"


def _escape(data: bytes) -> bytes:
    return data.replace(b"\x5e", b"\x5e\x5d").replace(b"\x7e", b"\x5e\x7d")


def frame(command: int, payload: bytes = b"") -> bytes:
    body = _HEAD + bytes((command,)) + payload
    return b"\x7e" + body[:5] + _escape(payload + bytes((sum(body) & 0xFF,))) + b"\x7e"


@dataclass(frozen=True, slots=True)
class Message:
    command: int
    payload: bytes


def parse(data: bytes) -> Message | None:
    """Read one frame. A damaged one is dropped, as the app does."""
    if len(data) < 8 or data[0] != _FLAG or data[-1] != _FLAG:
        return None
    body = bytearray()
    escaped = iter(data[1:-1])
    for byte in escaped:
        if byte == _ESCAPE:
            byte = {0x7D: _FLAG, 0x5D: _ESCAPE}.get(next(escaped, -1), -1)
        if byte < 0:
            return None
        body.append(byte)
    if len(body) < 6 or sum(body[:-1]) & 0xFF != body[-1]:
        return None
    return Message(body[4], bytes(body[5:-1]))


def private(message: Message) -> bool:
    """Whether a reply holds health readings or alarm times."""
    return message.command in _PRIVATE


def clock(seconds: int) -> bytes:
    """Local time, as seconds from 1970."""
    return frame(CLOCK, (seconds & 0xFFFFFFFF).to_bytes(4, "little"))


def pair(code: str) -> bytes:
    """Introduce this controller by twelve characters, as the app does when it adds a bed."""
    return frame(PAIR, code.encode("ascii")[:12])


def version(payload: bytes) -> str | None:
    """The firmware version in a clock reply."""
    return payload.rstrip(b"\x00").decode("gbk", "ignore").strip() or None


# Bed base


@dataclass(frozen=True, slots=True)
class Settings:
    anti_snore: bool = False
    night_light: bool = False
    vibration: int = 0

    @classmethod
    def from_byte(cls, value: int) -> Settings:
        return cls(bool(value & 1), bool(value & 2), value >> 2 & 3)

    def __bytes__(self) -> bytes:
        return bytes((self.anti_snore | self.night_light << 1 | (self.vibration & 3) << 2,))


@dataclass(frozen=True, slots=True)
class BaseStatus:
    mode: int
    settings: Settings


SETTINGS: Final = 0x14


def operate(direction: int, operation: int, *, stop: bool = False) -> bytes:
    """Start an operation, or stop the motor it started."""
    return frame(CONTROL, bytes((direction, operation, stop, 0, 0)))


def configure(direction: int, settings: Settings) -> bytes:
    return frame(CONTROL, bytes((direction, SETTINGS)) + bytes(settings) + b"\x00\x00")


def base_status(payload: bytes) -> BaseStatus | None:
    """The answer to operation 00: the running mode and the settings."""
    if len(payload) < 4 or payload[1] != 0:
        return None
    return BaseStatus(payload[2], Settings.from_byte(payload[3]))


@dataclass(frozen=True, slots=True)
class Alarm:
    enabled: bool
    hour: int
    minute: int
    # Monday is 0.
    weekdays: tuple[int, ...]


def save_alarms(alarms: Iterable[Alarm]) -> bytes:
    """Replace the whole table. Alarms are numbered from 1 without gaps."""
    table = b"".join(
        bytes((
            alarm.hour, alarm.minute,
            alarm.enabled << 7 | sum(1 << (6 - day) for day in alarm.weekdays), slot,
        ))
        for slot, alarm in enumerate(alarms, 1)
    )
    if len(table) > 4 * ALARM_SLOTS:
        raise ValueError("The bed holds five alarms")
    return frame(ALARM_SAVE, table.ljust(4 * ALARM_SLOTS, b"\x00"))


def alarms(payload: bytes) -> list[Alarm] | None:
    if len(payload) < 4 * ALARM_SLOTS:
        return None
    rows = (payload[start : start + 4] for start in range(0, 4 * ALARM_SLOTS, 4))
    return [
        Alarm(
            bool(flags & 0x80),
            hour if hour < 24 else 0,
            minute if minute < 60 else 0,
            tuple(day for day in range(7) if flags & 1 << (6 - day)),
        )
        for hour, minute, flags, slot in rows
        if 1 <= slot <= ALARM_SLOTS
    ]


@dataclass(frozen=True, slots=True)
class Vitals:
    state: int
    heart_rate: int
    breathing_rate: int
    snoring: int


def vitals(payload: bytes) -> Vitals | None:
    return Vitals(*payload) if len(payload) == 4 else None


@dataclass(frozen=True, slots=True)
class Packet:
    """One part of a stored night. A day without parts ends the list."""

    count: int
    data: bytes
    # Only packets of the current day are known to carry their number.
    part: int | None = None


def day_packet(payload: bytes) -> Packet | None:
    return _packet(payload[1:2], payload[3:4], payload[5:])


def today_packet(payload: bytes) -> Packet | None:
    packet = _packet(payload[0:1], payload[2:3], payload[4:])
    return replace(packet, part=payload[1]) if packet and packet.count else packet


def _packet(count: bytes, length: bytes, data: bytes) -> Packet | None:
    if count == b"\x00":
        return Packet(0, b"")
    if not count or not length or len(data) < length[0]:
        return None
    return Packet(count[0], data[: length[0]])


def night(record: bytes) -> tuple[str, bytes, bytes] | None:
    """A date and two values for each minute of the day."""
    if len(record) != 11 + 2 * MINUTES:
        return None
    return record[:10].decode("ascii", "replace"), record[11 : 11 + MINUTES], record[-MINUTES:]


# Air mattress


@dataclass(frozen=True, slots=True)
class MattressState:
    """Everything a control frame sets. The app has no smaller command."""

    work: int
    firmness: int
    sleep_aid: int
    seconds: int
    zones: tuple[int, ...]

    def __bytes__(self) -> bytes:
        return (
            bytes((self.work, self.firmness, self.sleep_aid))
            + self.seconds.to_bytes(2, "little")
            + bytes(min(10, max(1, level)) for level in self.zones)
        )


def control_mattress(state: MattressState) -> bytes:
    return frame(CONTROL, bytes(state))


@dataclass(frozen=True, slots=True)
class MattressStatus:
    state: MattressState  # Its seconds are the time the sleep aid has left.
    pressures: tuple[int, ...]
    faults: int


def mattress_status(payload: bytes) -> MattressStatus | None:
    if len(payload) != 18:
        return None
    seconds = int.from_bytes(payload[3:5], "little")
    return MattressStatus(
        MattressState(payload[0], payload[1], payload[2], seconds, tuple(payload[5:11])),
        tuple(payload[11:17]),
        payload[17],
    )
