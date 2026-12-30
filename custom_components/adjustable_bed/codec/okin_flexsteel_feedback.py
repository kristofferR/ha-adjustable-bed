"""Read-only feedback from Flexsteel Pulse's conditional Okin receivers."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from . import okin_cb37, okin_seating

type Fields = dict[str, object]
type Feedback = dict[str, Fields]

_WAKE: Final = (
    "none",
    "zero_gravity",
    "lounge",
    "tv",
    "anti_snore",
    "memory_1",
    "memory_2",
    "light",
    "massage",
    "flat",
)
_PRESETS: Final = ("flat", *_WAKE[1:7])
_PALETTE: Final = (0xFFFFFF, 0xFF0000, 0xFFA500, 0xFFFF00, 0x00FF00, 0x0000FF, 0x800080)
_EQ_BANDS: Final = (32, 64, 125, 250, 500, 1000, 2000, 4000)
_POSITION_OFFSETS: Final = (4, 6, 8, 10, 5, 7)
_PERIPHERALS: Final = {
    1: "wired_voice",
    2: "sleep_monitor",
    3: "wifi",
    4: "xiaomi_wifi",
    5: "air_massage",
    6: "samsung_iot",
    7: "sonic_massage",
    8: "temperature_humidity",
}


def _enum(values: tuple[str, ...], index: int) -> str:
    return values[index] if index < len(values) else "none"


def _word(data: bytes, index: int) -> int:
    return int.from_bytes(data[index : index + 2], "big")


def _alarm(slot: int, repeat: int, hour: int, minute: int, enabled: bool) -> Fields:
    return {"slot": slot, "repeat": repeat, "hour": hour, "minute": minute, "enabled": enabled}


def cb24(data: bytes) -> Feedback:
    """Decode the Dot bed's unsolicited light, massage and alarm reports."""
    if len(data) < 16 or data[0] != 0xA5:
        return {}
    match data[1]:
        case 0x0B | 0xB0:
            result: Feedback = {"light": {"on": bool(data[13] & 1)}}
            if data[1] == 0x0B:
                raw = _word(data, 4)
                timer = (raw + 599) // 600 if raw <= 1800 else 0
                result["massage"] = {
                    "on": bool(timer),
                    "timer_level": timer,
                    "mode": data[6],
                    "head": (data[7] + 1) // 2,
                    "foot": (data[8] + 1) // 2,
                }
            return result
        case 0x0C if len(data) >= 17:
            alarm = _alarm(0, data[4], data[6], data[7], bool(data[8]))
            return {"alarm_0": {**alarm, "wake": _enum(_WAKE, data[5])}}
    return {}


def _palette_distance(first: int, second: int) -> int:
    return sum(((first >> shift & 255) - (second >> shift & 255)) ** 2 for shift in (0, 8, 16))


def _star_massage(data: bytes, *, base: bool) -> Feedback:
    head, foot = data[11] & 15, data[11] >> 4
    result: Feedback = {
        "sonic": {
            "on": bool(head and foot),
            "type": int(bool(data[8] & 15)),
            "mode": data[6] >> 4,
            "frequency": {5: 30, 9: 40}.get(data[12], 50) if head or foot else 0,
            "time": _word(data, 9) if head or foot else 0,
            "head": head,
            "foot": foot,
        }
    }
    if not base:
        return result
    head, foot = data[7] & 15, data[7] >> 4
    color_code = data[14] & 15
    rgb_mode = color_code > 7
    if rgb_mode:
        rgb = int.from_bytes(data[16:19], "big")
        color_index = min(range(len(_PALETTE)), key=lambda i: _palette_distance(rgb, _PALETTE[i]))
    else:
        rgb = _PALETTE[max(0, color_code - 1)]
        color_index = color_code
    result["massage"] = {
        "on": bool(head or foot),
        "time": _word(data, 4),
        "mode": data[6] & 15,
        "head": max(0, head - 1),
        "foot": max(0, foot - 1),
    }
    result["light"] = {
        "mode": data[15] >> 4,
        "on": bool(color_code),
        "brightness": data[14] >> 4,
        "color_index": color_index,
        "rgb": rgb,
        "rgb_color_mode": int(rgb_mode),
    }
    return result


