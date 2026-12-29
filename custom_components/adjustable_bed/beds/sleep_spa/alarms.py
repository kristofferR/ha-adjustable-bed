"""Sleep Spa alarm profiles and the receiver's saved slot records."""

from __future__ import annotations

from ...alarm import ALARM_LIGHT_COLORS, AlarmCapability, AlarmRequest
from ...codec import okin_5a, okin_nframe

_POSITION = {"none": 0x63, "anti_snore": 4, "flat": 0}
_LIGHT = dict(zip(ALARM_LIGHT_COLORS, range(8), strict=True))
_NORMAL = {"off": 0, "level_1": 1, "level_2": 2, "level_3": 3}
_SONIC = {
    "normal_1": 1, "normal_2": 2, "normal_3": 3,
    "acoustic_1": 4, "acoustic_2": 5, "acoustic_3": 6,
}
_ORDINARY = {
    "memory_1": 5, "zero_g": 1, "reading": 2, "tv": 3, "anti_snore": 4,
    "memory_2": 6, "light": 7, "massage": 8, "flat": 9,
}
_EMPTY = bytes.fromhex("00 63 63 63 63 63 01 00 00")


def advanced_capability(
    *, basic: bool, wake_only: bool, alternate_music: bool,
) -> AlarmCapability:
    sounds = ("none", "music_1", "music_2") if alternate_music else ("none", "music_3")
    return AlarmCapability(
        wake_actions=tuple(_POSITION),
        first_slot=2 if wake_only else 1,
        slots=2,
        durations=(10, 20, 30),
        light_colors=tuple(_LIGHT)[:2] if basic else tuple(_LIGHT),
        massage_modes=tuple(_NORMAL if basic else _SONIC),
        sounds=() if basic else sounds,
        confirm_actions=frozenset({"anti_snore", "flat"}),
        live_check=True,
    )


ORDINARY = AlarmCapability(
    wake_actions=tuple(_ORDINARY),
    confirm_actions=frozenset(_ORDINARY.keys() - {"light", "massage"}),
    live_check=True,
)


def advanced_setting(
    request: AlarmRequest, slot: int, reported: bytes | None, *, basic: bool,
) -> bytes:
    if request.enabled:
        fields = (
            0xFF, _POSITION[request.wake_action], _LIGHT.get(request.light_color or "", 0x63),
            _SONIC.get(request.massage_mode or "", 0x63),
            {"music_1": 1, "music_2": 2, "music_3": 3}.get(request.sound, 0x63),
            _NORMAL.get(request.massage_mode or "", 0x63) if basic else 0,
            (request.duration or 10) // 10, request.hour, request.minute,
        )
    else:
        fields = tuple(reported if reported is not None else _EMPTY)
    return okin_5a.alarm_setting(0x15 + slot, fields, enabled=request.enabled)


def advanced_report_fields(data: bytes) -> bytes:
    """Normalize the saved alarm's decoded enum values before a disable write."""
    repeat, position, light, sonic, music, massage, duration, hour, minute = data
    return bytes((
        repeat,
        position if position <= 6 else 0x63,
        light if light <= 7 else 0x63,
        sonic if 1 <= sonic <= 6 else 0x63,
        music,
        massage if massage <= 3 else 0x63,
        duration if 1 <= duration <= 3 else 1,
        hour,
        minute,
    ))


def ordinary_setting(request: AlarmRequest, reported: bytes | None) -> bytes:
    if request.enabled:
        state = (0xFF, _ORDINARY[request.wake_action], request.hour, request.minute)
    else:
        repeat, position, hour, minute = reported if reported is not None else bytes(4)
        state = (repeat, position if position <= 9 else 0, hour, minute)
    return okin_nframe.alarm((*state, 0, int(request.enabled), 0xA5))
