"""Keeson E5/E6 wire codec (K1).

Every command carries one 32-bit Keeson key word, a bit mask of held keys and
actions. The zero word releases every key. The K1 frame is
``header FE 16 word [side] checksum``: header ``E5`` or ``E6``, the word in
little- or big-endian order, an optional side byte that makes the frame nine
bytes, and the complement of the byte sum.

Some ``keeson`` routes carry the same key word in other frames, listed as
carriers below. The ``p2`` frames are the Okin N-frame layout; they live here
until that family's codec exists (#759). Which carrier, header, byte order and
words an app uses belongs to its profile (``profiles/keeson.py``).

The checked setup frames (``E5 FE 17`` pulse targets, ``E7 80`` clock,
``E1 80`` alarm dismissal, ``E2 80`` alarm query, ``ED 80`` alarm record,
``EF 02`` rename) end with the same checksum, as do the ``E2``/``EA``/``EB FE 16``
clock and alarm frames used by BF, Cherish, Comfort Enhancements,
AdjustaMattress P2 and OkimattMotion.

Ergomotion 4.0 (com.sfd.hump 3.7) adds its ``07 D0`` custom massage frames and
its ``09 0A`` and ``0A 02`` RGB frames, which carry no checksum.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time
from enum import Enum, auto
from typing import Final, Literal, cast

from ..const import (
    KEESON_BASE_NOTIFY_CHAR_UUID,
    KEESON_BASE_SERVICE_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
    KEESON_FALLBACK_GATT_PAIRS,
    KEESON_JSON_NOTIFY_CHAR_UUID,
    KEESON_JSON_SERVICE_UUID,
    KEESON_JSON_WRITE_CHAR_UUID,
    KEESON_KSBT_CHAR_UUID,
    KEESON_KSBT_FALLBACK_GATT_PAIRS,
    KEESON_KSBT_SERVICE_UUID,
    NORDIC_UART_READ_CHAR_UUID,
)

TransportKey = Literal["base", "ksbt", "json", "dynasty_p2"]
ByteOrder = Literal["little", "big"]
Carrier = Literal["k1", "p2", "p2_side", "p2_padded", "p2_checked", "json"]
Side = Literal["left", "right"]


@dataclass(frozen=True)
class Transport:
    """GATT roles. ``fallbacks`` are (service, write) pairs tried when the primary is absent."""

    service_uuid: str
    write_uuid: str
    notify_uuid: str
    fallbacks: tuple[tuple[str, str], ...] = ()


TRANSPORTS: Final[dict[TransportKey, Transport]] = {
    "base": Transport(
        KEESON_BASE_SERVICE_UUID,
        KEESON_BASE_WRITE_CHAR_UUID,
        KEESON_BASE_NOTIFY_CHAR_UUID,
        tuple(KEESON_FALLBACK_GATT_PAIRS),
    ),
    "ksbt": Transport(
        KEESON_KSBT_SERVICE_UUID,
        KEESON_KSBT_CHAR_UUID,
        NORDIC_UART_READ_CHAR_UUID,
        tuple(KEESON_KSBT_FALLBACK_GATT_PAIRS),
    ),
    "dynasty_p2": Transport(
        "62741523-52f9-8864-b1ab-3b3a8d65950b",
        "62741525-52f9-8864-b1ab-3b3a8d65950b",
        "62741625-52f9-8864-b1ab-3b3a8d65950b",
    ),
    "json": Transport(
        KEESON_JSON_SERVICE_UUID, KEESON_JSON_WRITE_CHAR_UUID, KEESON_JSON_NOTIFY_CHAR_UUID
    ),
}

RELEASE: Final = 0
# Motor key bits; every app reads them the same way.
HEAD_UP: Final = 0x01
HEAD_DOWN: Final = 0x02
FOOT_UP: Final = 0x04
FOOT_DOWN: Final = 0x08
TILT_UP: Final = 0x10
TILT_DOWN: Final = 0x20
LUMBAR_UP: Final = 0x40
LUMBAR_DOWN: Final = 0x80


def checksum(body: bytes) -> int:
    """Complement of the byte sum, shared by every checked Keeson frame."""
    return ~sum(body) & 0xFF


def checked(body: bytes) -> bytes:
    """Append the checksum to a frame body."""
    return body + bytes((checksum(body),))


def _word(word: int) -> int:
    if not 0 <= word <= 0xFFFFFFFF:
        raise ValueError(f"Key word must be 32-bit, got {word:#x}")
    return word


def frame(
    word: int, *, header: int = 0xE5, order: ByteOrder = "little", side: int | None = None
) -> bytes:
    """Encode one K1 frame."""
    if header not in (0xE5, 0xE6):
        raise ValueError(f"K1 header must be E5 or E6, got {header:#x}")
    body = bytes((header, 0xFE, 0x16)) + _word(word).to_bytes(4, order)
    if side is not None:
        body += bytes((side,))
    return checked(body)


# Side selectors of a split receiver that serves both halves on one address
# (com.sfd.hump 3.7 P1). The eight-byte E5 frame drives both halves.
SIDE_SELECTORS: Final[Mapping[Side, int]] = {"left": 0x02, "right": 0x01}


def side_frame(word: int, side: Side) -> bytes:
    """Encode the nine-byte little-endian E6 frame that drives one half."""
    return frame(word, header=0xE6, side=SIDE_SELECTORS[side])


def members_mark_key(word: int, selection: str) -> bytes:
    """Encode a Member's Mark A, B or Both key, including the restored-value fallback."""
    word &= 0xFFFFFFFF
    if selection == "Both":
        return frame(word)
    return frame(word, header=0xE6, side={"A": 1, "B": 2}.get(selection, 0))


