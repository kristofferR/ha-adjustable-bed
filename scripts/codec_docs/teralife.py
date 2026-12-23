"""Teralife transport, commands and reports for the bed guide."""

from custom_components.adjustable_bed.codec import teralife as wire
from custom_components.adjustable_bed.profiles.teralife import TERALIFE

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/teralife.md"


def profile() -> str:
    return _block(
        f"Bed type `{TERALIFE.key}`. The Bluetooth name must be exactly `{TERALIFE.name}`, "
        "including the capital letter."
    )


def transport() -> str:
    return _block(
        _table(
            ("Operation", "Service", "Characteristic"),
            (
                (operation, f"`{wire.SERVICE}`", f"`{wire.CHARACTERISTIC}`")
                for operation in ("Command, write without response", "Report, notify")
            ),
        )
    )


def commands() -> str:
    low, high = wire.LEVELS[0], wire.LEVELS[-1]
    levels = (
        (
            f"{setting.name.capitalize()} {value}",
            *(_hex(wire.level(setting, side, value)) for side in wire.SIDES),
        )
        for setting in wire.Setting for value in (low, high)
    )
    return _block(
        _table(("Setting", "Side A", "Side B"), levels),
        _table(
            ("Only this zone on", "Side A", "Side B"),
            (
                (str(zone), *(_hex(wire.zones(wire.zone_bit(side, zone))) for side in wire.SIDES))
                for zone in wire.ZONES
            ),
        ),
        _table(
            ("Button", "Side A", "Side B", "Both sides"),
            (
                ("Power on", *[_hex(wire.POWER_ON)] * 3),
                ("Power off", *(_hex(wire.power_off(t)) for t in ("a", "b", "both"))),
                ("Timer", *(_hex(wire.timer(t)) for t in ("a", "b", "both"))),
            ),
        ),
        _table(
            ("Quantilife", "Bytes"),
            (("On", _hex(wire.quantilife(True))), ("Off", _hex(wire.quantilife(False)))),
        ),
    )


BLOCKS: list[Block] = [
    (GUIDE, "teralife-profile", profile),
    (GUIDE, "teralife-transport", transport),
    (GUIDE, "teralife-commands", commands),
]
