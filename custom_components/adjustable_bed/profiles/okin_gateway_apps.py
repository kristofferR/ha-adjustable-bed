"""Owner-selected DewertOkin gateway app profiles."""

from dataclasses import dataclass, replace
from typing import Final

from ..const import (
    BED_TYPE_BICOFLEX,
    BED_TYPE_RUF_BETTEN_MOTOR,
    BED_TYPE_RUMMEL_REMOTE,
    BED_TYPE_SWISSFLEX,
)

WRITE_UUID: Final = "62741525-52f9-8864-b1ab-3b3a8d65950b"
FEEDBACK_UUID: Final = "62741625-52f9-8864-b1ab-3b3a8d65950b"
INFO_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"
# The receiver's Bluetooth name. Swissflex and Rummel remote write a trimmed
# name of up to NAME_UNITS UTF-16 units to any NAME_WRITE. The smart remote apps
# write it to the settings service when present, otherwise to NAME_WRITE in
# NAME_SERVICE.
NAME_SERVICE: Final = "92111420-72ab-4564-62ef-2a881286a6b0"
NAME_WRITE: Final = "92111422-72ab-4564-62ef-2a881286a6b0"
NAME_UNITS: Final = 30
REFRESH_MS: Final = 90
# Idle writes the 90 ms timer adds after the immediate one at release.
RELEASE_TICKS: Final = 11
ARM_MASK: Final = 0x00010000
ARM_TICKS: Final = 9
SAVE_TICKS: Final = 5
STARTUP_LOCK_TICKS: Final = 10
STARTUP_IDLE_TICKS: Final = 5

INFO_ROLES: Final = {
    f"0000{uuid}-0000-1000-8000-00805f9b34fb": name
    for uuid, name in (
        ("2a29", "manufacturer"),
        ("2a24", "model"),
        ("2a25", "serial"),
        ("2a27", "hardware"),
        ("2a26", "firmware"),
        ("2a28", "software"),
    )
}


@dataclass(frozen=True, slots=True)
class Layout:
    label: str
    motors: tuple[str, ...]
    combined: tuple[int, int]
    slots: int


@dataclass(frozen=True, slots=True)
class GatewayApp:
    name: str
    layouts: dict[str, Layout]
    motion_keys: dict[str, tuple[int, int]]
    memory_keys: tuple[int, ...]
    icon_keys: dict[int, int]
    shortcut_no_release: int | None
    feedback: dict[bytes, tuple[str, str]]
    save_lock_icon: str | None = None
    startup_lock_delay_ms: int | None = None
    release_ticks: int = RELEASE_TICKS
    smart_remote: bool = False
    """The OKIN smart remote code base: the control service picks the frame format,
    an optional settings service reports the range, and feedback is a key mask."""
    default_write_mode: bool = False
    """Android picks the write mode, so a writer may offer both; without response wins."""
    concurrent: bool = False
    """Buttons held together send one frame with all their key bits; letting one go
    leaves the others moving."""
    status_sensors: bool = False
    """Show the light, sync, outlet and child lock states the receiver reports."""

    @property
    def concurrent_controls(self) -> frozenset[str]:
        """Held movement controls that may overlap."""
        if not self.concurrent:
            return frozenset()
        return frozenset(
            f"{motor}_{direction}" for motor in self.motion_keys for direction in ("up", "down")
        )


# swissflex 1.0 (6) and Grand Luxe remote smart 1.0 (6), de.dewertokin.grandluxe.rm4,
# are one app under two names: the same layouts, keys, timing and feedback.
SWISSFLEX: Final = GatewayApp(
    name="Swissflex / Grand Luxe",
    layouts={
        "81": Layout("2 motors (_75)", ("back", "legs"), (0x15, 0x2A), 4),
        "82": Layout("3 motors (_85, head)", ("back", "legs", "head"), (0x15, 0x2A), 4),
        "83": Layout("3 motors (_85, foot)", ("back", "legs", "feet"), (0x55, 0xAA), 4),
        "84": Layout("4 motors (_95)", ("back", "legs", "head", "feet"), (0x55, 0xAA), 4),
    },
    motion_keys={"back": (0x01, 0x02), "legs": (0x04, 0x08), "head": (0x10, 0x20), "feet": (0x40, 0x80)},
    memory_keys=(0x1000, 0x2000, 0x4000, 0x8000),
    icon_keys={13: 0x100, 14: 0x200, 20: 0x20000, 25: 0x8000000, 130000: 0x100},
    shortcut_no_release=130000,
    feedback={
        bytes.fromhex("0700020000"): ("light", "normal"),
        bytes.fromhex("0600020000"): ("light", "red"),
        bytes.fromhex("0710000000"): ("sync", "normal"),
        bytes.fromhex("0610000000"): ("sync", "red"),
        bytes.fromhex("0700000200"): ("plug", "normal"),
        bytes.fromhex("0600000200"): ("plug", "red"),
        bytes.fromhex("0704000000"): ("child_lock", "normal"),
        bytes.fromhex("0604000000"): ("child_lock", "red"),
    },
    save_lock_icon="child_lock",
    startup_lock_delay_ms=1710,
    default_write_mode=True,
    concurrent=True,
    status_sensors=True,
)

