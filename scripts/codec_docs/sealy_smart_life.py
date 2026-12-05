"""Render Sealy Smart Life China's direct Bluetooth protocol tables."""

import json

from custom_components.adjustable_bed.codec import sealy_smart_life as wire
from custom_components.adjustable_bed.profiles import sealy_smart_life as app
from custom_components.adjustable_bed.profiles.sleep_assist_pro import EE00

from ._common import _block, _table

GUIDE = "docs/beds/sealy-smart-life.md"
RECEIVER = "KSPSBEDDEMO"
TIMESTAMP = 1700000000


def transport() -> str:
    return _block(
        _table(
            ("Service", "Write", "Notify"),
            [(f"`{EE00.service_uuid}`", f"`{EE00.write_uuid}`", f"`{EE00.notify_uuid}`")],
        )
    )


def commands() -> str:
    frames = {
        **{
            name: wire.key(word, RECEIVER, TIMESTAMP)
            for name, word in {"tap release": 0, **app.MOVEMENT, **app.RECALL, **app.TAPS}.items()
        },
        "held STOP": wire.literal(wire.STOP, RECEIVER),
        "massage off": wire.literal(wire.MASSAGE_OFF, RECEIVER),
        "status poll": wire.status(RECEIVER),
        **{
            f"anti-snore demo ({height})": wire.demo(height, RECEIVER, TIMESTAMP)
            for height in wire.DEMO_ENDINGS
        },
    }
    return _block(
        _table(
            ("Action", "Command"),
            [
                (name.replace("_", " "), f"`{json.loads(record)['cmd']}`")
                for name, record in frames.items()
            ],
        )
    )


def timing() -> str:
    return _block(
        _table(
            ("Operation", "Timing"),
            (
                ("Held refresh", f"{app.REFRESH_MS} ms"),
                ("Preset save hold", f"{app.PRESET_SAVE_MS / 1000:g} s"),
                ("Minimum spacing between write starts", f"{app.WRITE_SPACING_S * 1000:g} ms"),
                (
                    "Status poll",
                    f"{app.FIRST_POLL_S:g} s after subscription, then every {app.POLL_INTERVAL_S:g} s while idle",
                ),
            ),
        )
    )


BLOCKS = [
    (GUIDE, "sealy-smart-life-transport", transport),
    (GUIDE, "sealy-smart-life-commands", commands),
    (GUIDE, "sealy-smart-life-timing", timing),
]
