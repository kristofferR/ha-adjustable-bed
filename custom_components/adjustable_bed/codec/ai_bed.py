"""AI Bed's AA/length/opcode/XOR format and bounded BB parsers.

Recovered from com.bedding.flutter_ai_bed 5.7.9(128). Raw fields have no
inferred physical units. Builders alone do not establish reachable workflows.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from functools import reduce
from operator import xor


def frame(opcode: int, parameters: Iterable[int] = ()) -> bytes:
    params = bytes(parameters)
    body = bytes((0xAA, len(params) + 4, opcode)) + params
    return body + bytes((reduce(xor, body, 0),))


def query(packages: Iterable[int]) -> bytes:
    values = tuple(packages)
    if not values or any(v not in (2, 4, 5, 7) for v in values):
        raise ValueError("Query packages must be nonempty and selected from 2,4,5,7")
    return frame(0x41, values)


def clock(now: datetime) -> bytes:
    return frame(
        4,
        (
            now.isoweekday(),
            now.year - 2000,
            now.month,
            now.day,
            now.hour,
            now.minute,
            now.second,
            0xF1,
            4,
            0x4F,
            0x70,
            0x1A,
            0xA0,
        ),
    )


def privacy(pin: str) -> bytes:
    if len(pin) != 3 or not pin.isascii() or not pin.isdecimal():
        raise ValueError("PIN must contain three decimal digits")
    return frame(0x9D, (int(c) for c in pin))


def vibration(part: int, mode: int, level: int) -> bytes:
    if part not in (0, 1) or not 0 <= mode <= 2 or not 1 <= level <= 15:
        raise ValueError("Invalid vibration part, mode or strength")
    return frame(0xA1, (part, mode, level, 1))


def vibration_both(mode: int, head: int, foot: int, preview: bool) -> bytes:
    if not 0 <= mode <= 2 or not 1 <= head <= 15 or not 1 <= foot <= 15:
        raise ValueError("Invalid vibration mode or strength")
    return frame(0xA1, (2, mode, head, foot, int(preview)))


def schedule(opcode: int, hour: int, minute: int, week: int) -> bytes:
    if (
        opcode not in (0x1E, 0x20, 0x2F)
        or not 0 <= hour <= 23
        or not 0 <= minute <= 59
        or not 0 <= week <= 255
    ):
        raise ValueError("Invalid schedule")
    tail = (0x14,) if opcode == 0x20 else (2,) if opcode == 0x2F else ()
    return frame(opcode, (hour, minute, week, *tail))


def waist(left: int, right: int) -> bytes:
    return frame(0x10, (left & 255, right & 255))


def heat(level: int) -> bytes:
    return frame(0x12, (level & 255,))


def sleep_aid(head_gear: int, foot_gear: int, minutes: int) -> bytes:
    """Save the two Sleep Aid gears and optional timed ending."""
    if not 0 <= head_gear <= 10 or not 0 <= foot_gear <= 10 or not 0 <= minutes <= 60:
        raise ValueError("Sleep Aid gears must be 0 to 10 and duration 0 to 60 minutes")
    return frame(0x39, (15, 1, 1, head_gear, foot_gear, minutes))


def music_track(track: int) -> bytes:
    """Play a bed track; the app sends its one-based list position."""
    if not 1 <= track <= 12:
        raise ValueError("Track must be 1 to 12")
    return frame(0x63, (track,))


def music_volume(volume: int) -> bytes:
    if not 0 <= volume <= 31:
        raise ValueError("Music volume must be 0 to 31")
    return frame(0x60, (volume,))


def sleep_aid_music(stop_minutes: int | None, volume: int = 0, track: int = 1) -> bytes:
    """Sleep Aid music: stop after ``stop_minutes``, or switch the timed stop off.

    Switching it off carries only the volume, which Save leaves at zero.
    """
    if stop_minutes is None:
        if not 0 <= volume <= 30:
            raise ValueError("Sleep Aid music volume must be 0 to 30")
        return frame(0x61, (2, 0, 0, volume, 1))
    if not 1 <= stop_minutes <= 60 or not 0 <= volume <= 30 or not 1 <= track <= 12:
        raise ValueError("Sleep Aid music needs 1 to 60 minutes, volume 0 to 30 and track 1 to 12")
    return frame(0x61, (1, stop_minutes, 1, volume, track))


def bone_conduction(left: int, right: int) -> bytes:
    """Left and right: 1 on, 0 off. The app resends the other side as reported."""
    return frame(0xA9, (left, right))


def capability_byte(d: bytes) -> int | None:
    """``BB .. A4 03 n``: the first capability byte, or zero when ``n`` is zero."""
    if not valid(d, 0xA4, 6) or d[3] != 3 or len(d) < d[4] + 6:
        return None
    return d[5] if d[4] else 0


BONE_CONDUCTION_QUERY = frame(0xA9, (0xFF, 0xFF))


def waist_state(
    last_left: int | None, last_right: int | None, left: int, right: int
) -> tuple[bytes, tuple[int, int], tuple[bool, bool]]:
    return (
        frame(0x10, (left if last_left != left else 0, right if last_right != right else 0)),
        (left, right),
        (left == 5, right == 5),
    )


def valid(data: bytes, opcode: int, minimum: int = 5) -> bool:
    return (
        len(data) >= minimum and data[0] == 0xBB and data[2] == opcode and reduce(xor, data, 0) == 0
    )


@dataclass(frozen=True, slots=True)
class MusicState:
    """Bed music from ``BB .. 23 04``; the track is one-based, zero for none."""

    playing: bool
    repeat_one: bool
    track: int
    volume: int
    auto_stop: bool
    # The track count, from byte 13 when the reply is long enough to carry it
    # before its checksum; None in a 14-byte reply, whose byte 13 is the checksum.
    total: int | None


def music_state(d: bytes) -> MusicState | None:
    # The handler reads bytes 4-7, 11 and 13 and checks no length itself.
    if not valid(d, 0x23, 14) or d[3] != 4:
        return None
    total = d[13] if len(d) >= 15 else None
    return MusicState(d[4] == 1, d[5] == 1, d[6], d[7], d[11] == 1, total)


def voice_volume(d: bytes) -> int | None:
    """Voice volume from byte 10 of ``BB .. 23 02``, ahead of its checksum."""
    return d[10] if valid(d, 0x23, 12) and d[3] == 2 else None


def bone_conduction_state(d: bytes) -> tuple[bool, int, int] | None:
    """``BB .. A9``: plugged, then the left and right raw switch values."""
    if not valid(d, 0xA9, 7):
        return None
    return d[3] == 1, d[4], d[5]


def qc_sample(d: bytes) -> dict[str, int | None] | None:
    if not valid(d, 0x46, 8):
        return None
    return {
        "status": d[3],
        "port0": d[4],
        "port1": d[5],
        "espDet": d[6],
        "headDuty": d[7] if d[1] >= 10 and len(d) >= 10 else None,
        "footDuty": d[8] if d[1] >= 10 and len(d) >= 10 else None,
    }


def qc_stm32(d: bytes) -> dict[str, int | None] | None:
    if not valid(d, 0x48, 17):
        return None

    def le(n: int) -> int:
        return int.from_bytes(d[n : n + 2], "little")

    return {
        "headHeight": le(3),
        "footHeight": le(7),
        "leftPressureAdc": le(9),
        "rightPressureAdc": le(11),
        "leftPressureStd": d[13],
        "rightPressureStd": d[14],
        "flags": d[15],
        "caps": d[16] if len(d) >= 18 else None,
        "headMax": le(17) if len(d) >= 22 else None,
        "footMax": le(19) if len(d) >= 22 else None,
    }


def qc_wave(d: bytes) -> dict[str, int | dict[str, int]] | None:
    if not valid(d, 0x49, 17):
        return None
    fields = ("min", "max", "mean", "jump", "rev", "periodMs")
    return {
        "status": d[3],
        "head": dict(zip(fields, d[4:10], strict=True)),
        "foot": dict(zip(fields, d[10:16], strict=True)),
    }


def parse_state(d: bytes) -> dict[str, int] | None:
    """Decode bed fields safely, retaining the app's 2305 checksum exception.

    Unlike the app's unchecked indexing, truncated packets are dropped. The
    2301/06 minimum permits the checksum to overlap the last indexed field.
    """
    if len(d) < 4 or d[0] != 0xBB or d[2] != 0x23:
        return None
    sub = d[3]
    if sub == 7:
        # The handler stores these through the Sleep Aid settings setters.
        if len(d) < 15 or reduce(xor, d, 0):
            return None
        return {
            "headGear": d[7],
            "footGear": d[8],
            "musicVolume": d[9],
            "musicTrack": d[10],
            "musicStopMinutes": d[11],
            "musicStopSwitch": d[12],
            "gearTime": d[13],
        }
    definitions = {
        2: (
            11,
            4,
            (
                "inflationHour",
                "inflationMinute",
                "inflationWeek",
                "wakeHour",
                "wakeMinute",
                "wakeWeek",
            ),
        ),
        1: (
            17,
            5,
            (
                "height1",
                "height2",
                "height3",
                "height4",
                "heatLevel",
                "shockSwitch",
                "shockMode",
                "shockTime",
                "leftPressure",
                "rightPressure",
                "lampSwitch",
            ),
        ),
        5: (
            19,
            4,
            (
                "hour",
                "minute",
                "week",
                "headMassage",
                "footMassage",
                "mode",
                "headGear",
                "footGear",
                "selectedMode",
                "relaxationTime",
                "flatTime",
                "sleepHour",
                "sleepMinute",
                "sleepWeek",
                "sleepMode",
            ),
        ),
        6: (
            17,
            4,
            (
                "customSnoreEnabled",
                "customMode",
                "sensitivity",
                "headVib",
                "footVib",
                "headFootMode",
                "headLevel",
                "footLevel",
                "timeCycle",
                "interventionCount",
                "timeAfterVib",
                "timeBeforeSupine",
                "snoreEnabled",
            ),
        ),
        8: (14, 4, ("roomC", "humidity", "waistC", "footC", "waistLevel", "footLevel")),
    }
    if sub not in definitions:
        return None
    minimum, start, keys = definitions[sub]
    if len(d) < minimum or (sub != 5 and reduce(xor, d, 0)):
        return None
    result = dict(zip(keys, d[start : start + len(keys)], strict=True))
    if sub == 1 and len(d) >= 19:
        result["motorMode"] = d[17]
    if sub == 5:
        result["headGear"] //= 2
        result["footGear"] //= 2
    if sub == 8:
        result.update(minutes=int.from_bytes(d[10:12], "little"), seconds=d[12])
    return result


def parse_mpe_settings(data: bytes) -> tuple[str, dict[str, int | bool]] | None:
    """Decode MPE's XOR-checked dispatcher replies, independent of byte 1."""
    if valid(data, 0xA4, 6) and data[3] == 3 and len(data) >= data[4] + 6:
        capability = data[5] if data[4] else 0
        return "capabilities", {
            "protocol_version": data[3], "capability_length": data[4],
            "capability_byte": capability, "vibration_flag": bool(capability & 2),
        }
    if not valid(data, 0x23, 5):
        return None
    sub = data[3]
    if sub == 2 and len(data) >= 12:
        return "inflation_and_wake", {
            "inflationHour": data[4], "inflationMinute": data[5], "inflationWeek": data[6],
            "inflationEnabled": bool(data[6]),
            "wakeHour": data[7], "wakeMinute": data[8], "wakeWeek": data[9],
            "wakeEnabled": bool(data[9]),
        }
    if sub == 5 and len(data) >= 20:
        state = parse_state(data)
        assert state is not None  # Length and subcode are already checked.
        return "wake_and_sleep_timer", {
            **state, "headMassage": data[7] == 1, "footMassage": data[8] == 1,
            "flatAfterWake": 0, "sleepEnabled": bool(data[17]),
        }
    if sub == 8 and len(data) >= 14:
        gears = {0: 0, 1: 1, 3: 2, 4: 3}
        return "heating", {
            "roomC": data[4], "humidity": data[5], "waistC": data[6], "footC": data[7],
            "waistOn": bool(data[8]), "footOn": bool(data[9]),
            "waistLevel": gears.get(data[8], 1), "footLevel": gears.get(data[9], 1),
            "remainingSeconds": int.from_bytes(data[10:12], "little") * 60 + data[12],
        }
    return None
