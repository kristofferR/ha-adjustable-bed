"""Ergo Wellness 1.0.0 (2), the inline remote and local setting writes."""

from __future__ import annotations

from typing import Final

from ..codec import keeson as codec

SCAN_NAME: Final = "KSWF19S"
BED_ID_PREFIX: Final = "KSWF"
HOLD_MS: Final = 200
TAP_MS: Final = 1000
CONNECT_WAIT: Final = 0.3
INDICATION_WAIT: Final = 0.1
APP_MTU: Final = 260
APP_SPLIT_BYTES: Final = 260

HELD: Final = {
    "head_up": 0x01,
    "head_down": 0x02,
    "foot_up": 0x04,
    "foot_down": 0x08,
    "head_out": 0x10,
    "head_in": 0x20,
    "waist_out": 0x40,
    "waist_in": 0x80,
}
CLICK: Final = {
    "head_massage": 0x800,
    "massage_clock": 0x200,
    "foot_massage": 0x400,
    "light": 0x20000,
    "memory_1": 0x2000,
    "zero_g": 0x1000,
    "memory_2": 0x4000,
    "memory_3": 0x10000,
    "flat": 0x8000000,
}
TIMED_MODES: Final = {"circulation": 0x20000000, "sleep": 0x10000000, "relax": 0x08020000}
DURATIONS: Final = {"massage": (8, 16, 60), "motion_light": (9, 17, 30)}


def known_bed_id(value: object) -> str | None:
    """Keep the supplied ID verbatim after checking the app's ID prefix."""
    if (
        isinstance(value, str)
        and value.startswith(BED_ID_PREFIX)
        and value.strip() not in (BED_ID_PREFIX, SCAN_NAME)
        and value.isprintable()
    ):
        return value
    return None


def matches_id(device_id: str, advertised_name: str | None) -> bool:
    return bool(
        advertised_name
        and not advertised_name.lower().startswith("smart_dfu")
        and device_id in advertised_name
    )


def remote_frame(action: str, device_id: str) -> bytes:
    """Encode the separate held, click, release and timed-mode envelopes."""
    if action in TIMED_MODES:
        fields: dict[str, int | str] = {"key": f"{TIMED_MODES[action]:08x}", "km": 2}
    else:
        if action in HELD:
            word, ctrm, keykt, km = HELD[action], 0, 1, 5
        elif action == "release":
            word, ctrm, keykt, km = 0, 0, 0, 1
        else:
            word, ctrm, keykt, km = CLICK[action], 1, 0, 1
        fields = {"ctrm": ctrm, "key": f"{word:08x}", "keykt": keykt, "km": km}
    return codec.json_packet(2, fields, device_id, gson=True)


def duration_frame(setting: str, minutes: int, device_id: str) -> bytes:
    """Convert the chosen whole minute to the app's wire seconds."""
    code, command, maximum = DURATIONS[setting]
    if type(minutes) is not int or not 1 <= minutes <= maximum:
        raise ValueError("Duration outside the app's range")
    return codec.json_packet(
        code,
        {"bright": 0, "cmd": command, "dummy": 0, "key": "00000000", "massagT": 60 * minutes},
        device_id,
        gson=True,
    )


def brightness_frame(progress: int, device_id: str) -> bytes:
    """Encode the app's inverted, truncated slider value without changing power."""
    if type(progress) is not int or not 0 <= progress <= 100:
        raise ValueError("Brightness outside the app's range")
    return codec.json_packet(
        10,
        {
            "B": 0,
            "G": 0,
            "R": 0,
            "bright": 255 - 5 * progress // 2,
            "cmd": 187,
            "dummy": 0,
            "key": "00000000",
        },
        device_id,
        gson=True,
    )
