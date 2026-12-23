"""TEC MOON and Shindo transport, timings and key frames."""

from __future__ import annotations

from custom_components.adjustable_bed.codec import tec_moon as wire
from custom_components.adjustable_bed.profiles.tec_moon import PROGRAMS, TEC_MOON

from ._common import Block, _block, _table

GUIDE = "docs/beds/tec-moon.md"
_NAMES = {
    "detox": "Detox (P1)",
    "relax": "Relax (P2)",
    "pain_relief": "Pain relief (P3)",
    "lymphatic": "Lymphatic (P4)",
    "muscle_release": "Muscle release (P5)",
}


def bed_types() -> dict[str, tuple[str, ...]]:
    return {"TEC MOON / Shindo": (TEC_MOON.key,)}


def _text(frame: bytes) -> str:
    return f"`{frame.rstrip(bytes(1)).decode()}`"


def _key(name: str) -> str:
    return _text(wire.key(name))


def profile() -> str:
    return _block(
        f"Bed type `{TEC_MOON.key}`. The first part of the Bluetooth name, before the first "
        f"`-`, must be `{TEC_MOON.name_token}` (case-sensitive). A name starting with "
        f"`{TEC_MOON.update_token}-` is a unit in firmware update mode, which is never contacted.",
        _table(
            ("Event", "Timing"),
            (
                ("Next status request while connected", f"{TEC_MOON.poll_s:g} s"),
                ("Longest wait for a reply", f"{TEC_MOON.reply_s:g} s"),
                ("Wait after a heat change", f"{TEC_MOON.heat_settle_s:g} s"),
            ),
        ),
    )


def transport() -> str:
    return _block(
        _table(
            ("Role", "UUID"),
            (
                ("Service", f"`{wire.SERVICE}`"),
                ("Commands, write with response", f"`{wire.WRITE}`"),
                ("Replies, notify", f"`{wire.NOTIFY}`"),
            ),
        )
    )


def commands() -> str:
    return _block(
        "#### Session",
        _table(
            ("Request", "JSON text"),
            (
                ("Read the access ID", _text(wire.GET_ID)),
                ("Present an access ID (example)", _text(wire.check_id("001122AABBCC"))),
                ("Firmware version", _text(wire.VERSION)),
                ("Status", _text(wire.STATUS)),
            ),
        ),
        "#### Massage",
        _table(
            ("Control", "Key", "Held key"),
            (
                ("Massage on or off", _key(wire.ONOFF), "–"),
                *(
                    (
                        _NAMES[name],
                        _key(wire.program(mode, hold=False)),
                        _key(wire.program(mode, hold=True)),
                    )
                    for name, mode in PROGRAMS.items()
                ),
                *(
                    (f"Zone {n}", _key(wire.zone(n, hold=False)), _key(wire.zone(n, hold=True)))
                    for n in wire.ZONES
                ),
                ("Intensity up", _key(wire.INTENSITY_UP), "–"),
                ("Intensity down", _key(wire.INTENSITY_DOWN), "–"),
                ("Speed up", _key(wire.SPEED_UP), "–"),
                ("Speed down", _key(wire.SPEED_DOWN), "–"),
            ),
        ),
        "#### Heat",
        _table(
            ("Control", "Key"),
            (
                ("Next level: low, high, off", _key(wire.HEAT_STEP)),
                ("Off", _key(wire.HEAT_OFF)),
            ),
        ),
    )


BLOCKS: list[Block] = [
    (GUIDE, "tec-moon-profile", profile),
    (GUIDE, "tec-moon-transport", transport),
    (GUIDE, "tec-moon-commands", commands),
]