RUMMEL_REMOTE: Final = GatewayApp(
    name="Rummel remote",
    layouts={
        "typ2": Layout("2 motors", ("back", "legs"), (0x55, 0xAA), 2),
        "typ3": Layout("3 motors (foot)", ("back", "legs", "feet"), (0x55, 0xAA), 3),
        "typ4": Layout("4 motors", ("back", "legs", "head", "feet"), (0x55, 0xAA), 3),
    },
    motion_keys={"head": (0x10, 0x20), "back": (0x01, 0x02), "legs": (0x04, 0x08), "feet": (0x40, 0x80)},
    memory_keys=(0x1000, 0x2000, 0x4000),
    icon_keys={13: 0x100, 14: 0x200, 20: 0x20000, 25: 0x8000000},
    shortcut_no_release=None,
    feedback={
        bytes.fromhex("0700020000"): ("light", "normal"),
        bytes.fromhex("0600020000"): ("light", "red"),
        bytes.fromhex("0710000000"): ("sync", "normal"),
        bytes.fromhex("0610000000"): ("sync", "red"),
        bytes.fromhex("0700000200"): ("plug", "normal"),
        bytes.fromhex("0600000200"): ("plug", "red"),
        bytes.fromhex("0704000000"): ("lock", "normal"),
        bytes.fromhex("0604000000"): ("lock", "red"),
    },
)

# BicoFlex 2.0 (202), de.dewertokin.BicoFlexRemote. Item numbers only
# change row visibility. The live control service selects the wire format.
BICOFLEX_SAVE: Final = 0x00010000
BICOFLEX_POCKET_LIGHT: Final = 0x00020000
_BICOFLEX_EXTENDED = Layout("Layout 1 (4M)", ("back", "legs", "head", "feet"), (0x55, 0xAA), 4)
_BICOFLEX_BASIC = Layout("Layout 2 (2M)", ("back", "legs"), (0x55, 0xAA), 4)
BICOFLEX: Final = GatewayApp(
    name="BicoFlex (OKIN smart remote)",
    layouts={
        "layout1": _BICOFLEX_EXTENDED,
        "layout2": _BICOFLEX_BASIC,
        **{
            item: replace(layout, label=f"{layout.label} {item}")
            for item, layout in (
                ("88773", _BICOFLEX_BASIC), ("65433", _BICOFLEX_BASIC),
                ("88807", _BICOFLEX_EXTENDED), ("62211", _BICOFLEX_EXTENDED),
                ("88810", _BICOFLEX_EXTENDED), ("63360", _BICOFLEX_EXTENDED),
            )
        },
    },
    motion_keys={"back": (0x01, 0x02), "legs": (0x04, 0x08), "head": (0x10, 0x20), "feet": (0x40, 0x80)},
    memory_keys=(0x1000, 0x2000, 0x4000, 0x8000),
    icon_keys={},
    shortcut_no_release=None,
    feedback={},
    smart_remote=True,
)

# RUF Betten Motor 1.2 (6), de.dewertokin.ruf. Three rows of movement keys and
# nothing else. Its timer adds ten idle writes after the immediate one.
RUF_BETTEN_MOTOR: Final = GatewayApp(
    name="RUF Betten Motor (DewertOkin)",
    layouts={"standard": Layout("Back and legs", ("back", "legs"), (0x55, 0xAA), 0)},
    motion_keys={"back": (0x01, 0x02), "legs": (0x04, 0x08)},
    memory_keys=(),
    icon_keys={},
    shortcut_no_release=None,
    feedback={},
    release_ticks=10,
    smart_remote=True,
    default_write_mode=True,
    concurrent=True,
)

PROFILES: Final = {
    BED_TYPE_SWISSFLEX: SWISSFLEX,
    BED_TYPE_RUMMEL_REMOTE: RUMMEL_REMOTE,
    BED_TYPE_BICOFLEX: BICOFLEX,
    BED_TYPE_RUF_BETTEN_MOTOR: RUF_BETTEN_MOTOR,
}
LAYOUT_CHOICES: Final = {
    bed_type: {key: layout.label for key, layout in app.layouts.items()}
    for bed_type, app in PROFILES.items()
}


def receiver_confirmation(bed_type: str, layout: str, address: str) -> str:
    """Bind the owner's confirmation to the selected app, layout and peer."""
    return f"{bed_type}:{layout}:{address.upper()}"
