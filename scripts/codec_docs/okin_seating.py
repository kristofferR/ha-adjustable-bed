"""Generate Okin seating transport, command and model reference tables."""

from custom_components.adjustable_bed.codec import okin_5a, okin_cb37, smartoffice_desk
from custom_components.adjustable_bed.codec import okin_seating as codec
from custom_components.adjustable_bed.profiles import flexsteel_pulse as app
from custom_components.adjustable_bed.profiles.smartoffice import DESK_GATT

from ._common import _block, _hex, _table

_GUIDE = "docs/beds/okin-seating.md"


def transports() -> str:
    return _block(
        _table(
            ("Transport", "Service", "Write", "Notify"),
            (
                ("Nordic UART", *(f"`{uuid}`" for uuid in app.NUS)),
                ("Okin SF06", *(f"`{uuid}`" for uuid in app.DOT_SONIC)),
                ("DotDesk", *(f"`{uuid}`" for uuid in DESK_GATT)),
            ),
        )
    )


def models() -> str:
    return _block(
        _table(
            ("Receiver", "Bluetooth prefix", "Transport"),
            (
                (
                    model.label,
                    ", ".join(f"`{prefix}`" for prefix in (model.prefix, *app.STAR_ALIASES.get(model.key, ()))),
                    {"dot_sonic": "Okin SF06", "dot_desk": "DotDesk"}.get(model.key, "Nordic UART"),
                )
                for model in app.MODELS.values()
            ),
        )
    )


def commands() -> str:
    axes = ("Recline out", "Recline in", "Headrest out", "Headrest in", "Lumbar out", "Lumbar in")
    grouped = (
        (
            "Motion",
            (
                *((name, codec.frame(1, 2, code, 2)) for code, name in enumerate(axes, 1)),
                ("Home", codec.frame(1, 2, 9, 2)),
                ("Stop", codec.frame(1, 2, 0xF0, 2)),
                ("Recall memory 1", codec.frame(1, 2, 0x11, 2, b"\x00")),
                ("Save memory 1", codec.frame(1, 2, 0x12, 2, b"\x00")),
            ),
        ),
        (
            "Accessories",
            tuple(
                (name, codec.frame(1, group, operation, 3, payload))
                for name, group, operation, payload in (
                    ("Read child lock", 1, 1, b""),
                    ("Toggle child lock", 1, 4, b""),
                    ("Read versions", 1, 0x16, b""),
                    ("Read heat", 10, 1, b""),
                    ("Heat on", 10, 2, b""),
                    ("Heat off", 10, 3, b""),
                    ("Heat timer, 15 minutes", 10, 5, b"\x0f"),
                    ("Heat intensity, 50%", 10, 6, b"\x32"),
                    ("Read air massage", 11, 1, b""),
                    ("Air massage on", 11, 2, b""),
                    ("Air massage off", 11, 3, b""),
                    ("Air massage timer, 15 minutes", 11, 5, b"\x0f"),
                    ("Air massage Climb", 11, 7, b"\x01"),
                    ("Air massage Pulse", 11, 7, b"\x02"),
                    ("Air massage Wave", 11, 7, b"\x03"),
                    ("Read ventilation", 13, 1, b""),
                    ("Ventilation on", 13, 2, b""),
                    ("Ventilation off", 13, 3, b""),
                    ("Ventilation timer, 15 minutes", 13, 5, b"\x0f"),
                    ("Ventilation intensity, 50%", 13, 6, b"\x32"),
                )
            ),
        ),
        (
            "Speaker and sonic massage",
            tuple(
                (name, codec.frame(1, 12, operation, 3, payload))
                for name, operation, payload in (
                    ("Read speaker and sonic massage", 1, b""),
                    ("Speaker on", 2, b""),
                    ("Speaker off", 3, b""),
                    ("Sonic massage on", 6, b""),
                    ("Sonic massage off", 7, b""),
                    ("Stereo primary", 8, b""),
                    ("Stereo secondary", 9, b""),
                    ("Single speaker", 10, b""),
                    ("Previous track", 16, b""),
                    ("Next track", 17, b""),
                    ("Play", 18, b""),
                    ("Pause", 19, b""),
                    ("Volume, 8 of 16", 23, b"\x08"),
                    ("Bass, 50%", 25, b"\x32"),
                    ("Treble, 50%", 26, b"\x32"),
                    ("Two intensity channels at 50%", 30, b"\x02\x32\x32"),
                    ("Movie mode", 33, b"\x01"),
                )
            ),
        ),
        (
            "Legacy controls",
            (
                *(
                    (f"DOT {name.lower()}", codec.legacy(key))
                    for name, key in zip(axes, app.DOT_KEYS, strict=True)
                ),
                *(
                    (f"Palliser {name.lower()}", codec.legacy(key))
                    for name, key in zip(axes, app.PALLISER_KEYS, strict=True)
                ),
                ("Stop", codec.legacy(0)),
                ("DOT Home", codec.legacy(0x08000000)),
                ("DOT recall memory 1", codec.legacy(app.LEGACY_MEMORY[0])),
                ("DOT save memory 1", codec.legacy(app.LEGACY_MEMORY[0], 1)),
                ("DOT lock", codec.legacy(0x20000000, 1)),
                ("DOT unlock", codec.legacy(0x20000000)),
                ("Palliser toggle lock", codec.legacy(0x20000002)),
                ("Query state", codec.LEGACY_QUERY),
                ("Palliser begin confirmed save", codec.legacy(app.PALLISER_SAVE)),
                ("Palliser confirm Memory 2", codec.legacy(app.LEGACY_MEMORY[0])),
                ("Palliser confirm Zero gravity", codec.legacy(app.LEGACY_MEMORY[1])),
                *(
                    (
                        f"Palliser air mode {index}" if index else "Palliser air off",
                        codec.legacy(key),
                    )
                    for index, key in enumerate(app.PALLISER_AIR)
                ),
            ),
        ),
        (
            "Receiver startup",
            (
                ("CB37 configuration page 1", okin_cb37.QUERY_CONFIG),
                ("CB37 configuration page 2", okin_cb37.configuration(2)),
                (
                    "CB37 local clock, 2026-12-29 04:26:40 UTC+1",
                    okin_cb37.clock((26, 12, 29, 2, 4, 26, 40), 1),
                ),
                ("CB37 software version", okin_cb37.QUERY_SOFTWARE),
                ("Star keep-connection", okin_5a.WAKE),
                ("F23 local clock, 2026-12-29 12:34:56", okin_5a.clock((0x4A, 12, 29, 2, 12, 34, 56))),
                ("DeskBt and DotDesk startup, sent twice", smartoffice_desk.frame(0x1000)),
            ),
        ),
    )
    return _block(
        *(
            part
            for title, items in grouped
            for part in (
                f"#### {title}",
                _table(
                    ("Command", "Example frame"),
                    ((name, _hex(frame)) for name, frame in items),
                ),
            )
        )
    )


BLOCKS = [
    (_GUIDE, "okin-seating-transports", transports),
    (_GUIDE, "okin-seating-commands", commands),
    (_GUIDE, "okin-seating-models", models),
]
