"""Air-Pedic route, transport and command tables."""

from custom_components.adjustable_bed.codec import air_pedic as air
from custom_components.adjustable_bed.profiles.air_pedic import (
    BASES,
    OCTETS,
    PROFILES,
    ROUTES,
    XOR,
    base_frame,
)
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/air-pedic.md"


def bed_types() -> dict[str, tuple[str, ...]]:
    return dict.fromkeys(PROFILES, ("air_pedic",))


def profiles() -> str:
    return _block(
        _table(
            ("Route", "Choose", "Motion"),
            (
                (key, label, ", ".join(PROFILES[key].axes) if key in BASES else "Firmness only")
                for key, label in ROUTES.items()
            ),
        )
    )


def transports() -> str:
    return _block(
        _table(
            ("Route", "Control service", "Primary write", "Notification candidates in order"),
            (
                (
                    key,
                    f"`{p.service}`",
                    f"`{p.write}`",
                    "<br>".join(
                        f"`{service}` / `{uuid}`" if service != p.service else f"`{uuid}`"
                        for service, uuid in p.notifications
                    ),
                )
                for key, p in PROFILES.items()
            ),
        )
    )


def commands() -> str:
    rows = []
    for ports in (2, 4):
        rows.append((str(ports), "Both", "Ports", _hex(air.anm(ports, air.PORTS))))
        for side in air.SIDES:
            for name, op in (
                ("Pressure", air.PRESSURE),
                ("Reserve", air.RESERVE),
                ("Stop", air.STOP),
            ):
                rows.append((str(ports), side, name, _hex(air.anm(ports, op, side))))
            for current in (15, 25) if ports == 2 else (15,):
                packet = air.anm_target(
                    ports, side, air.Pressure(20, 10), air.Pressure(current, 10)
                )
                rows.append((str(ports), side, f"Middle {current} to 20", _hex(packet)))
    ras = [
        ("Status", air.ras_read(None), "Read"),
        ("Stop", air.ras_stop()[0], _hex(air.ras_stop()[1])),
    ]
    for side in air.SIDES:
        uuid, payload = air.ras_target(side, air.Pressure(33, 44))
        ras.extend(
            ((f"Pressure {side}", air.ras_read(side), "Read"), (f"Set {side}", uuid, _hex(payload)))
        )
    return _block(
        "#### ANM mattress",
        "Sides below are receiver sides. The four-port example sets head and foot to 10.",
        _table(("Ports", "Side", "Action", "Frame"), rows),
        "#### RAS mattress",
        "This example sets the middle to 33 and both ends to 44.",
        _table(
            ("Action", "Characteristic", "Operation"),
            ((name, f"`{uuid}`", data) for name, uuid, data in ras),
        ),
        "#### Base commands",
        "Zone massage examples use level 5. Lumbar rows require the lumbar layout.",
        _table(
            ("Route", "Control", "Characteristic", "Frame"),
            (
                (key, name, f"`{uuid}`", _hex(packet))
                for key, commands in (("reverie", XOR), ("rev_lumbar", OCTETS))
                for name in commands
                for uuid, packet in (base_frame(PROFILES[key], name, 5),)
            ),
        ),
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "air-pedic-profiles", profiles),
    (GUIDE, "air-pedic-transports", transports),
    (GUIDE, "air-pedic-commands", commands),
)
