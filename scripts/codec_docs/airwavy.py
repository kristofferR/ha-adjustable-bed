"""AirWavy command and report references."""

from custom_components.adjustable_bed.codec import airwavy as wire
from custom_components.adjustable_bed.profiles import airwavy as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/airwavy.md"


def commands() -> str:
    def row(name: str, frame: bytes) -> tuple[str, str, str]:
        return name, f"`{frame.decode()}`", _hex(frame)

    return _block(
        _table(
            ("Action", "Text", "Bytes"),
            (
                row("Ask for the current state", wire.HELLO),
                row("Pressure target 5", wire.level(wire.PRESSURE, 5)),
                row("Start the pump", wire.PUMP_ON),
                row("Stop the pump", wire.PUMP_OFF),
                row("Vibration 9", wire.level(wire.VIBRATION, 9)),
                row("Volume 20", wire.level(wire.VOLUME, 20)),
                row("Amplifier on", wire.AMPLIFIER_ON),
                row("Amplifier off", wire.AMPLIFIER_OFF),
                row("USB source", wire.SOURCE_USB),
                row("Bluetooth source", wire.SOURCE_BLUETOOTH),
                row("Play", wire.PLAY),
                row("Pause", wire.PAUSE),
                row("Next track", wire.NEXT),
                row("Previous track", wire.PREVIOUS),
            ),
        ),
        _table(
            ("Level", "Range"),
            (
                (name, f"0 to {wire.LIMITS[kind]}")
                for name, kind in (
                    ("Air pressure", wire.PRESSURE),
                    ("Vibration", wire.VIBRATION),
                    ("Volume", wire.VOLUME),
                )
            ),
        ),
    )


def reports() -> str:
    return _block(
        _table(
            ("Text", "Meaning"),
            (
                (
                    "`VOL=n`, `VIB=n`, `BAR=n`, or `:` for `=`",
                    "Current volume, vibration or pressure",
                ),
                *(
                    (f"`{text}`", event.replace("_", " ").capitalize().replace("Usb", "USB"))
                    for text, event in wire.EVENTS.items()
                ),
                ("`TR=text` or `TR:text`", "Current track, which also means USB is playing"),
            ),
        )
    )


def timing() -> str:
    return _block(
        _table(
            ("Step", "Seconds"),
            (
                ("After subscribing, before `BTCON`", str(app.HELLO_DELAY)),
                (f"Between `BTCON` repeats, {app.HELLO_ATTEMPTS} at most", str(app.HELLO_INTERVAL)),
                ("Between the target and `PON`", str(app.PUMP_DELAY)),
                ("Wait for a running pump to confirm `POFF`", str(app.PUMP_STOP_WAIT)),
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "airwavy-commands", commands),
    (GUIDE, "airwavy-reports", reports),
    (GUIDE, "airwavy-timing", timing),
]
