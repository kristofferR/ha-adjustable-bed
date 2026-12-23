"""Render the Lenart wall bed's transport, commands and limits."""

from custom_components.adjustable_bed.codec import lenart_wall_bed as codec
from custom_components.adjustable_bed.codec.lenart_wall_bed import Command
from custom_components.adjustable_bed.const import BED_TYPE_LENART_WALL_BED
from custom_components.adjustable_bed.profiles import lenart_wall_bed as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/lenart-wall-bed.md"


def profile() -> str:
    return _block(_table(("Setting", "Value"), [
        ("Bed type", f"`{BED_TYPE_LENART_WALL_BED}`"),
        ("Bluetooth name", f"Exactly `{app.NAME}`"),
        ("Controller version", f"{app.CONTROLLER_VERSION}"),
        ("Event log", f"Up to {app.MAX_EVENTS} records, each read tried {app.EVENT_ATTEMPTS} "
                      f"times {app.EVENT_RETRY_SECONDS * 1000:g} ms apart"),
    ]))


def transport() -> str:
    return _block(f"Service `{codec.SERVICE}`.", _table(("Role", "Characteristic", "Operation"), [
        ("Command", f"`{codec.COMMAND}`", "Write without response"),
        ("Clock", f"`{codec.CLOCK}`", "Write without response"),
        ("State", f"`{codec.STATE}`", "Notify, or indicate"),
        ("Controller version", f"`{codec.VERSION}`", "Read"),
        ("Cycle count", f"`{codec.CYCLES}`", "Read"),
        ("Event log", f"`{codec.EVENTS}`", "Read, one record at a time"),
    ]))


def commands() -> str:
    return _block(_table(("Action", "Command"), [
        (action.name.capitalize(), _hex(codec.command(action))) for action in Command
    ]))


BLOCKS: list[Block] = [
    (GUIDE, "lenart-profile", profile),
    (GUIDE, "lenart-transport", transport),
    (GUIDE, "lenart-commands", commands),
]
