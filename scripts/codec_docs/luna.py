"""Generated transport and command tables for the Luna app routes."""

from custom_components.adjustable_bed.codec import aidi, jinyatu, langjue, sino, xiaomeng
from custom_components.adjustable_bed.profiles import luna
from scripts.codec_docs._common import Block, _block, _hex, _table

_GUIDE = "docs/beds/luna.md"


def transports() -> str:
    return _block(_table(("Route", "Service", "Preferred write", "Preferred notify", "Queue wait", "Refresh"), (
        (
            profile.label, f"`{profile.service}`", f"`{profile.write}`" if profile.write else "First writable",
            f"`{profile.notify}`" if profile.notify else "Route-selected", f"{profile.queue_ms} ms",
            f"{profile.refresh_ms} ms" if profile.refresh_ms else "Press only",
        )
        for profile in luna.PROFILES.values()
    )))


def motors() -> str:
    rows = []
    for key, code in luna.JINYATU_KEYS.items():
        axis, direction = key.split("_")
        actions = (
            ("AiDi", aidi.fixed(key), aidi.fixed("stop")),
            ("Jinyatu", jinyatu.command(code), None),
            ("Xiaomeng", xiaomeng.key_frame(luna.XIAOMENG_KEYS[key], pressed=True),
             xiaomeng.key_frame(luna.XIAOMENG_KEYS[key], pressed=False)),
        )
        for route, command, release in actions:
            rows.append((route, f"{axis} {direction}", _hex(command), _hex(release) if release else "Ends refresh"))
    rows.extend(
        ("Okin", key, _hex(frame), _hex(langjue.payload_motion(luna.OKIN_MOTORS)))
        for key, frame in (
            ("back up", langjue.payload_motion(luna.OKIN_MOTORS, b"\x85\x83")),
            ("back down", langjue.payload_motion(luna.OKIN_MOTORS, b"\x68\x83")),
            ("legs up", langjue.payload_motion(luna.OKIN_MOTORS, b"\x83\x85")),
            ("legs down", langjue.payload_motion(luna.OKIN_MOTORS, b"\x83\x68")),
        )
    )
    rows.extend(
        ("Sino frame", f"{axis} {direction}", _hex(sino.control(11, code, value)), _hex(sino.control(11, code, 0)))
        for axis, code in (("back", 1), ("legs", 3))
        for direction, value in (("up", 1), ("down", 2))
    )
    return _block(_table(("Route", "Direction", "Press", "Release"), rows))


def presets() -> str:
    groups = (
        ("AiDi", ((key, aidi.fixed(key)) for key in luna.AIDI_RECALL)),
        ("Jinyatu", ((key, jinyatu.command(code)) for key, (code, _) in luna.JINYATU_PRESETS.items())),
        ("Okin", ((key, langjue.preset(code)) for key, code in luna.OKIN_PRESETS.items())),
        ("Sino frame", ((key, sino.control(2, 2, code)) for key, code in luna.SINO_FRAME_PRESETS.items())),
        ("Xiaomeng", ((key, xiaomeng.key_frame(code)) for key, code in luna.XIAOMENG_PRESETS.items())),
    )
    return _block(_table(("Route", "Preset", "Write"), (
        (route, key.replace("_", " "), _hex(frame)) for route, commands in groups for key, frame in commands
    )))


def aidi_angle_presets() -> str:
    groups = (*((key.replace("_", " "), steps) for key, steps in luna.AIDI_ANGLE_PRESETS.items()),
              ("flat after either", luna.AIDI_ANGLE_FLAT))
    rows = []
    for preset, steps in groups:
        for motor, angle, speed in steps:
            axis, angle = luna.aidi_axis(motor, angle)
            rows.append((preset, motor, f"{angle}°", str(speed), _hex(aidi.target(axis, speed, angle))))
    return _block(_table(("Preset", "Motor", "Angle", "Speed", "Write, sent twice"), rows))


def memory() -> str:
    return _block(_table(("Route", "Slot", "Recall", "Save"), (
        (route, str(slot), _hex(recall), _hex(save))
        for slot in (1, 2)
        for route, recall, save in (
            ("AiDi", aidi.fixed(f"memory_{slot}"), aidi.fixed(f"save_{slot}")),
            ("Okin", langjue.preset(luna.OKIN_MEMORY[slot - 1]), langjue.preset(luna.OKIN_MEMORY[slot - 1], save=True)),
            ("Sino frame", sino.control(2, 2, luna.SINO_FRAME_MEMORY[slot - 1]), sino.control(8, slot, 1)),
        )
    )))


BLOCKS: list[Block] = [
    (_GUIDE, "luna-transport", transports),
    (_GUIDE, "luna-motors", motors),
    (_GUIDE, "luna-presets", presets),
    (_GUIDE, "luna-aidi-angle-presets", aidi_angle_presets),
    (_GUIDE, "luna-memory", memory),
]