def _star_alarms(data: bytes, *, one_slot: bool, compact: bool, advanced: bool) -> Feedback:
    result: Feedback = {}
    if compact and len(data) >= 17:
        for slot, start in enumerate((4,) if one_slot else (4, 11)):
            repeat, wake, hour, minute, _, enabled = data[start : start + 6]
            result[f"alarm_{slot}"] = {
                **_alarm(slot, repeat, hour, minute, bool(enabled)),
                "wake": _enum(_WAKE, wake),
            }
    if advanced and len(data) >= 25:
        for slot, start in enumerate((3, 13)):
            repeat, preset, light, sonic, music, massage, duration, hour, minute = data[
                start : start + 9
            ]
            result[f"advanced_alarm_{slot}"] = {
                **_alarm(slot, repeat, hour, minute, bool(data[13 if slot == 0 else 24])),
                "preset": _enum(_PRESETS, preset),
                "light": _enum(
                    ("off", "white", "red", "orange", "yellow", "green", "blue", "purple"), light
                ),
                "sonic": _enum(
                    ("none", "normal_1", "normal_2", "normal_3", "sonic_1", "sonic_2", "sonic_3"),
                    sonic,
                ),
                "music": "random" if music == 0 else "none" if music == 99 else music,
                "massage": _enum(("off", "intensity_1", "intensity_2", "intensity_3"), massage),
                "duration_minutes": {1: 10, 2: 20, 3: 30}.get(duration, 10),
            }
    return result


def _signed(value: int, flags: int, bit: int) -> int:
    return value if flags & (1 << bit) else -value