# Pulse counts by degree for the Member's Mark FFE4 reports.
MEMBERS_MARK_HEAD_PULSES: Final = (
    0, 327, 577, 855, 1148, 1676, 2083, 2401, 2711, 3020, 3402, 3679, 4019,
    4529, 4864, 5262, 5633, 6024, 6453, 6826, 7239, 7611, 8015, 8423, 8862, 9240,
    9632, 10029, 10404, 10840, 11245, 11640, 11976, 12351, 12752, 13106, 13511,
    13819, 14169, 14518, 14901, 15217, 15556, 15856, 16177, 16530, 16788, 17118,
    17389, 17700, 18000, 18268, 18481, 18767, 19035, 19260, 19487, 19757, 19970,
    20164, 20413,
)
MEMBERS_MARK_FOOT_PULSES: Final = (
    0, 570, 784, 968, 1150, 1372, 1653, 1837, 2062, 2283, 2494, 2755, 3015,
    3290, 3578, 3819, 4039, 4261, 4544, 4895, 5170, 5461, 5723, 6020, 6334,
    6631, 6922, 7243, 7546, 7810, 8174, 8546, 8718,
)


@dataclass(frozen=True, slots=True)
class MembersMarkStatus:
    timer: int | None
    pulses: tuple[int, int] | None = None
    flags: int = 0

    @property
    def angles(self) -> tuple[int, int] | None:
        if self.pulses is None:
            return None
        return (
            members_mark_angle(self.pulses[0], MEMBERS_MARK_HEAD_PULSES),
            members_mark_angle(self.pulses[1], MEMBERS_MARK_FOOT_PULSES),
        )


def members_mark_angle(pulse: int, calibration: tuple[int, ...]) -> int:
    """Find the closest calibration entry, choosing the lower angle on a tie."""
    pulse = min(pulse, 0xFFFF - pulse)
    return min(range(len(calibration)), key=lambda index: abs(calibration[index] - pulse))


def members_mark_status(data: bytes, selection: str) -> MembersMarkStatus | None:
    """Decode the independently gated timer and position fields in FFE4."""
    if len(data) == 20:
        return MembersMarkStatus(data[14])
    if len(data) == 16:
        if data[13] & 0x20:
            return None
        timer = data[14]
    elif len(data) == 19:
        selector = data[16] & 3
        # The RX code matches literal Right. The A/B/Both menu never stores it.
        if selector and bool(selector & 2) != (selection == "Right"):
            return None
        timer = data[15]
    else:
        return None
    return MembersMarkStatus(
        timer if not any(data[7:10]) else None,
        (int.from_bytes(data[3:5], "little"), int.from_bytes(data[5:7], "little")),
        data[13] & 3,
    )


def p2(word: int, carrier: Carrier = "p2") -> bytes:
    """Encode a big-endian ``04 02`` or ``05 02`` frame.

    ``p2`` is ``04 02 word``; ``p2_side`` is ``05 02 word 00``; ``p2_padded``
    is ``04 02 word 00``; ``p2_checked`` is ``04 02 word checksum``.
    """
    body = bytes((0x05 if carrier == "p2_side" else 0x04, 0x02)) + _word(word).to_bytes(4, "big")
    if carrier in ("p2_side", "p2_padded"):
        return body + b"\x00"
    if carrier == "p2_checked":
        return checked(body)
    if carrier != "p2":
        raise ValueError(f"{carrier} is not a P2 carrier")
    return body


def json_command(word: int, device_id: str, *, ctrm: int, km: int, keykt: int) -> bytes:
    """Encode one JSON/A00A command for the Juna and Linx remotes."""
    payload = {
        "code": 2,
        "dvid": device_id,
        "cmd": {"key": f"{_word(word):08x}", "ctrm": ctrm, "km": km, "keykt": keykt},
    }
    return json.dumps(payload, separators=(",", ":")).encode()


def json_packet(
    code: int, command: Mapping[str, int | str], device_id: str | None, *, gson: bool = False
) -> bytes:
    """Encode the typed JSON envelope, retaining declared zero fields.

    Member order follows its frozen canonical vectors. Those vectors reconstruct
    Gson/JSONObject values, rather than recording Android reflection order.
    Existing Juna/Linx serialization above remains byte-for-byte unchanged.
    """
    payload: dict[str, object] = {"cmd": dict(command), "code": code}
    if device_id is not None:
        payload["dvid"] = device_id
    if gson:
        return gson_packet(payload, sort_keys=True)
    return json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()


# Default Gson escapes HTML-sensitive characters and JavaScript line separators.
_GSON_ESCAPES: Final = str.maketrans({char: f"\\u{ord(char):04x}" for char in "<>&='\u2028\u2029"})


def gson_packet(payload: Mapping[str, object], *, sort_keys: bool = False) -> bytes:
    """Encode a Gson object with the default HTML-safe string escapes."""
    return (
        json.dumps(dict(payload), separators=(",", ":"), sort_keys=sort_keys, ensure_ascii=False)
        .translate(_GSON_ESCAPES)
        .encode()
    )


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError("Duplicate JSON field")
        fields[name] = value
    return fields


