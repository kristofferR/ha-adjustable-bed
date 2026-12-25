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
    def delay(profile: app.Profile, direction: codec.Direction, pressed: bool) -> str:
        ms = profile.press_delay_ms[direction] if pressed else app.RELEASE_DELAY_MS
        return f"{ms} ms" if ms is not None else "Omitted (queued)"

    rows = []
    for direction in codec.DIRECTIONS:
        for pressed in (True, False):
            frame = codec.output(direction, active=pressed)
            rows.append(
                (
                    f"{direction.title()} {'press' if pressed else 'release'}",
                    f"`{frame.decode('ascii')}`",
                    _hex(frame),
                    delay(app.DEFAULT, direction, pressed),
                    delay(app.AUTHENTICATED_STORAGE, direction, pressed),
                    delay(app.DEFAULT, direction, pressed),
                )
            )
    return _table(
        ("Touch edge", "ASCII", "Frame", "Smart Bed 1.3.0", "Smart Bed 1.0.1", "5-Star Mattress"),
        rows,
    )


def startup() -> list[str]:
    frame = _hex(codec.initialize())
    add = f"{app.ADD_CONNECT_MS} ms"
    first = app.ADD_INITIALIZE_MS + app.MISSING_HISTORY_MS
    return _table(
        ("App and route", "Before connecting", "Before writing", "Startup frame"),
        [
            ("Smart Bed 1.3.0", "–", f"{app.DEFAULT.initialize_delay_ms} ms", frame),
            ("Smart Bed 1.0.1", "–", f"{app.AUTHENTICATED_STORAGE.initialize_delay_ms} ms", frame),
            ("5-Star Mattress, first Add", add, f"{first} ms", frame),
            ("5-Star Mattress, Add with saved beds", add, f"{app.ADD_INITIALIZE_MS} ms", frame),
            (
                "5-Star Mattress, History or Paired devices",
                "–",
                f"{app.DEFAULT.initialize_delay_ms} ms",
                frame,
            ),
        ],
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
