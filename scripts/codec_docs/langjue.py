"""Generate the Langjue P1 guide tables from the codec and profile."""

from datetime import datetime

from custom_components.adjustable_bed.codec import langjue as codec
from custom_components.adjustable_bed.codec.langjue import Op, WireFormat
from custom_components.adjustable_bed.profiles import langjue as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/langjue.md"


def _commands(rows: list[tuple[str, bytes, str]]) -> str:
    return _block(
        _table(
            ("Command", "Bytes", "Write mode"),
            [(label, f"`{frame.hex(' ')}`", mode) for label, frame, mode in rows],
        )
    )


def render_transport() -> str:
    return _block(
        _table(
            ("Role", "Selector"),
            [
                ("Service UUID", f"`{app.SERVICE}`"),
                ("Write characteristic", "Write and Write Without Response"),
                ("Notify characteristic", "Notify, outside the Write branch"),
            ],
        )
    )


def render_motion(wire: WireFormat = WireFormat.COMFORT) -> str:
    return _commands(
        [
            ("Back up", codec.motion(2, 0, up=True, wire=wire), "Without response"),
            ("Back down", codec.motion(2, 0, wire=wire), "Without response"),
            ("Legs up", codec.motion(2, 1, up=True, wire=wire), "Without response"),
            ("Legs down", codec.motion(2, 1, wire=wire), "Without response"),
            ("STOP (two motors)", codec.motion(2, wire=wire), "Without response"),
        ]
    )


def render_rest_assist_motion() -> str:
    wire = WireFormat.REST_ASSIST
    slots = app.CATALOG["5515"].slots
    return _commands([
        *(
            (f"{app.MOTOR_LABELS[motor]} {direction}",
             codec.motion(len(slots), axis, up=direction == "up", wire=wire), "Without response")
            for axis, motor in enumerate(slots) if motor is not None
            for direction in ("up", "down")
        ),
        ("Foot down and Rotate up", codec.motion_vector(
            len(slots), {slots.index("legs"): False, slots.index("rotate"): True}, wire=wire,
        ), "Without response"),
        ("STOP", codec.motion(len(slots), wire=wire), "Without response"),
    ])


def render_layouts() -> str:
    return _block(_table(
        ("Code", "Model", "Motor ports in order", "Light", "Massage"),
        [
            (f"`{code}`", layout.name or "—", ", ".join(
                f"{port}. {app.MOTOR_LABELS[motor] if motor is not None else 'Unused'}"
                for port, motor in enumerate(layout.slots, 1)
            ), "Yes" if layout.light else "No", "Yes" if layout.massage else "No")
            for code, layout in app.CATALOG.items()
        ],
    ))


def render_presets(profile: app.Profile = app.COMFORT) -> str:
    labels = {
        "flat": "Flat",
        "zero_g": "Zero G",
        "reading": "Reading",
        "anti_snore": "Anti-Snoring",
        **app.EXTRA_PRESETS,
    }
    return _commands(
        [
            *(
                (labels[key], codec.preset(mode, wire=profile.wire), "Without response")
                for key, mode in app.PRESETS.items()
            ),
            *(
                (f"Recall memory {slot}", codec.preset(mode, wire=profile.wire), "Without response")
                for slot, mode in enumerate(profile.memory_modes, 1)
            ),
            *(
                (f"Save memory {slot}", codec.preset(mode, save=True, wire=profile.wire), "Without response")
                for slot, mode in enumerate(profile.memory_modes, 1)
            ),
        ]
    )


def render_accessories(wire: WireFormat = WireFormat.COMFORT) -> str:
    return _commands(
        [
            ("Light on", codec.light(True, wire=wire), "Without response"),
            ("Light off", codec.light(False, wire=wire), "Without response"),
            ("Head massage (level 1)", codec.massage_level(1, 1, wire=wire), "With response"),
            ("Foot massage (level 1)", codec.massage_level(2, 1, wire=wire), "With response"),
            ("Head massage off", codec.massage_level(1, 0, wire=wire), "With response"),
            ("Foot massage off", codec.massage_level(2, 0, wire=wire), "With response"),
            *(
                (
                    f"Massage Type {pattern}",
                    codec.bed_frame(Op.MASSAGE_PATTERN, 2, bytes((0, pattern)), wire=wire),
                    "With response",
                )
                for pattern in app.MASSAGE_PATTERNS
            ),
            *(
                (
                    f"Massage timer ({minutes} min)",
                    codec.bed_frame(Op.MASSAGE_TIMER, 2, bytes((0, code)), wire=wire),
                    "With response",
                )
                for minutes, code in app.MASSAGE_TIMERS.items()
            ),
            (
                "Read head massage level",
                codec.bed_frame(Op.READ_MASSAGE_LEVEL, 1, b"\x01", wire=wire),
                "With response",
            ),
            (
                "Read foot massage level",
                codec.bed_frame(Op.READ_MASSAGE_LEVEL, 1, b"\x02", wire=wire),
                "With response",
            ),
            ("Read massage time", codec.bed_frame(Op.READ_MASSAGE_TIME, wire=wire), "With response"),
            ("Read massage status", codec.bed_frame(Op.READ_MASSAGE_STATE, wire=wire), "With response"),
        ]
    )