def parse_json_indication(data: bytes, *, require_unique_keys: bool = False) -> Mapping[str, object] | None:
    """Dawn House treats each indication as a complete UTF-8 JSON document.

    A truncated document is refused independently; it cannot poison the next
    indication. There is no source-proven reassembly or identity/ACK filter.
    """
    try:
        decoded: object = json.loads(
            data.decode("utf-8"), object_pairs_hook=_unique_object if require_unique_keys else None
        )
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(decoded, dict):
        return None
    return cast("Mapping[str, object]", decoded)


# Two-byte status request of the direct P2 remotes; not a STOP.
STATUS_QUERY: Final = b"\x00\xb0"
# Somos Ultra Split Head (E); a query, never a movement release.
SOMOS_SPLIT_STATUS_QUERY: Final = b"\x01\xb0\x00"

# Purple Smart Base (DataUtilSec): ancillary frames on the selected write role.
PURPLE_VERSION_QUERY: Final = b"\x01\xc0\x00"
PURPLE_MASSAGE_ZONES: Final = {"Head": 0x800, "Legs": 0x400, "Both": 0x100}
PURPLE_MASSAGE_DURATIONS: Final = (10, 20, 30)
PURPLE_MASSAGE_STOP: Final = p2(0x02000000, "p2_padded")


