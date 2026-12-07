"""Dream Sense Bed's saved product keys, distinct from its remote labels."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .. import catalog_json
from ..beds.catalog_buttons import MUSIC_KEYS
from ..codec import richmat as codec
from ..execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities

SCAN_WORDS: Final = ("QRRM", "COOL", "MPE_", "209A", "BED-")
TICK_MS: Final = 100
PROBE_MS: Final = 300
EXPIRY_MS: Final = 500
LIGHT_CLOSE_CODE: Final = 0x75
# The music page for the bed's speaker, shown for products with the music flag
# once the bed answers the music query. Its callbacks send no side.
MUSIC_PAGE: Final = {
    key: (MUSIC_KEYS[code], code)
    for key, code in (
        ("music_play_pause", 0xD7),
        ("music_previous", 0xD2),
        ("music_next", 0xD3),
        ("music_volume_up", 0xD4),
        ("music_volume_down", 0xD5),
        ("music_bluetooth", 0xD8),
        ("music_source", 0xC4),
    )
}
MUSIC_BLUETOOTH: Final = 0xD8
MUSIC_SOURCE: Final = 0xC4
# Switching the source is refused for 2 s after a switch. When Bluetooth audio
# is off it turns it on first, then sends the switch 0.9 s after the press.
MUSIC_SOURCE_GUARD_S: Final = 2.0
MUSIC_SOURCE_DELAY_S: Final = 0.9
ALARM_REFRESH_MS: Final = 200


@dataclass(frozen=True, slots=True)
class Action:
    action: str
    code: int
    save: int | None
    held: bool
    release: bool
    save_delay_ms: int

    @property
    def label(self) -> str:
        return LABELS[self.action]


@dataclass(frozen=True, slots=True)
class DreamSenseProfile:
    product: str
    remote: str
    normal: bool
    controls: tuple[Action, ...]
    alarm: dict[str, int]
    clock: bool
    repeat: bool
    light: bool
    vibration: bool
    side: bool
    split: bool
    execution: ExecutionCapabilities = NO_EXECUTION_CAPABILITIES

    @property
    def key(self) -> str:
        return "dreamsense_" + self.product

    def frame(self, code: int, *, single: bool, side: int = 0, action: str = "") -> bytes:
        return codec.function(code, side, action=action, single=single)


LABELS: Final = {
    "HeadUp": "Head up",
    "HeadDown": "Head down",
    "FootUp": "Feet up",
    "FootDown": "Feet down",
    "HeadAndFootUp": "Head and feet up",
    "HeadAndFootDown": "Head and feet down",
    "LumberUp": "Lumbar up",
    "LumberDown": "Lumbar down",
    "PillowUp": "Pillow up",
    "PillowDown": "Pillow down",
    "TileUp": "Tilt up",
    "TileDown": "Tilt down",
    "FootBoxUp": "Storage lift up",
    "FootBoxDown": "Storage lift down",
    "MotorReset": "Flat",
    "BedLight": "Toggle underbed light",
    "LightBoard": "Toggle light board",
    "MassageHeadInstensityStrengthen": "Head massage intensity step",
    "MassageFootInstensityStrengthen": "Foot massage intensity step",
    "MassageInstensityStrengthen": "Massage intensity step",
    "MassageModeChange": "Massage mode step",
    "MassageModeAllOff": "Massage off",
    "MassageSwitch": "Toggle massage",
    "Massage10MinuteTimer": "Massage 10 min",
    "Massage20MinuteTimer": "Massage 20 min",
    "Massage30MinuteTimer": "Massage 30 min",
    "AntiSnoring": "Anti-snore",
    "ZeroGravity": "Zero gravity",
    "TVPosition": "TV",
    "LoungePosition": "Lounge",
    "CoaxingSleepMode": "Sleep aid",
    "SyncOn": "Synchronization on",
    "SyncOff": "Synchronization off",
    **{f"MemoryPosition{i}": f"Memory {i}" for i in range(1, 5)},
}
ALARM_NAMES: Final = {
    "MotorReset": "flat",
    "ZeroGravity": "zero_g",
    "AntiSnoring": "anti_snore",
    "TVPosition": "tv",
    "LoungePosition": "lounge",
    "CoaxingSleepMode": "sleep_aid",
    **{f"MemoryPosition{i}": f"memory_{i}" for i in range(1, 5)},
}


def _load() -> dict[str, DreamSenseProfile]:
    root = catalog_json.load(Path(__file__).parent, "dreamsense")
    profiles: dict[str, DreamSenseProfile] = {}
    for item in root.items():
        row = item.record(
            "key",
            "remote",
            "normal",
            "controls",
            "alarm",
            "clock",
            "repeat",
            "light",
            "vibration",
            "side",
            "split",
        )
        key = row["key"].text()
        controls = tuple(
            Action(
                action=act["action"].text(),
                code=act["code"].integer(),
                save=None if act["save"].value is None else act["save"].integer(),
                held=act["held"].flag(),
                release=act["release"].flag(),
                save_delay_ms=act["save_delay_ms"].integer(),
            )
            for ctrl in row["controls"].items()
            for act in (ctrl.record("action", "code", "save", "held", "release", "save_delay_ms"),)
        )
        alarm = {k: v.integer() for k, v in row["alarm"].entries().items()}
        profiles[key] = DreamSenseProfile(
            product=key,
            remote=row["remote"].text(),
            normal=row["normal"].flag(),
            controls=controls,
            alarm=alarm,
            clock=row["clock"].flag(),
            repeat=row["repeat"].flag(),
            light=row["light"].flag(),
            vibration=row["vibration"].flag(),
            side=row["side"].flag(),
            split=row["split"].flag(),
        )
    return profiles


PROFILES: Final = _load()


@dataclass(frozen=True, slots=True)
class LightTimer:
    """One stop of the Blue product's light duration slider."""

    option: str
    # The duration the app shows for the stop, in seconds.
    seconds: int
    # What the stop sends.
    wire: int


def _blue_light_timers() -> tuple[LightTimer, ...]:
    """Blue's slider sends its own position, 1800 to 28800 in ten steps.

    The app shows it in whole minutes below an hour and in whole hours from there.
    """
    timers = []
    for position in range(1800, 28801, 2700):
        if position <= 9600:
            shown = int((position - 1800) / 7800 * 1800 + 1800)
        elif position <= 18000:
            shown = int((position - 9600) / 8400 * 10800 + 3600)
        else:
            shown = int((position - 18000) / 10800 * 14400 + 14400)
        hours, minutes = shown // 3600, shown // 60
        timers.append(
            LightTimer(f"{hours} hour" + ("s" if hours > 1 else ""), hours * 3600, position)
            if hours
            else LightTimer(f"{minutes} min", minutes * 60, position)
        )
    return tuple(timers)


BLUE_LIGHT_TIMERS: Final = _blue_light_timers()
CHOICES: Final = {
    key: key.title()
    if p.normal
    else f"Saved product: {key}" + (f" ({p.remote})" if p.remote and p.remote != key else "")
    for key, p in sorted(PROFILES.items(), key=lambda item: (not item[1].normal, item[0]))
}
