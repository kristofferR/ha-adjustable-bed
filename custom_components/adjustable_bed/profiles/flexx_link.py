"""Product choices and direct BLE controls from FLEXX LINK 1.0.0."""

from dataclasses import replace
from typing import Final

from ..codec.richmat import TransportKey, record_20_len
from .dreamsense import Action, DreamSenseProfile

TRANSPORTS: Final[tuple[TransportKey, ...]] = ("n1", "w1", "w2", "w3", "w4", "w5")
ALARM_SLOTS: Final = 7
LIGHT_TIMER_SECONDS: Final = tuple(range(0, 901, 60))
MUSIC_BUTTONS: Final = {
    "music_previous": ("Previous track", 0xD2),
    "music_next": ("Next track", 0xD3),
    "music_volume_up": ("Volume up", 0xD4),
    "music_volume_down": ("Volume down", 0xD5),
    "music_play_pause": ("Play or pause", 0xD7),
}
COLORS: Final = {
    "yellow": (255, 255, 0),
    "green": (0, 255, 0),
    "sky_blue": (0, 127, 255),
    "blue": (0, 0, 255),
    "violet": (139, 0, 255),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "orange": (255, 165, 0),
}


def _hold(name: str, code: int) -> Action:
    return Action(name, code, None, held=True, release=True, save_delay_ms=0)


def _tap(name: str, code: int, save: int | None = None) -> Action:
    return Action(name, code, save, held=False, release=False, save_delay_ms=0)


def _massage_step(name: str, code: int) -> Action:
    return Action(name, code, None, held=False, release=True, save_delay_ms=0)


_HEAD_FOOT = (
    _hold("HeadUp", 0x24),
    _hold("HeadDown", 0x25),
    _hold("FootUp", 0x26),
    _hold("FootDown", 0x27),
)
_LUMBAR = (_hold("LumberUp", 0x3F), _hold("LumberDown", 0x40))
_BED_CONTROLS = (_tap("MotorReset", 0x31), _tap("BedLight", 0x3C))
_MASSAGE = (
    _massage_step("MassageHeadInstensityStrengthen", 0x4C),
    _massage_step("MassageFootInstensityStrengthen", 0x4E),
    _massage_step("MassageModeChange", 0x48),
    _massage_step("MassageModeAllOff", 0x5E),
    _massage_step("Massage10MinuteTimer", 0x5F),
    _massage_step("Massage20MinuteTimer", 0x63),
    _massage_step("Massage30MinuteTimer", 0x61),
)
_PRESETS = (
    _tap("ZeroGravity", 0x45, 0x66),
    _tap("MemoryPosition1", 0x2E, 0x2B),
    _tap("CoaxingSleepMode", 0x86),
)


def _profile(
    product: str,
    controls: tuple[Action, ...],
    *,
    alarm: dict[str, int] | None = None,
    light: bool = False,
) -> DreamSenseProfile:
    return DreamSenseProfile(
        product=product,
        remote=product,
        normal=True,
        controls=controls + _MASSAGE,
        alarm=alarm or {},
        clock=alarm is not None,
        repeat=alarm is not None,
        light=light,
        vibration=False,
        side=False,
        split=False,
    )


_QSRN = _profile(
    "QSRN",
    _HEAD_FOOT + _LUMBAR + _BED_CONTROLS + (_tap("LightBoard", 0x50),) + _PRESETS,
    light=True,
)
PROFILES: Final = {
    "RFRN": _profile(
        "RFRN",
        _HEAD_FOOT + _LUMBAR + _BED_CONTROLS + (_tap("AntiSnoring", 0x46, 0x69),) + _PRESETS,
        alarm={"AntiSnoring": 0x46, "ZeroGravity": 0x45, "MemoryPosition1": 0x2E},
    ),
    "S5RN": _profile(
        "S5RN",
        _HEAD_FOOT
        + (_hold("HeadAndFootUp", 0x29), _hold("HeadAndFootDown", 0x2A))
        + _BED_CONTROLS
        + (_tap("LoungePosition", 0x59, 0x65), _tap("TVPosition", 0x58, 0x64))
        + _PRESETS,
    ),
    "QSRN": _QSRN,
    "QSRN-SH": replace(_QSRN, product="QSRN-SH", side=True),
}
CHOICES: Final = {
    "RFRN": "RFRN",
    "S5RN": "S5RN",
    "QSRN": "QSRN (Standard)",
    "QSRN-SH": "QSRN (Split Head)",
}
MUSIC_VARIANTS: Final = frozenset(("QSRN", "QSRN-SH"))


def repeat_alarm(slot: int, hour: int, minute: int, mode: int, repeat: int) -> bytes:
    """Program a repeat record with Link's weekday and enable bits last."""
    return record_20_len(5, 1, 1, (slot, 0, hour, minute, mode, repeat))
