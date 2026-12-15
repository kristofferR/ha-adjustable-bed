"""The myisense base profile and the separate chamber pump."""

from custom_components.adjustable_bed.beds.myisense.session import BASE_ROLES
from custom_components.adjustable_bed.codec import keeson
from custom_components.adjustable_bed.codec import myisense as wire
from custom_components.adjustable_bed.profiles import myisense as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/myisense.md"


def setup() -> str:
    names = " or ".join(f"`{name}`" for name in app.BASE_NAMES)
    return _block(
        f"A Bluetooth name containing {names} is a case-sensitive hint. "
        "Select the receiver manually if its name differs.",
        _table(
            ("Layout", "Receivers"),
            ((label, "Two" if key in app.PAIRED else "One") for key, label in app.LAYOUTS.items()),
        ),
        _table(
            ("Service", "Characteristic", "Required property"),
            ((f"`{service}`", f"`{uuid}`", prop) for service, uuid, prop in BASE_ROLES),
        ),
    )


def base() -> str:
    return _block(
        _table(
            ("Control", "Write with response"),
            ((name, _hex(keeson.frame(word))) for name, word in app.WORDS.items()),
        ),
        f"Held movement repeats every {app.INTERVAL_MS} ms. Stop ends repetition without an extra write.",
    )


def status() -> str:
    return _block(
        _table(
            ("Length", "Byte 14 with bit 5 set"),
            (
                (str(size), "Drop and remember the second frame" if check else "Light on")
                for size, check in app.STATUS_LAYOUTS
            ),
        )
    )


def profiles() -> str:
    profile = app.PUMP
    return _block(
        _table(
            ("Side", "Firmness", "Favorites", "First poll", "Poll interval"),
            (
                (
                    side.capitalize(),
                    f"{profile.minimum}–{profile.maximum}",
                    str(profile.slots),
                    f"{profile.first_poll * 1000:g} ms",
                    f"{profile.poll * 1000:g} ms",
                )
                for side in wire.READ
            ),
        )
    )


def transports() -> str:
    return _block(
        f"Pump service `{wire.PUMP_SERVICE}`.",
        _table(
            ("Role", "Characteristic", "Operation"),
            (
                *(
                    (f"{side.capitalize()} target", f"`{uuid}`", "Write with response")
                    for side, uuid in wire.WRITE.items()
                ),
                *(
                    (f"{side.capitalize()} firmness", f"`{uuid}`", "Read")
                    for side, uuid in wire.READ.items()
                ),
                ("Status", f"`{wire.PUMP_STATUS}`", "Read"),
                ("Stop", f"`{wire.PUMP_STOP}`", "Write with response"),
            ),
        ),
    )


def commands() -> str:
    return _block(
        _table(
            ("Operation", "Byte"),
            (
                *(
                    (f"Set either chamber to {value}", _hex(wire.pressure(value)))
                    for value in (app.PUMP.minimum, 55, app.PUMP.maximum)
                ),
                ("Stop", _hex(wire.stop(disconnect=False))),
                ("Disconnect", _hex(wire.stop(disconnect=True))),
            ),
        )
    )


BLOCKS: tuple[Block, ...] = (
    ("docs/beds/keeson.md", "keeson-myisense-setup", setup),
    ("docs/beds/keeson.md", "keeson-myisense", base),
    ("docs/beds/keeson.md", "keeson-myisense-status", status),
    (GUIDE, "myisense-profiles", profiles),
    (GUIDE, "myisense-transports", transports),
    (GUIDE, "myisense-commands", commands),
)