def _f23_audio(data: bytes) -> Feedback:
    noise = {1: "pink", 2: "white", 3: "brown"}.get(data[3] & 15, "none")
    result: Feedback = {"noise": {"type": noise, "volume": min(data[4], 5)}}
    if len(data) >= 23:
        result["audio_source"] = {
            "source": "usb" if data[11] & 2 else "bluetooth" if noise == "none" else "internal",
            "usb_track": data[22],
        }
        result["equalizer"] = {
            "bands": {
                str(hz): _signed((data[14 + i // 2] >> (4 * (i % 2))) & 15, data[13], i)
                for i, hz in enumerate(_EQ_BANDS)
            },
            "low": _signed(data[19] & 15, data[18], 0),
            "high": _signed(data[19] >> 4, data[18], 7),
            "cutoff": data[20],
            "preset": {1: "pop", 2: "classical", 3: "rock", 5: "jazz", 6: "relax", 7: "game"}.get(
                data[21], "none"
            ),
        }
    return result


@dataclass(frozen=True, slots=True)
class Positions:
    values: tuple[int, ...]
    stopped: bool


def cb25_positions(data: bytes) -> Positions | None:
    if len(data) < 18 or data[:2] != b"\xa5\x0d":
        return None
    return Positions(tuple(min(data[offset], 100) for offset in _POSITION_OFFSETS), data[17] == 0)


def cb25(
    data: bytes, *, model: str, f23: bool, star_code: bool, version: int, duplicate: bool
) -> Feedback:
    """Apply the base and subclass notification paths in their observed order."""
    if model == "cb254257" and len(data) >= 6 and data[:3] == b"\x5a\xbc\x10":
        name, motors = {1: ("USDMQAH", 4), 2: ("XBUQ", 3), 3: ("M26-965A", 3)}.get(data[3], ("", 4))
        return {"model": {"name": name, "motors": motors}}
    if len(data) < 2 or data[0] != 0xA5:
        return {}
    match data[1]:
        case 0x0B if len(data) >= 20:
            return _star_massage(data, base=not duplicate)
        case 0x0C:
            return _star_alarms(
                data,
                one_slot=star_code,
                compact=not f23,
                advanced=f23 or model == "cb254202" and 150 <= version < 200,
            )
        case 0x0E if f23 and len(data) >= 22:
            return _f23_audio(data)
        case 0x0F if model == "kneading" and len(data) >= 8:
            return {
                "kneading": {
                    "demo_supported": data[3] == 1,
                    "on": data[4] == 1,
                    "mode": min(2, data[5]),
                    "time": _word(data, 6),
                }
            }
    return {}


def cb37_page(data: bytes) -> tuple[int, int, Fields] | None:
    if (notice := okin_cb37.configuration_notice(data)) is None:
        return None
    page, mask = notice
    if page in (0, 1):
        return (
            page,
            mask,
            {
                "motors": data[8],
                "hall": data[9],
                "soft_start": data[10],
                "massage_count": data[11] & 15,
                "alarm_count": data[11] >> 4,
                "light": {1: "plain", 2: "rgb"}.get(data[12] & 3, "none"),
            },
        )
    end = min(len(data) - 1, 9 + 2 * data[8])
    return (
        page,
        mask,
        {
            "peripherals": [
                _PERIPHERALS.get(int.from_bytes(data[offset : offset + 2], "little"), "unknown")
                for offset in range(9, end, 2)
                if offset + 2 <= len(data)
            ]
        },
    )


def cb37_optional(data: bytes, capabilities: Fields) -> Feedback:
    match data[3:5]:
        case b"\x01\x03" if len(data) >= 7:
            return {"memory": {"confirmation": data[6]}}
        case b"\x01\x04" | b"\x01\x05" if len(data) >= 7 and capabilities.get("motors"):
            return {"memory": {"last_event": "reset" if data[4] == 4 else "saved"}}
        case b"\x02\x81" if len(data) >= 7 and capabilities.get("massage_count"):
            return {"massage": {"on": bool(data[6])}}
        case b"\x03\x81" if len(data) >= 15 and capabilities.get("alarm_count"):
            slot = data[6]
            return {
                f"alarm_{slot}": {
                    **_alarm(slot, data[7], data[10], data[11], data[9] == 1),
                    "wake": "none",
                }
            }
        case b"\x04\x81" if len(data) >= 12 and capabilities.get("light") == "rgb":
            match data[6]:
                case 0:
                    return {"light": {"mode": "plain", "on": data[7] == 1}}
                case 2:
                    return {"light": {"mode": "rgb", "on": True, "color_index": data[7]}}
                case 3:
                    return {
                        "light": {
                            "mode": "rgb",
                            "on": True,
                            "rgb": list(data[8:11]),
                            "brightness": data[11],
                        }
                    }
    return {}


def dot_air_reports(data: bytes) -> Iterator[okin_seating.Report]:
    """The secondary parser bounds records by the notification's actual length."""
    if len(data) < 10 or data[:2] != b"\xa5\x5a":
        return
    if data[5:7] == b"\x01\xf0":
        yield from okin_seating.parse_broadcast(data).records
    else:
        yield okin_seating.Report(data[3], data[5], data[6], data[7], data[8:])


def dot_air(row: okin_seating.Report) -> tuple[str, Fields] | None:
    groups = {3: ("light", 4), 4: ("cup_light", 4), 6: ("rgb_light", 7), 16: ("leg_massage", 5)}
    if row.address not in (1, 2, 0xFF) or row.group not in groups:
        return None
    name, minimum = groups[row.group]
    maximum_opcode = 1 if row.nested else 7 if row.group == 6 else 6
    if not 1 <= row.opcode <= maximum_opcode or len(row.payload) < minimum:
        return None
    on, duration, remaining, level = row.payload[:4]
    fields: Fields = {"on": on == 1, "duration": duration, "remaining": min(duration, remaining)}
    if row.group == 6:
        channels = row.payload[3:6]
        fields.update(
            on=bool(on),
            mode={1: "steady", 2: "breath", 3: "music"}.get(on, "off"),
            rgb=[min(255, (value * 255 + 50) // 100) for value in channels],
            brightness=max(channels),
            preset=row.payload[6],
        )
    elif row.group == 16:
        fields.update(intensity=level, mode=row.payload[4])
    else:
        fields["brightness"] = level
    return name, fields


def palliser_rgb(data: bytes, previous_preset: object) -> Fields | None:
    if len(data) < 15:
        return None
    online = data[14] != 0xFF
    return {
        "online": online,
        "on": online and bool(data[13]),
        "remaining_seconds": min(data[6], 23) * 3600 + min(data[7], 59) * 60,
        "rgb": list(data[10:13]),
        "brightness": data[13] if online else 0,
        "preset": data[14] if online else previous_preset,
    }
