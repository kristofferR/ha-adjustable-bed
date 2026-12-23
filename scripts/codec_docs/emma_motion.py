"""Emma Motion channels, commands and reports."""

from custom_components.adjustable_bed.codec import emma_motion as wire
from custom_components.adjustable_bed.profiles import emma_motion as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/emma-motion.md"
_VERSIONS = (app.V1, app.V2)


def _short(uuid: str) -> str:
    return f"`{uuid[4:8]}`"


def transports() -> str:
    return _block(
        f"Every characteristic is in service `{wire.SERVICE}`. The tables use the four digits "
        "that differ.",
        _table(
            ("Characteristic", "Role", "Hardware"),
            (
                (_short(wire.STATE), "State, notify", "Both"),
                (_short(wire.ERROR), "Fault, notify", "Both"),
                (_short(wire.SETUP), "Requests and answers, write and indicate", "Both"),
                (_short(wire.LEVEL), "Firmness, write", "Both"),
                (_short(wire.SMART_MODE_V1), "Smart mode, write", "V1"),
                (_short(wire.RESET_V1), "Factory reset, write", "V1"),
                (_short(wire.REMOVE_DEVICES_V1), "Remove other devices, write", "V1"),
            ),
        ),
    )


def commands() -> str:
    def command(action: app.Command) -> str:
        return f"{_hex(action.data)} to {_short(action.characteristic)}"

    return _block(
        _table(
            ("Action", *(f"Hardware {hardware.name}" for hardware in _VERSIONS)),
            [
                *(
                    (
                        f"{zone.capitalize()} one step {'firmer' if firmer else 'softer'}",
                        *(
                            command(app.Command(wire.LEVEL, wire.level_step(zone, firmer=firmer)))
                            for _ in _VERSIONS
                        ),
                    )
                    for zone in wire.ZONES
                    for firmer in (False, True)
                ),
                ("Toggle smart mode", *(command(h.smart_mode) for h in _VERSIONS)),
                ("Factory reset", *(command(h.reset) for h in _VERSIONS)),
                ("Remove other paired devices", *(command(h.remove_devices) for h in _VERSIONS)),
                (
                    "Read model and firmware",
                    *(command(app.Command(wire.SETUP, wire.INVENTORY_REQUEST)) for _ in _VERSIONS),
                ),
            ],
        ),
    )


def reports() -> str:
    return _block(
        _table(
            ("State byte", "Meaning"),
            (
                ("0", "`01` when smart mode is on"),
                ("1", ", ".join(f"`{i:02X}` {name}" for i, name in enumerate(wire.POSTURES))),
                ("2, 3", f"Shoulder firmness now and target, 0 to {wire.LEVELS[-1]}"),
                ("4, 5", f"Hip firmness now and target, 0 to {wire.LEVELS[-1]}"),
                ("6", "`01` while calibrating"),
            ),
        ),
        _table(
            ("Fault", "Meaning"),
            (
                (f"`{code:02X}`", name.replace("_", " ").capitalize())
                for code, name in enumerate(wire.ERRORS)
            ),
        ),
    )


BLOCKS: list[Block] = [
    (GUIDE, f"emma-motion-{fn.__name__}", fn) for fn in (transports, commands, reports)
]
