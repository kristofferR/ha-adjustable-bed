"""Generate the CHEERS Smart Bed guide's GATT and motion tables."""

from custom_components.adjustable_bed.codec import ascii_io as codec
from custom_components.adjustable_bed.profiles import cheers_smart_bed as app
from scripts.codec_docs._common import _block, _hex, _table


def transport() -> list[str]:
    return _table(
        ("Service UUID", "Characteristic UUID", "Write mode"),
        [
            (
                f"`{app.SERVICE_UUID}`",
                f"`{app.WRITE_UUID}`",
                "Without response when advertised, otherwise with response",
            )
        ],
    )


def movement() -> list[str]:
    rows = []
    for direction in codec.DIRECTIONS:
        for pressed in (True, False):
            frame = codec.output(direction, active=pressed)
            default = app.DEFAULT.press_delay_ms[direction] if pressed else app.RELEASE_DELAY_MS
            storage = (
                app.AUTHENTICATED_STORAGE.press_delay_ms[direction]
                if pressed
                else app.RELEASE_DELAY_MS
            )
            rows.append(
                (
                    f"{direction.title()} {'press' if pressed else 'release'}",
                    f"`{frame.decode('ascii')}`",
                    _hex(frame),
                    f"{default} ms" if default is not None else "Omitted",
                    f"{storage} ms",
                )
            )
    return _table(("Touch edge", "ASCII", "Frame", "1.3.0 delay", "1.0.1 delay"), rows)


def startup() -> list[str]:
    frame = codec.initialize()
    return _table(
        ("App", "Startup frame", "Delay"),
        [("1.0.1", _hex(frame), f"{app.AUTHENTICATED_STORAGE.initialize_delay_ms} ms")],
    )


def timing() -> list[str]:
    ceiling = app.EXECUTION.hold_ceiling_ms
    assert ceiling is not None
    return _table(
        ("Home Assistant timing", "Duration"),
        [("Cover tap", f"{app.TAP_MS} ms"), ("Hold ceiling", f"{ceiling / 1000:g} s")],
    )


BLOCKS = [
    ("docs/beds/cheers-smart-bed.md", "cheers-smart-bed-transport", lambda: _block(transport())),
    ("docs/beds/cheers-smart-bed.md", "cheers-smart-bed-motion", lambda: _block(movement())),
    ("docs/beds/cheers-smart-bed.md", "cheers-smart-bed-startup", lambda: _block(startup())),
    ("docs/beds/cheers-smart-bed.md", "cheers-smart-bed-timing", lambda: _block(timing())),
]
