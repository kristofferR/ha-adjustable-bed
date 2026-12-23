"""Render Sleep Smarter's transport, frames and command sequences."""

from collections.abc import Iterable
from datetime import datetime

from custom_components.adjustable_bed.codec import sleep_smarter as codec
from custom_components.adjustable_bed.const import BED_TYPE_SLEEP_SMARTER
from custom_components.adjustable_bed.profiles import sleep_smarter as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/sleep-smarter.md"


def _then(frames: Iterable[bytes]) -> str:
    return ", then ".join(_hex(frame) for frame in frames)


def profile() -> str:
    ceiling = app.EXECUTION.hold_ceiling_ms
    assert ceiling is not None
    return _block(_table(("Setting", "Value"), [
        ("Bed type", f"`{BED_TYPE_SLEEP_SMARTER}`"),
        ("Bluetooth name", f"Exactly `{app.NAME}`"),
        ("Pause after every write and read", f"{app.WRITE_GAP_MS} ms"),
        ("Card hold before a motor starts", f"{app.START_DELAY_MS} ms"),
        ("One press in Home Assistant", f"{app.TAP_MS} ms"),
        ("Hold mode and ceiling", f"{app.EXECUTION.hold}, {ceiling / 1000:g} s"),
    ]))


def transport() -> str:
    return _block(_table(("Role", "Service", "Characteristic"), [
        ("Command, write", f"`{codec.SERVICE}`", f"`{codec.WRITE}`"),
        ("Status, notify", f"`{codec.SERVICE}`", f"`{codec.NOTIFY}`"),
        ("Firmware version, read", "Device Information", f"`{codec.FIRMWARE}`"),
    ]))


def motors() -> str:
    return _block(_table(("Control", "Start", "Stop"), [
        (f"`{name}`", _hex(frame), _hex(codec.STOP)) for name, frame in app.MOTIONS.items()
    ]))


def presets() -> str:
    names = {"zero_g": "Zero gravity", "flat": "Flat", "quiet_sleep": "Quiet sleep", "tv": "TV"}
    return _block(_table(("Action", "Frames"), [
        *((names[name], _then(app.preset(name))) for name in app.PRESETS),
        ("Cancel a preset (Stop)", _hex(codec.auto_mode(0))),
        ("Recall the favorite (Memory 1)", _hex(codec.recall(app.FAVORITE))),
        ("Save the favorite (Memory 1)", _hex(codec.store(app.FAVORITE))),
    ]))


def light() -> str:
    return _block(_table(("Light", "Frames"), [
        ("On", _then(app.light(True))), ("Off", _then(app.light(False))),
    ]))


def massage() -> str:
    levels = range(app.LEVEL_MAX + 1)
    return _block(
        _table(("Setting", "Frame"), [
            ("On", _hex(codec.massage(True))),
            ("Off (All Stop)", _hex(codec.massage(False))),
            *((f"Wave {wave}", _hex(codec.massage_wave(wave))) for wave in (0, *app.WAVES)),
            *((f"{minutes} min timer", _hex(codec.massage_timer(step)))
              for minutes, step in app.TIMERS.items()),
            *((f"Head level {level}", _hex(codec.massage_head(level))) for level in levels),
            *((f"Foot level {level}", _hex(codec.massage_feet(level))) for level in levels),
        ]),
    )


def clock() -> str:
    now = datetime(2026, 12, 23, 7, 5, 9)
    return _block(_table(("Local time", "Frame"), [(f"{now:%Y-%m-%d %H:%M:%S}", _hex(codec.clock(now)))]))


BLOCKS: list[Block] = [
    (GUIDE, "sleep-smarter-profile", profile),
    (GUIDE, "sleep-smarter-transport", transport),
    (GUIDE, "sleep-smarter-motors", motors),
    (GUIDE, "sleep-smarter-presets", presets),
    (GUIDE, "sleep-smarter-light", light),
    (GUIDE, "sleep-smarter-massage", massage),
    (GUIDE, "sleep-smarter-clock", clock),
]