def render_alarm(wire: WireFormat = WireFormat.COMFORT) -> str:
    return _commands(
        [
            ("Read alarm", codec.bed_frame(Op.READ_ALARM, 1, b"\x00", wire=wire), "With response"),
            (
                "Clock sync (Friday at 07:08:09)",
                codec.clock(datetime(2026, 1, 2, 7, 8, 9), wire=wire),
                "With response",
            ),
            *(
                (
                    f"Alarm at 08:00, {key.replace('_', ' ')}",
                    codec.alarm(action, (), 8, 0, wire=wire),
                    "With response",
                )
                for key, action in app.ALARM_ACTIONS.items()
            ),
            (
                "Zero G on Monday and Sunday at 06:30",
                codec.alarm(4, (0, 6), 6, 30, wire=wire),
                "With response",
            ),
            (
                "Disable the stored Flat alarm at 08:00",
                codec.alarm_enabled(codec.alarm(3, (), 8, 0, wire=wire)[-8:], False, wire=wire),
                "With response",
            ),
        ]
    )


def render_timing(profile: app.Profile = app.COMFORT) -> str:
    timing = _block(
        _table(
            ("Event", "Timing"),
            [
                ("Handshake", f"{app.HANDSHAKE_DELAY_MS} ms after role setup"),
                (
                    "Directional refresh",
                    f"Immediate, then every {app.MOTOR_REFRESH_MS} ms while held",
                ),
                (
                    "Massage start",
                    ", ".join(
                        f"{setting} at {offset} ms" for offset, setting, _ in profile.massage_start
                    ),
                ),
                (
                    "Massage off",
                    ", ".join(
                        f"{setting} at {offset} ms" for offset, setting, _ in app.MASSAGE_STOP
                    ),
                ),
                *([
                    ("Massage refresh", ", ".join(
                        f"{name} at {offset} ms"
                        for (offset, _, _), name in zip(
                            profile.massage_queries, ("head", "foot", "mode", "timer"), strict=True,
                        )
                    )),
                    ("Flat and light", f"Shared {app.QUICK_TAP_COOLDOWN_MS} ms cooldown"),
                    ("Built-in presets", f"Separate {app.QUICK_TAP_COOLDOWN_MS} ms cooldown"),
                ] if profile is app.REST_ASSIST else []),
            ],
        )
    )
    return (
        timing
        + "\n\n"
        + _commands(
            [
                ("Handshake", codec.handshake(wire=profile.wire), "With response"),
                ("Read control-box version", codec.bed_frame(Op.VERSION, wire=profile.wire), "With response"),
                ("Read release date", codec.bed_frame(Op.RELEASE_DATE, wire=profile.wire), "With response"),
                ("Read light state", codec.bed_frame(Op.READ_LIGHT, 8, wire=profile.wire), "With response"),
            ]
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, f"langjue-{name}", renderer)
    for name, renderer in (
        ("transport", render_transport),
        ("motion", render_motion),
        ("presets", render_presets),
        ("accessories", render_accessories),
        ("alarm", render_alarm),
        ("timing", render_timing),
    )
]
BLOCKS.extend([
    (GUIDE, "langjue-alya-motion", lambda: render_motion(WireFormat.ALYA)),
    (GUIDE, "langjue-alya-presets", lambda: render_presets(app.ALYA)),
    (GUIDE, "langjue-alya-accessories", lambda: render_accessories(WireFormat.ALYA)),
    (GUIDE, "langjue-alya-alarm", lambda: render_alarm(WireFormat.ALYA)),
    (GUIDE, "langjue-alya-timing", lambda: render_timing(app.ALYA)),
    (GUIDE, "langjue-layouts", render_layouts),
    (GUIDE, "langjue-rest-assist-motion", render_rest_assist_motion),
    (GUIDE, "langjue-rest-assist-presets", lambda: render_presets(app.REST_ASSIST)),
    (GUIDE, "langjue-rest-assist-accessories", lambda: render_accessories(WireFormat.REST_ASSIST)),
    (GUIDE, "langjue-rest-assist-alarm", lambda: render_alarm(WireFormat.REST_ASSIST)),
    (GUIDE, "langjue-rest-assist-timing", lambda: render_timing(app.REST_ASSIST)),
])
