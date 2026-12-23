"""Generate the Mianchong Sleep guide's product, frame and timing tables."""

from custom_components.adjustable_bed.codec import mianchong as codec
from custom_components.adjustable_bed.profiles import mianchong as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/mianchong.md"
_PRESETS = {
    "Flat": app.RESET, "Entertainment": app.ENTERTAINMENT, "Zero gravity": app.ZERO_GRAVITY,
    "Get-up assist": app.GET_UP, "One-tap sleep": app.SLEEP_PROGRAM,
    "Memory 1": app.SAVED_ANGLE, "Save memory 1": app.SAVE_ANGLE, "Brake": app.BRAKE,
    "Read mode and settings": app.QUERY,
}


def bed_types() -> dict[str, tuple[str, ...]]:
    return {app.BASE: ("mianchong_sleep",), app.MATTRESS: ("mianchong_sleep",)}


def products() -> str:
    return _block(_table(("Product", "Bed type", "Variant"), [
        (label, "`mianchong_sleep`", f"`{key}`") for key, label in app.CHOICES.items()
    ]))


def transports() -> str:
    return _block(_table(("Role", "Service UUID", "Characteristic UUID"), [
        ("Commands", f"`{codec.SERVICE}`", f"`{codec.WRITE}`"),
        ("Replies", f"`{codec.SERVICE}`", f"`{codec.NOTIFY}`"),
    ]))


def session() -> str:
    return _block(_table(("Command", "Frame", "When"), [
        ("Clock (2025-12-23 08:00, example)", _hex(codec.clock(1766476800)),
         f"On connecting, up to {app.ATTEMPTS} times without a reply"),
        ("Pairing (example code)", _hex(codec.pair("0123456789ab")),
         f"On the first connection, up to {app.ATTEMPTS} times without a reply"),
        ("Heartbeat", _hex(codec.frame(codec.HEARTBEAT)), f"Every {app.HEARTBEAT:g} s"),
    ]))


def base() -> str:
    names = [f"`{'` or `'.join(app.BASE_NAMES)}`", "Any other name"]
    directions = [app.direction(app.BASE_NAMES), app.direction(())]
    rows = [
        (f"{motor.title()} {way}{', stop' if stop else ''}", operation, stop)
        for motor, pair in app.MOTORS.items()
        for way, operation in zip(("up", "down"), pair, strict=True)
        for stop in (False, True)
    ] + [(name, operation, False) for name, operation in _PRESETS.items()]
    return _block(_table(("Command", *names), [
        (name, *(_hex(codec.operate(direction, operation, stop=stop)) for direction in directions))
        for name, operation, stop in rows
    ]))


def settings() -> str:
    direction = app.direction(app.BASE_NAMES)
    rows = {
        "Everything off": codec.Settings(), "Anti-snore on": codec.Settings(anti_snore=True),
        "Night light on": codec.Settings(night_light=True),
        **{f"Vibration {n}": codec.Settings(vibration=n) for n in (1, 2, 3)},
        "Anti-snore, night light and vibration 3": codec.Settings(True, True, 3),
    }
    return _block(_table(("Settings", f"`{app.BASE_NAMES[0]}`"), [
        (name, _hex(codec.configure(direction, value))) for name, value in rows.items()
    ]))


def alarms() -> str:
    alarm = codec.Alarm(True, 7, 30, (0, 1, 2, 3, 4))
    return _block(_table(("Command", "Frame"), [
        ("Read the alarms", _hex(codec.frame(codec.ALARM_READ))),
        ("One alarm at 07:30, Monday to Friday", _hex(codec.save_alarms([alarm]))),
        ("No alarms", _hex(codec.save_alarms([]))),
    ]))


def mattress() -> str:
    def state(work: int, firmness: int, aid: int = 0, seconds: int = 0, *zones: int) -> str:
        return _hex(codec.control_mattress(
            codec.MattressState(work, firmness, aid, seconds, zones or app.NEUTRAL_ZONES)
        ))

    return _block(_table(("Command", "Frame"), [
        ("Read the state", _hex(codec.frame(codec.MATTRESS_STATUS))),
        ("Adaptive on, medium", state(app.ADAPTIVE, 1)),
        ("Adaptive off, medium", state(app.STANDBY, 1)),
        ("Firm, while waves run for 15 minutes", state(app.STANDBY, 2, 1, app.TIMERS["15"])),
        ("Breathing for 20 minutes, medium", state(app.STANDBY, 1, 2, app.TIMERS["20"])),
        ("Zone 1 at 10, the others at 5, medium", state(app.MANUAL, 1, 0, 0, 10, 5, 5, 5, 5, 5)),
    ]))


def release() -> str:
    ceiling = app.EXECUTION.hold_ceiling_ms
    assert ceiling is not None
    return _block(_table(("Movement", "Frames", "Ends after", "Stop"), [
        ("Tap", "One", "**Movement per tap**", "The motor's stop"),
        ("Hold", "One", f"Release, or {ceiling / 1000:g} s", "The motor's stop"),
        ("Preset", "One", f"The bed reports the end, or {app.MOVE_LIMIT:g} s", "Brake"),
    ]))


BLOCKS: list[Block] = [
    (GUIDE, f"mianchong-{render.__name__}", render)
    for render in (products, transports, session, base, settings, alarms, mattress, release)
]
