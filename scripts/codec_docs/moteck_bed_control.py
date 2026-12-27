"""Generate the Moteck Bed Control guide's remote, command and timing tables."""

from custom_components.adjustable_bed.codec import moteck_bed_control as codec
from custom_components.adjustable_bed.codec.moteck_bed_control import PositionAction, Step
from custom_components.adjustable_bed.profiles import moteck_bed_control as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/moteck-bed-control.md"
_MOTORS = {
    "head": "Head", "legs": "Legs", "head_legs": "Head + legs", "mid_body": "Mid-body",
    "bed_height": "Bed height", "bed_tilt": "Bed tilt",
}


def bed_types() -> dict[str, tuple[str, ...]]:
    return dict.fromkeys(app.REMOTES, ("moteck_bed_control",))


def remotes() -> str:
    return _block(_table(("Remote", "Motor controls", "Massage", "Sides"), [
        (
            key.upper(),
            ", ".join(_MOTORS[motor] for motor in remote.motors),
            "Both zones together" if remote.two_sided else "Head and legs",
            "Bed 1 and Bed 2" if remote.two_sided else "One",
        )
        for key, remote in app.REMOTES.items()
    ]))


def transports() -> str:
    return _block(_table(("Role", "UUID", "As text"), [
        (role, f"`{uuid}`", f"`{bytes.fromhex(uuid.replace('-', ''))[::-1].decode()}`")
        for role, uuid in (
            ("Advertised service", codec.ADVERTISED), ("Service", codec.SERVICE),
            ("Write, without response", codec.WRITE), ("Notify", codec.NOTIFY),
        )
    ]))


def motion() -> str:
    rows: dict[tuple[str, app.Motor], list[str]] = {}
    for key, remote in app.REMOTES.items():
        for name, motor in remote.motors.items():
            rows.setdefault((name, motor), []).append(key.upper())
    return _block(_table(("Control", "Remotes", "Up", "Down"), [
        (
            _MOTORS[name], ", ".join(remotes),
            _hex(motor.frame(up=True, side=1)), _hex(motor.frame(up=False, side=1)),
        )
        for (name, motor), remotes in rows.items()
    ]))


def positions() -> str:
    names = {"flat": "Flat", **app.POSITION_NAMES}

    def frame(name: str, action: PositionAction) -> str:
        if name == "flat" and action is not PositionAction.RECALL:
            return "Not offered"
        return _hex(codec.position(app.POSITIONS[name], action, 1))

    return _block(_table(("Position", "Go", "Save", "Reset to default"), [
        (names[name], *(
            frame(name, action)
            for action in (PositionAction.RECALL, PositionAction.SAVE, PositionAction.RESET)
        ))
        for name in app.POSITIONS
    ]))


def massage() -> str:
    names = {
        "all_up": "Both zones, one step up", "all_down": "Both zones, one step down",
        "head_up": "Head, one step up", "head_down": "Head, one step down",
        "legs_up": "Legs, one step up", "legs_down": "Legs, one step down",
    }
    return _block(_table(("Action", "Remotes", "Frame"), [
        *(
            (names[key], "T1" if key.startswith("all") else "T2 to T5", _hex(codec.massage(head, legs, 1)))
            for key, (head, legs) in app.STEPS.items()
        ),
        ("Off", "All", _hex(codec.massage(Step.OFF, Step.OFF, 1))),
        *((f"Wave {wave}", "All", _hex(codec.wave(int(wave), 1))) for wave in app.WAVES),
        *(
            (f"Time, {minutes} minutes", "All", _hex(codec.massage_time(minutes, 1)))
            for minutes in app.MASSAGE_MINUTES
        ),
    ]))


def light_and_routine() -> str:
    return _block(_table(("Action", "Frame"), [
        ("Light key", _hex(codec.light_trigger(1))),
        ("Light on", _hex(app.routine(light="on"))),
        ("Light off", _hex(app.routine())),
        ("Zero gravity, light off", _hex(app.routine(position="zero_g"))),
        ("Head massage, level 2, 10 minutes, light off",
         _hex(app.routine(massage="head", level=2))),
        ("Leg massage, level 2, 20 minutes, light off",
         _hex(app.routine(massage="legs", level=2, minutes=20))),
        ("Head and leg massage, level 3, 20 minutes, light off",
         _hex(app.routine(massage="head_and_legs", level=3, minutes=20))),
        ("Wave massage, level 2, 30 minutes, light off",
         _hex(app.routine(massage="wave", level=2, minutes=30))),
        ("Massage off, light off", _hex(app.routine(massage="off"))),
        ("Finish setup", _hex(codec.SETUP)),
    ]))


def timing() -> str:
    return _block(_table(("Event", "Timing"), [
        ("First movement frame", f"{app.REFRESH_MS} ms after the press starts"),
        ("Refresh while held", f"Every {app.REFRESH_MS} ms"),
        ("Release", f"{_hex(codec.stop(1))}, {app.STOP_FRAMES} times, {app.REFRESH_MS} ms apart"),
        ("Position, light, wave or save", "One frame"),
        ("First massage step", f"The time, then the step {app.MASSAGE_TIME_GAP_MS} ms later"),
        ("First wave", "The time, then the wave at once"),
        ("Finish setup", f"{app.SETUP_DELAY_MS / 1000:g} s after the first subscription, once"),
    ]))


BLOCKS: list[Block] = [
    (GUIDE, f"moteck-bed-control-{render.__name__.replace('_', '-')}", render)
    for render in (remotes, transports, motion, positions, massage, light_and_routine, timing)
]