def purple_massage_sequence(zone: str, minutes: int) -> tuple[tuple[int, bytes], ...]:
    """Start one or both zones, then advance the timer after each one-second wait."""
    if minutes not in PURPLE_MASSAGE_DURATIONS:
        raise ValueError("Invalid massage duration")
    return (
        (0, PURPLE_MASSAGE_STOP),
        (500, p2(PURPLE_MASSAGE_ZONES[zone], "p2_padded")),
        *((1000, p2(0x200, "p2_padded")),) * (minutes // 10 - 1),
    )


@dataclass(frozen=True, slots=True)
class PurpleComfort:
    light: bool
    remaining_seconds: int
    head: int | None
    foot: int | None


def parse_purple_comfort(data: bytes) -> PurpleComfort | None:
    """Read the massage countdown and light icon without assuming position feedback."""
    if len(data) < 13 or data[:2] != b"\xa5\x0b":
        return None
    levels = {0: 0, 1: 1, 3: 2, 6: 3}
    return PurpleComfort(data[12] == 1, 255 * data[3] + data[4], levels.get(data[6]), levels.get(data[7]))


def purple_motion_light(on: bool) -> bytes:
    """Turn the motion-detection light on or off: ``01 05 01`` / ``01 05 00``."""
    return bytes((0x01, 0x05, int(on)))


def purple_motion_light_duration(steps: int) -> bytes:
    """Change the motion-light duration by ``steps`` half minutes: ``02 06 dir count``.

    The app sends the difference from the duration the bed reported, direction
    1 to lengthen and 0 to shorten.
    """
    if not steps or abs(steps) > 0xFF:
        raise ValueError("A motion-light duration change is 1 to 255 half minutes")
    return bytes((0x02, 0x06, int(steps > 0), abs(steps)))


@dataclass(frozen=True, slots=True)
class PurpleMotionLight:
    on: bool
    half_minutes: int
    """The motion-light duration, in half minutes."""


def parse_purple_motion_light(data: bytes) -> PurpleMotionLight | None:
    """Read an ``A5 0B`` status notification's motion light (offsets 14 and 15)."""
    if len(data) < 16 or data[0] != 0xA5 or data[1] != 0x0B:
        return None
    return PurpleMotionLight(data[14] == 1, data[15])


def parse_purple_version(data: bytes) -> int | None:
    """Read the firmware version at offset 11 of an ``A5 0C`` reply."""
    if len(data) < 12 or data[0] != 0xA5 or data[1] != 0x0C:
        return None
    return data[11]


def custom_massage(program: int) -> bytes:
    """Encode Ergomotion 4.0's nine-byte ``07 D0`` custom massage frame.

    Programs 999 and 1 to 8 are the app's; any other value sends its all-zero fallback.
    """
    if program == 999:
        return bytes.fromhex("07d004040000100000")
    if program == 1:
        return bytes.fromhex("07d002060000090001")
    if 2 <= program <= 4:
        return bytes((7, 208, 2, 4, 0, 0, 9, 0, program))
    if 5 <= program <= 8:
        return bytes((7, 208, 4, 6, 0, 0, 9, 0, program))
    return bytes.fromhex("07d000000000000000")


def rgb(color: tuple[int, int, int], *, inverted: bool = False) -> bytes:
    """Encode Ergomotion 4.0's RGB frame: ``09 0A``, or ``0A 02`` with inverted channels."""
    if inverted:
        return (
            b"\x0a\x02\x00\x00\x00\x00\x01\x01\xbb" + bytes((255 - c) & 255 for c in color) + b"\0"
        )
    return b"\x09\x0a\x00\x02\x00\x00\x01" + bytes(c & 255 for c in color) + b"\0"


def rename(raw_name: bytes) -> bytes:
    """Encode the 18-byte ``EF 02`` rename frame: name zero-filled to 15 bytes, checksum last.

    Each app limits the name itself; the frame holds at most 15 bytes.
    """
    if len(raw_name) > 15:
        raise ValueError("This name is too long. Use a shorter name")
    return checked(b"\xef\x02" + raw_name.ljust(15, b"\x00"))


def position_target(head: int, foot: int) -> bytes:
    """Encode the ``E5 FE 17`` pulse-target frame: two little-endian 16-bit pulse counts."""
    return checked(
        b"\xe5\xfe\x17"
        + (head & 0xFFFF).to_bytes(2, "little")
        + (foot & 0xFFFF).to_bytes(2, "little")
    )


def clock_fields(fields: Sequence[int]) -> bytes:
    """Encode the ``E7 80 01`` clock frame from six date and time bytes.

    Apps differ in how they derive the bytes (month and day bases, hour offset).
    """
    if len(fields) != 6:
        raise ValueError("The clock frame carries six date and time bytes")
    return checked(bytes((0xE7, 0x80, 0x01, *fields)))


def clock(now: datetime) -> bytes:
    """Clock frame with year minus 1900, zero-based month, then day and time as they are."""
    year = (now.year - 1900) & 0xFF
    return clock_fields((year, now.month - 1, now.day, now.hour, now.minute, now.second))


def ea_clock(now: datetime, target: time | None, options: tuple[int, int, int, int]) -> bytes:
    """Encode an EA FE 16 clock write. The four option octets are app-specific."""
    minute, hour = (0xFF, 0xFF) if target is None else (target.minute, target.hour)
    return checked(bytes((0xEA, 0xFE, 0x16, now.second, now.minute, now.hour, minute, hour, *options)))


# Dismisses a ringing wake alarm.
ALARM_DISMISS: Final = checked(b"\xe1\x80\x04")
# Asks for the stored alarm records (Glideaway Motion, AdjustaMattress P1).
ALARM_QUERY: Final = checked(b"\xe2\x80\x03\x00")
ALARM_WEEKLY: Final = 0x03
ALARM_ONE_TIME: Final = 0x02


def alarm_table(table: int, records: bytes) -> bytes:
    """Encode an ``ED 80 table`` frame: up to three four-byte records, zero-padded.

    Each app chooses what its four record bytes mean.
    """
    if len(records) > 12 or len(records) % 4:
        raise ValueError("An alarm table carries up to three four-byte records")
    return checked(bytes((0xED, 0x80, table)) + records.ljust(12, b"\x00"))


MOVITA_ALARM_QUERY: Final = checked(b"\xe1\x80\x03")


@dataclass(frozen=True, slots=True)
class MovitaAlarm:
    hour: int
    minute: int
    days: int
    wake: int

    def encode(self) -> bytes:
        return alarm_table(3, bytes((self.hour, self.minute, self.days, self.wake)))


@dataclass(frozen=True, slots=True)
class MovitaMassage:
    timer: int
    intensity: int
    mode: int


_MOVITA_INTENSITY: Final = {0: 0, 1: 1, 3: 2, 6: 3}


class MovitaReplyDecoder:
    """Decode the receive-side formats carried on Movita's K1 GATT link."""

    def __init__(self) -> None:
        self._carry = b""

    def receive(self, chunk: bytes) -> MovitaAlarm | MovitaMassage | None:
        if len(chunk) < 3:
            # The Movita app drops short notifications before consuming its carry.
            return None
        if len(chunk) == 20 and chunk[1:3] == b"\xfe\x16":
            self._carry = chunk
            return None
        frame, self._carry = self._carry + chunk, b""
        match frame[:3]:
            case b"\xed\x80\x03" | b"\xa5\x0c\x0e" if len(frame) >= 7:
                return MovitaAlarm(*frame[3:7])
            case b"\xa5\x0b\x0e":
                # The app reads the three header bytes as the values, which always
                # looks like massage off. What the report does say is not known.
                return None
            case b"\xed\xfe\x16" if len(frame) >= 15:
                return MovitaMassage(
                    frame[14] & 0x0F, _MOVITA_INTENSITY.get(frame[8], 0), frame[14] >> 4
                )
            case b"\xf4\xfe\x16" if len(frame) >= 22:
                # The F4 classifier is selected by prefix. Its board ID is unproven.
                ticks = int.from_bytes(frame[14:18], "little")
                timer = (ticks + 59_999) // 60_000 if 0 < ticks <= 180_000 else 0
                return MovitaMassage(timer, _MOVITA_INTENSITY.get(frame[12], 0), frame[21])
        return None


def ore_alarm_p1(
    now: datetime, *, enabled: bool, hour: int, minute: int, repeat: int, kind: int
) -> bytes:
    """Encode the ORE E5 route's weekly alarm or its disabled sentinel."""
    wake = (
        17 if kind == 1 else 255,
        17 if kind == 1 else 255,
        {2: 8, 3: 9}.get(kind, 255),
    ) if enabled else (255, 255, 255)
    return checked(
        bytes((
            0xEB, 0xFE, 0x16, now.second, now.minute, now.hour,
            minute if enabled else 255, hour if enabled else 255,
            now.isoweekday() % 7, repeat & 255 if enabled else 255, *wake,
        ))
    )


@dataclass(frozen=True)
class PositionStatus:
    """An ``ED``/``F0``/``F1`` status notification; positions are percentages."""

    head_position: int
    foot_position: int
    head_massage: int
    foot_massage: int
    head_moving: bool
    foot_moving: bool
    led_on: bool
    timer_minutes: int | None


_STATUS_LENGTHS: Final = {0xED: 16, 0xF0: 19, 0xF1: 20}


# Ergomotion position encoding (based on the AlexxIT/Ergomotion implementation):
# 16-bit little-endian values, 0xFFFF means inactive.
def parse_position_status(data: bytes) -> PositionStatus | None:
    """Parse a status notification; ``FFFF`` positions read as zero."""
    length = _STATUS_LENGTHS.get(data[0]) if data else None
    if length is None or len(data) < length:
        return None
    head = int.from_bytes(data[1:3], "little")
    foot = int.from_bytes(data[3:5], "little")
    moving = data[13] & 0xF
    timer = data[14]
    return PositionStatus(
        head_position=0 if head == 0xFFFF else head,
        foot_position=0 if foot == 0xFFFF else foot,
        head_massage=data[5],
        foot_massage=data[6],
        head_moving=moving != 0xF and bool(moving & 1),
        foot_moving=moving != 0xF and bool(moving & 2),
        led_on=bool(data[13] & 0x40),
        timer_minutes=10 * timer if 1 <= timer <= 3 else None,
    )


@dataclass(frozen=True, slots=True)
class JingzaoMassageStatus:
    """Massage values displayed by the JD Jingzao Plus remote."""

    head_level: int
    foot_level: int
    timer_minutes: int


_JINGZAO_MASSAGE_LEVELS: Final = {1: 1, 3: 2, 6: 3}


def parse_jingzao_massage_status(data: bytes) -> JingzaoMassageStatus | None:
    """Decode A5 0B feedback with the app's signed timer arithmetic."""
    if len(data) < 8 or not data.startswith(b"\xa5\x0b"):
        return None
    # The app uses two signed Java bytes and a multiplier of 255.
    high = int.from_bytes(data[3:4], signed=True)
    low = int.from_bytes(data[4:5], signed=True)
    timer = 255 * high + low
    minutes = 30 if timer > 1200 else 20 if timer > 600 else 10 if timer > 0 else 0
    return JingzaoMassageStatus(
        _JINGZAO_MASSAGE_LEVELS.get(data[6], 0),
        _JINGZAO_MASSAGE_LEVELS.get(data[7], 0),
        minutes,
    )


# SIMMONS+ (com.keeson.ximengsi 1.1.0) sends this constant when it hears snoring.
# Bytes 2-5 are the anti-snore key word; the app does not say what 5A 19 means.
SIMMONS_PLUS_SNORE: Final = bytes.fromhex("0603000080005a19")


@dataclass(frozen=True, slots=True)
class SimmonsPlusStatus:
    """The massage, program and light values SIMMONS+ shows on its full remote."""

    massage_seconds: int
    massage_mode: int
    leg_level: int
    program: int
    program_seconds: int
    light: bool


def parse_simmons_plus_status(data: bytes) -> SimmonsPlusStatus | None:
    """Decode an ``A5 0B`` status of 13 bytes or more; the app checks no checksum."""
    if len(data) < 13 or not data.startswith(b"\xa5\x0b"):
        return None
    # A signed Java byte: 80 to FF also shows level 1.
    level = int.from_bytes(data[7:8], signed=True)
    return SimmonsPlusStatus(
        massage_seconds=int.from_bytes(data[3:5], "big"),
        massage_mode=data[5],
        leg_level=0 if level == 0 else 1 if level <= 2 else 2 if level <= 4 else 3,
        program=data[11],
        program_seconds=int.from_bytes(data[16:18], "big") if len(data) >= 18 else 0,
        light=data[12] == 1,
    )


class ComfortBaseAssembler:
    """ComfortBaseForBluetooth's prefixed notification pair, bounded and consumed once per reply.

    The app retains its prefix forever and accepts empty tails. Consuming it
    avoids replaying stale timer state; reconnects create a fresh assembler.
    """

    def __init__(self) -> None:
        self._prefix: bytes | None = None

    def feed(self, data: bytes) -> bytes | None:
        if not data:
            return None
        if len(data) > 20:
            self._prefix = None
            return data
        if len(data) > 6:
            if data[:3] == b"\xf4\xfe\x16":
                self._prefix = data
                return None
            if len(data) in (10, 16):
                self._prefix = None
                return data
        prefix, self._prefix = self._prefix, None
        if prefix is not None and len(prefix) + len(data) <= 23:
            return prefix + data
        return None


def comfortbase_timer(data: bytes) -> int:
    """ComfortBaseForBluetooth's displayed timer category, without header or checksum validation."""
    offset = {23: 19, 16: 14, 10: 8}.get(len(data))
    nibble = data[offset] & 15 if offset is not None else 0
    return {1: 10, 2: 20, 3: 30}.get(nibble, 0)


@dataclass(frozen=True, slots=True)
class JalonStatus:
    """OkinComfortBed Ⅱ's timer bucket and arithmetic signed-shift UBB field."""

    timer_minutes: int
    light_value: int


def parse_jalon_status(data: bytes) -> JalonStatus:
    """Decode the frozen parser's offsets; assembly/admission belongs to the session.

    The app displays light-on only for a positive result. In particular 80-BF
    yields -2 and C0-FF yields -1, rather than an unsigned light bit.
    """
    offsets = {10: (8, 7), 16: (14, 13), 23: (19, 18)}
    if len(data) not in offsets:
        return JalonStatus(0, 0)
    timer_index, light_index = offsets[len(data)]
    timer = {1: 10, 2: 20, 3: 30}.get(data[timer_index] & 15, 0)
    light = int.from_bytes(data[light_index:light_index + 1], signed=True) >> 6
    return JalonStatus(timer, light)


# Fixed GATT roles and reply prefix of the independently audited Jalon app.
JALON_WRITE_SERVICE: Final = "0000ffe5-0000-1000-8000-00805f9b34fb"
JALON_WRITE: Final = "0000ffe9-0000-1000-8000-00805f9b34fb"
JALON_NOTIFY_SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
JALON_NOTIFY: Final = "0000ffe4-0000-1000-8000-00805f9b34fb"
JALON_PREFIX: Final = bytes.fromhex("f4fe16")

# Ortho Falcon 1.0 queries its single alarm with E1, unlike the E2 table query.
FALCON_ALARM_QUERY: Final = checked(b"\xe1\x80\x03")
FALCON_ALARM_HEADER: Final = b"\xed\x80\x03"


class FalconReportMode(Enum):
    """How an app treats reports beginning with the Jalon prefix."""

    SPLIT = auto()
    COMPLETE_OR_SPLIT = auto()
    REPEATED_PREFIX = auto()


class FalconAssembler:
    """Assemble Ortho reports within one notification subscription."""

    def __init__(self, mode: FalconReportMode) -> None:
        self._mode = mode
        self._prefix: bytes | None = None

    def feed(self, data: bytes) -> bytes | None:
        if not data:
            return None
        if len(data) > 3 and data.startswith(JALON_PREFIX):
            self._prefix = None
            if self._mode is FalconReportMode.COMPLETE_OR_SPLIT and len(data) > 20:
                return data if len(data) == 23 else None
            if len(data) < 23:
                self._prefix = data
            return None
        if len(data) in (10, 16):
            return data
        prefix = self._prefix
        if self._mode is not FalconReportMode.REPEATED_PREFIX:
            self._prefix = None
        if prefix is not None and len(prefix) + len(data) == 23:
            return prefix + data
        return None


@dataclass(frozen=True, slots=True)
class FalconAlarm:
    hour: int
    minute: int
    week: int
    kind: int

    @property
    def enabled(self) -> bool:
        return bool(self.hour or self.minute or self.week)

    @property
    def wake_action(self) -> str:
        return {9: "massage", 17: "memory_1", 19: "memory_2"}.get(self.kind, "none")


@dataclass(frozen=True, slots=True)
class FalconMassage:
    head_level: int
    foot_level: int
    wave: int


def parse_falcon_report(data: bytes) -> FalconAlarm | FalconMassage | None:
    """Decode the alarm branch before the length-based massage branches."""
    if data.startswith(FALCON_ALARM_HEADER):
        return FalconAlarm(*data[3:7]) if len(data) >= 7 else None
    if len(data) == 16:
        head, foot, wave = data[7], data[8], int.from_bytes(data[14:15], signed=True) >> 4
    elif len(data) == 23:
        head, foot, wave = data[11], data[12], int.from_bytes(data[21:22], signed=True)
    else:
        return None
    return FalconMassage(((head & 15) + 1) // 2, ((foot & 15) + 1) // 2, wave)


@dataclass(slots=True)
class UltramaticState:
    """Raw app values, including signed repeat and unconverted P2 action."""

    hour: int = 0
    minute: int = 0
    repeat: int = 0
    type: int = 0
    timer: int = 0
    intensity: int = 0
    true_hour: int = 0
    true_minute: int = 0
    true_repeat: int = 0
    true_type: int = 0


class UltramaticParser:
    """ORE Ultramatic's corrected preflight and decoder, without unsafe indexing.

    Fresh 4..20-byte F4 fragments cache and RETURN. The cache
    survives continuations and exact 10/16 or >20-byte decoding. Its owner
    resets it on session changes, unlike the app's activity-wide lifetime.
    Truncated alarm fields are ignored instead of raising Java bounds errors.
    No checksum, header validation or action normalization is invented.
    """

    _publish_prefix = False
    _preserve_repeat_80 = True
    _copy_unchanged_status = True
    _publish_initial_status = False

    def __init__(self) -> None:
        self.state = UltramaticState()
        self.pending: bytes | None = None
        self._status_seen = False

    @staticmethod
    def _signed(value: int) -> int:
        return value if value < 128 else value - 256

    def feed(self, data: bytes) -> tuple[str, ...]:
        s = self.state
        if not data:
            return ()
        if data[:2] == b"\xe2\xfe":
            if len(data) < 10:
                return ()
            s.minute, s.hour, s.repeat = (self._signed(data[i]) for i in (3, 4, 6))
            if data[9] & 15 in (8, 9):
                s.type = 2 if data[9] & 15 == 8 else 3
            if 1 <= self._signed(data[7]) <= 5 and 1 <= self._signed(data[8]) <= 5:
                s.type = 1
            return ("alarm",)
        if len(data) <= 20:
            if len(data) > 3 and data[:3] == JALON_PREFIX:
                self.pending = data
                if not self._publish_prefix:
                    return ()
            elif len(data) not in (10, 16):
                if self.pending is not None:
                    data = self.pending + data
                elif not self._publish_prefix or len(data) <= 3:
                    return ()
        if len(data) > 3 and data[:2] == b"\xed\x80":
            if len(data) < 7:
                return ()
            hour, minute, repeat, kind = (self._signed(data[i]) for i in (3, 4, 5, 6))
            if self._preserve_repeat_80 and repeat == -128:
                repeat = s.true_repeat
            status = (hour, minute, repeat, kind)
            changed = status != (
                s.true_hour, s.true_minute, s.true_repeat, s.true_type
            ) or (self._publish_initial_status and not self._status_seen)
            self._status_seen = True
            if changed or self._copy_unchanged_status:
                s.hour, s.minute, s.repeat, s.type = status
            s.true_hour, s.true_minute, s.true_repeat, s.true_type = status
            return ("alarm",) if changed else ()
        intensity = timer = 0
        if len(data) == 23:
            intensity, timer = data[11] & 15, self._signed(data[19])
        elif len(data) == 16:
            intensity, timer = data[7] & 15, data[14] & 15
        elif len(data) == 10:
            timer = self._signed(data[8])
        s.intensity = (intensity + 1) // 2 if 1 <= intensity <= 6 else 0
        s.timer = timer
        return ("massage",)


class LevaSleepParser(UltramaticParser):
    """Leva keeps F4 fall-through and publishes initial and changed ED alarms."""

    _publish_prefix = True
    _preserve_repeat_80 = False
    _copy_unchanged_status = False
    _publish_initial_status = True


@dataclass(frozen=True, slots=True)
class SymphonyTimer:
    """The source UI's massage minutes, including its P1 comparison quirk."""

    minutes: int


@dataclass(frozen=True, slots=True)
class SymphonyAlarm:
    """One observed alarm, not an inventory of remote alarm slots."""

    enabled: bool
    hour: int
    minute: int
    wake: str


class SymphonyParser:
    """Symphony Sleep 1.1.0 notifications, with bounded, consumed, session-owned F4 fragments.

    No checksum, ACK or length-field constraint is invented. Truncated alarm
    records, invalid BCD/time values and fragment overflow are refused.
    """

    def __init__(self, *, p2: bool) -> None:
        self.p2 = p2
        self.pending: bytes | None = None

    def feed(self, data: bytes, current_minutes: int = 0) -> SymphonyTimer | SymphonyAlarm | None:
        alarm: SymphonyAlarm | None = None
        if self.p2:
            if len(data) < 5:
                return None
            if data[1] == 0x0B:
                code = int.from_bytes(data[4:5], signed=True)
                return SymphonyTimer(30 if code > 4 else 20 if code > 2 else 10 if code > 0 else 0)
            if data[1] != 0x0C or len(data) < 10:
                return None
            if any((v & 15) > 9 or v >> 4 > 9 for v in (data[6], data[7])):
                return None
            hour, minute = (10 * (v >> 4) + (v & 15) for v in (data[6], data[7]))
            alarm = SymphonyAlarm(data[9] == 1, hour, minute,
                                  {2: "memory_1", 3: "memory_2"}.get(data[5], "none"))
        else:
            prefix, self.pending = self.pending, None
            if not data:
                return None
            if len(data) < 2:
                if prefix is None or data[0] in (0xE7, 0xED, 0xF4) or not 20 <= len(prefix) + len(data) <= 30:
                    return None
                code = (prefix + data)[19]
                return SymphonyTimer(0 if code == 255 else code * 10 if current_minutes != code else current_minutes)
            code: int | None = None
            if data[:2] == b"\xe7\xfe" and len(data) >= 10:
                code = data[8]
            elif data[:2] == b"\xed\xfe" and len(data) >= 16:
                code = data[14]
            elif data[:2] == b"\xf4\xfe" and 20 < len(data) <= 30:
                code = data[19]
            elif data[0] == 0xF4:
                self.pending = data if len(data) <= 20 else None
                return None
            elif data[:2] == b"\xed\x80":
                if not 7 <= len(data) <= 16:
                    return None
                alarm = SymphonyAlarm(any(data[3:7]),
                    int.from_bytes(data[3:4], signed=True), int.from_bytes(data[4:5], signed=True),
                    {0x11: "memory_1", 0x13: "memory_2"}.get(data[6], "none"))
            elif prefix is not None and 20 <= len(prefix) + len(data) <= 30:
                code = (prefix + data)[19]
            else:
                return None
            if code is not None:
                return SymphonyTimer(0 if code == 255 else code * 10 if current_minutes != code else current_minutes)
        return alarm if alarm is not None and 0 <= alarm.hour <= 23 and 0 <= alarm.minute <= 59 else None


def ends_hold(data: bytes) -> bool:
    """Whether a nine-byte ORE reply ends the held key's refresh (byte 7 is 6, 7 or 10).

    The apps check no header or checksum and do not say what the values mean.
    """
    return len(data) == 9 and data[7] in (6, 7, 10)


def comfortfurniture_cancels_hold(data: bytes) -> bool:
    """ComfortFurniture 2.3 BED branch: length nine only, accessory dispatch takes precedence.

    No header/checksum/terminator validation or position meaning is established.
    Accessory replies are ignored rather than reproducing the app's wrong-view
    casts. Only the remaining 07/06/0A byte7 cases cancel a held BED refresh.
    """
    if not ends_hold(data) or data[3] == 0x30:
        return False
    return not (data[3] == 0xF0 and (data[7] & 3 == 3 or data[7] & 12 == 12))


@dataclass(frozen=True, slots=True)
class KingKoilStatus:
    """Reported light icon and source UI timer bucket, not a command ACK."""

    light: bool
    timer_ui: int


def parse_kingkoil_status(data: bytes) -> KingKoilStatus | None:
    """King Koil Bed 1.0's complete notification, without unsafe short indexing.

    Both routes read byte12. CK also reads unsigned big-endian bytes3/4;
    CL ignores the timer result. No header, checksum or physical unit is proven.
    """
    if len(data) < 13:
        return None
    timer = int.from_bytes(data[3:5], "big")
    return KingKoilStatus(bool(data[12]), 30 if timer > 1200 else 20 if timer > 600 else 10 if timer > 0 else 0)


def scott_living_query(name: str | None) -> bytes:
    """Scott Living sends UTF-8 text, with its decimal round-trip checksum.

    The suffix is eight Java UTF-16 units. The checksum's single 511 fallback
    and unpadded 32-bit hex output are intentional, including negative results.
    Invalid hex names fail before any write, as in the app.
    """
    units = (name or "").encode("utf-16-be", "surrogatepass")
    suffix = units[-16:].decode("utf-16-be", "surrogatepass") if len(units) >= 16 else ""
    wire = ("7D0E00" + suffix + "AB54").encode("utf-8", "replace")
    decimal = "".join(str(b if b < 128 else b - 256) for b in wire)
    hex_text = "".join(
        format(int(decimal[i : i + 2]) & 0xFFFFFFFF, "x") for i in range(0, len(decimal) - 1, 2)
    )
    text = "".join(chr(int(hex_text[i : i + 2], 16)) for i in range(0, len(hex_text) - 1, 2))
    total = sum(int(text[i : i + 2], 16) for i in range(0, len(text) - 1, 2))
    result = 255 - total
    if result < 0:
        result = 511 - total
    return wire + format(result & 0xFFFFFFFF, "x").encode("ascii")


def scott_living_timer_indicator(data: bytes) -> int | None:
    """B/C's timer graphic (0/10/20/30); None leaves the last graphic unchanged.

    No header or exact-length check is proven. Refuse short/malformed packets
    safely instead of reproducing Android's out-of-bounds exceptions. The light
    byte at 14 is discarded and establishes no light state.
    """
    if len(data) < 15 or checksum(data[:-1]) != data[-1]:
        return None
    milliseconds = int.from_bytes(data[9:13], "little", signed=True)
    seconds = (abs(milliseconds) // 1000) * (-1 if milliseconds < 0 else 1)
    if seconds == 0:
        return 0
    return next(
        (i * 10 for i, target in enumerate((60, 120, 180), 1) if abs(seconds - target) <= 10), None
    )


@dataclass(frozen=True, slots=True)
class KonfurtAlarm:
    hour: int
    minute: int
    repeat: int
    type: int

    @property
    def on(self) -> bool:
        return any((self.hour, self.minute, self.repeat, self.type))


@dataclass(frozen=True, slots=True)
class KonfurtStatus:
    head: int
    foot: int
    time: int
    wave: int
    light: bool


class KonfurtParser:
    """KONFURT's two status forms and signed alarm, scoped by its owner to a link.

    Alarm and any 16-byte frame bypass the pending join; a fresh F4FE replaces
    it. Even a full initial F4FE is buffered until a tail. Short frames are
    safely ignored instead of raising the app's array-bounds exception.
    """

    def __init__(self) -> None:
        self.pending: bytes | None = None

    def feed(self, data: bytes) -> KonfurtAlarm | KonfurtStatus | None:
        if len(data) > 7 and data[:2] == b"\xed\x80":
            return KonfurtAlarm(*(int.from_bytes(data[i:i+1], signed=True) for i in range(3, 7)))
        if len(data) == 16:
            if data[:2] != b"\xed\xfe":
                return None
            offsets = (7, 8, 14, 14, 13)
            joined = False
        else:
            if len(data) < 2:
                return None
            if data[:2] == b"\xf4\xfe":
                self.pending = data
                return None
            if self.pending is None:
                return None
            data, self.pending = self.pending + data, None
            if len(data) < 22:
                return None
            offsets = (11, 12, 19, 21, 18)
            joined = True
        head, foot, timer, wave, light = (data[i] for i in offsets)
        def level(value: int) -> int:
            return (value + 1) // 2 if 1 <= value <= 6 else 0

        def ordinal(value: int) -> int:
            return value if value in (1, 2, 3) else 0
        return KonfurtStatus(level(head & 15), level(foot & 15), ordinal(timer & 15),
                             ordinal(wave & 15 if joined else wave >> 4), bool(light & 3))


def weekday_clock(fields: Sequence[int]) -> bytes:
    """E2 FE 16: second, minute, hour and Sunday-zero weekday."""
    if len(fields) != 4:
        raise ValueError("A weekday clock carries four fields")
    return checked(bytes((0xE2, 0xFE, 0x16, *fields)))


def bedding_alarm(fields: Sequence[int]) -> bytes:
    """EB FE 16: ten app-defined clock, schedule and wake fields."""
    if len(fields) != 10:
        raise ValueError("A bedding alarm carries ten fields")
    return checked(bytes((0xEB, 0xFE, 0x16, *fields)))


@dataclass(frozen=True, slots=True)
class AskonaStatus:
    """Askona's signed-byte positions and model-specific massage projection."""

    head: int
    foot: int
    head_massage: int
    foot_massage: int
    real_head_massage: int
    real_foot_massage: int
    light: bool
    timer_ms: int


def parse_askona_status(
    data: bytes, *, max_head: int, max_foot: int, light_offset: int,
    timer_offset: int, massage_values: tuple[int, ...],
) -> AskonaStatus | None:
    """No invented header/checksum test; reject truncated input before indexing."""
    if len(data) < max(16, light_offset + 1, timer_offset + 4):
        return None

    def signed(index: int) -> int:
        return int.from_bytes(data[index:index + 1], signed=True)

    raw_head, raw_foot = signed(7), signed(8)
    def massage(value: int) -> int:
        if massage_values == tuple(range(7)):
            return value
        return massage_values.index(value) if value in massage_values else 0

    return AskonaStatus(
        max(0, min(max_head, signed(4))), max(0, min(max_foot, signed(6))),
        massage(raw_head), massage(raw_foot), raw_head, raw_foot,
        int.from_bytes(bytes((data[light_offset] & 0xC0,)), signed=True) >> 6 > 0,
        int.from_bytes(data[timer_offset:timer_offset + 4], "little") * 10,
    )
