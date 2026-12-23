"""Generate the Mok Planet guide's transport, command, timing and release tables."""

from custom_components.adjustable_bed.codec import mok_planet as codec
from custom_components.adjustable_bed.profiles import mok_planet as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/mok-planet.md"
# Home Assistant's name and the app's own.
_MODES = {
    "reading": ("Reading", "Reading / 阅读"),
    "sleep_aid": ("Sleep aid", "Sleep Aid / 助眠"),
    "comfort": ("Comfort", "Chronic Disease / 慢病"),
    "sit_up": ("Sit up", "Sit Up / 坐起"),
    "stretch": ("Stretch", "Stretch / 伸展"),
    "flat": ("Flat", "Lie Flat / 平躺"),
}


def bed_types() -> dict[str, tuple[str, ...]]:
    return {"mok_planet": ("mok_planet",)}


def _row(request: codec.Request) -> tuple[str, str, str]:
    return f"`{request.message:04X}`", _hex(request.content), _hex(request.frame(0))


def transports() -> str:
    return _block(_table(("Role", "Service UUID", "Characteristic UUID", "Access"), [
        ("Commands", f"`{codec.WRITE_SERVICE}`", f"`{codec.WRITE}`",
         "Write without response where offered, otherwise with response"),
        ("Replies", f"`{codec.NOTIFY_SERVICE}`", f"`{codec.NOTIFY}`", "Notify"),
    ]))


def motion() -> str:
    return _block(_table(("Control", "Message", "Content", "Frame with sequence number 0"), [
        *(
            (f"{motor.title()} {direction}", *_row(codec.movement(place, up=direction == "up")))
            for motor, place in app.PLACES.items() for direction in ("up", "down")
        ),
        *((f"{motor.title()} STOP", *_row(codec.stop(place))) for motor, place in app.PLACES.items()),
        ("STOP for everything", *_row(codec.stop(codec.EVERYTHING))),
    ]))


def modes() -> str:
    assert _MODES.keys() == app.MODES.keys()
    return _block(_table(
        ("Control", "Name in the app", "Message", "Content", "Frame with sequence number 0"),
        [(name, label, *_row(codec.mode(app.MODES[key]))) for key, (name, label) in _MODES.items()],
    ))


def anti_snore() -> str:
    return _block(_table(("Control", "Message", "Content", "Frame with sequence number 0"), [
        ("Demonstration start", *_row(codec.anti_snore_demo(True))),
        ("Demonstration stop", *_row(codec.anti_snore_demo(False))),
    ]))


def timing() -> str:
    longest = codec.movement(codec.BACK, up=True).frame(0)
    return _block(_table(("Step", "Value"), [
        ("Piece size", f"{codec.PIECE} bytes"),
        ("Between two pieces of a frame", f"{codec.PIECE_GAP_MS} ms"),
        (f"Before the next frame, without a reply to a {len(longest)}-byte frame",
         f"{codec.reply_wait_ms(longest)} ms"),
        ("Sequence numbers", f"0 to {codec.SEQUENCES - 1}, then 0 again"),
    ]))


def release() -> str:
    assert app.EXECUTION.hold_ceiling_ms is not None
    return _block(_table(("Press", "Start frames", "Ends after", "End"), [
        ("Tap", "One", f"{app.TAP_MS / 1000:g} s", "STOP for that section"),
        ("Hold", "One", f"Release, or {app.EXECUTION.hold_ceiling_ms / 1000:g} s", "STOP for that section"),
        ("Mode", "One", "The bed decides", "None. **Stop** sends STOP for everything"),
        ("Anti-snore demonstration", "One", f"{app.ANTI_SNORE_DEMO_MS / 1000:g} s", "Demonstration stop"),
    ]))


BLOCKS: list[Block] = [
    (GUIDE, f"mok-planet-{render.__name__.replace('_', '-')}", render)
    for render in (transports, motion, modes, anti_snore, timing, release)
]
