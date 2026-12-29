"""Carpe Diem profile tables over the shared Linak codec."""

from itertools import combinations

from custom_components.adjustable_bed.codec.linak import (
    control_frame,
    global_stop,
    selected_sections_frame,
)
from custom_components.adjustable_bed.profiles.linak import CARPE_DIEM, ILOOM, ILOOM_MOTORS

from . import _ar_connect
from ._common import Block, _block, _hex, _table


def carpe_controls() -> str:
    rows = []
    axes = ("back", "legs", "head", "feet")
    for size in range(1, 5):
        for selected in combinations(axes, size):
            for up in (False, True):
                rows.append(
                    (
                        ", ".join(selected) + (" up" if up else " down"),
                        _hex(selected_sections_frame(frozenset(selected), up)),
                    )
                )
    rows.append(("STOP / release", _hex(control_frame(0xFF))))
    for slot, (recall, save) in enumerate(
        zip(CARPE_DIEM.memory_opcodes, CARPE_DIEM.save_opcodes, strict=True), 1
    ):
        rows.extend(
            (
                (f"Recall {slot}", _hex(control_frame(recall))),
                (f"Save {slot}", _hex(control_frame(save))),
            )
        )
    return _block(_table(("Control", "Bytes"), rows))


def carpe_timing() -> str:
    return _block(
        _table(
            ("Operation", "Schedule"),
            [
                ("Normal held movement", f"Immediate, then {CARPE_DIEM.hold_interval_ms} ms"),
                (
                    "Favorite recall",
                    f"Immediate, {CARPE_DIEM.favorite_initial_delay_ms} ms initial delay, then {CARPE_DIEM.favorite_interval_ms} ms",
                ),
                (
                    "Massage zone selection",
                    f"Motor 1, {CARPE_DIEM.massage_zone_gap_s * 1000:g} ms gap, motor 2",
                ),
            ],
        )
    )


def iloom_controls() -> str:
    controls = [
        (name.replace("legs_", "feet_").replace("_", " ").capitalize(), _hex(control_frame(word)))
        for name, word in ILOOM_MOTORS.items()
    ]
    controls.extend((
        ("Light on", _hex(control_frame(ILOOM.light_on))),
        ("Light off", _hex(control_frame(ILOOM.light_off))),
        ("STOP / release", _hex(global_stop())),
    ))
    for name, opcode in zip(ILOOM.memory_names, ILOOM.memory_opcodes, strict=True):
        controls.extend((
            (f"Recall {name}", _hex(control_frame(opcode))),
            (f"Save {name}", " → ".join(
                _hex(frame) for frame in (global_stop(), control_frame(ILOOM.save_opcode), control_frame(opcode))
            )),
        ))
    return _block(
        _table(("Control", "Bytes"), controls),
        _table(
            ("Operation", "Timing"),
            (
                ("Movement and recall", f"First frame after {ILOOM.refresh_ms} ms, then every {ILOOM.refresh_ms} ms"),
                ("Release", f"{ILOOM.release_delay_ms} ms after the hold ends"),
                ("Save", f"{ILOOM.save_gap_ms} ms after each completed write"),
                ("Default idle connection", f"{ILOOM.idle_seconds} seconds"),
            ),
        ),
    )


BLOCKS: list[Block] = [
    *_ar_connect.BLOCKS,
    ("docs/beds/linak.md", "linak-iloom", iloom_controls),
    ("docs/beds/linak.md", "linak-carpe-controls", carpe_controls),
    ("docs/beds/linak.md", "linak-carpe-timing", carpe_timing),
]


def tempur_controls() -> str:
    from custom_components.adjustable_bed.beds.linak.controller import LinakCommands
    from custom_components.adjustable_bed.codec.linak import (
        build_simultaneous_command,
        configuration_frame,
        control_frame,
        massage_selection_frames,
        selected_directions_frame,
    )
    from custom_components.adjustable_bed.profiles.linak import TEMPUR_RELAX

    def literal(frame: bytes) -> str:
        return f"`{frame.hex(' ').upper()}`"

    rows = []
    for axis in ("back", "legs", "head", "feet", "base"):
        for up in (False, True):
            rows.append((f"{axis.title()} {'up' if up else 'down'}", literal(selected_directions_frame({axis: up}))))
    for label, frame in (
        ("All down (Standard / Advanced)", control_frame(0)),
        ("All up (Standard / Advanced)", control_frame(1)),
        ("All down (TD3)", build_simultaneous_command("back", False, "legs", False)),
        ("All up (TD3)", build_simultaneous_command("back", True, "legs", True)),
        ("Direct STOP API (see release table)", LinakCommands.MOVE_STOP),
        ("Wake", LinakCommands.WAKE), ("Light toggle", LinakCommands.LIGHTS_TOGGLE),
        ("Light on", LinakCommands.LIGHTS_ON), ("Light off", LinakCommands.LIGHTS_OFF),
        ("Reset defaults", LinakCommands.RESET_DEFAULTS),
        ("Massage off", LinakCommands.MASSAGE_ALL_OFF),
        ("Next massage mode", LinakCommands.MASSAGE_MODE_STEP),
        ("Back intensity up", LinakCommands.MASSAGE_HEAD_UP),
        ("Back intensity down", LinakCommands.MASSAGE_HEAD_DOWN),
        ("Leg intensity up", LinakCommands.MASSAGE_FOOT_UP),
        ("Leg intensity down", LinakCommands.MASSAGE_FOOT_DOWN),
        ("Both intensity up", LinakCommands.MASSAGE_ALL_UP),
        ("Both intensity down", LinakCommands.MASSAGE_ALL_DOWN),
    ):
        rows.append((label, literal(frame)))
    for slot, (recall, save) in enumerate(zip(TEMPUR_RELAX.memory_opcodes, TEMPUR_RELAX.save_opcodes, strict=True), 1):
        rows.extend(((f"Recall {slot}", literal(control_frame(recall))), (f"Save {slot}", literal(control_frame(save)))))
    for label, sections in (("Back massage", {"back"}), ("Leg massage", {"legs"}), ("Both massage zones", {"back", "legs"})):
        rows.append((label, ", wait 100 ms, ".join(literal(frame) for frame in massage_selection_frames(frozenset(sections)))))
    for enabled in (True, False):
        rows.append((f"Automatic drive {'on' if enabled else 'off'}", literal(configuration_frame(0x3B, bytes((enabled,)), write=True, prefix=0x89))))
    return _block(_table(("Control", "Bytes"), rows))


def tempur_timing() -> str:
    from custom_components.adjustable_bed.profiles.linak import TEMPUR_RELAX

    return _block(_table(("Operation", "Schedule"), [
        ("Movement and recall", f"Immediate, then {TEMPUR_RELAX.hold_interval_ms} ms after each completed write"),
        ("Massage zone selection", f"First write, {TEMPUR_RELAX.massage_zone_gap_s * 1000:g} ms delay, second write"),
        ("Store, light, wake, configuration, name", "One write per action"),
        ("Alarm", "Event, recurrence, query: ordered completed writes, no app ACK wait"),
        ("Reset", "Clear alarm when supported, then reset"),
    ]))


BLOCKS.extend([
    ("docs/beds/linak.md", "linak-tempur-controls", tempur_controls),
    ("docs/beds/linak.md", "linak-tempur-timing", tempur_timing),
])


def tempur_release() -> str:
    from custom_components.adjustable_bed.profiles.linak import tempur_release_frame

    rows = []
    for alarm in (False, True):
        for td3 in (False, True):
            for favorite, automatic in ((False, False), (True, False), (True, True)):
                frame = tempur_release_frame(alarm=alarm, td3=td3, favorite=favorite, automatic=automatic)
                rows.append((str(alarm), str(td3), "Recall" if favorite else "Movement",
                             str(automatic) if favorite else "n/a", _hex(frame) if frame else "End refresh, no frame"))
    return _block(_table(("Primary alarm", "Primary TD3", "Gesture", "Automatic drive", "Cleanup"), rows))


BLOCKS.append(("docs/beds/linak.md", "linak-tempur-release", tempur_release))


def bed_control_6_2() -> str:
    from custom_components.adjustable_bed.beds.linak.controller import LinakCommands as commands
    from custom_components.adjustable_bed.beds.linak.protocol import (
        build_automatic_drive,
        build_timer_recurrence,
    )
    from custom_components.adjustable_bed.codec.linak import (
        massage_selection_frames,
        selected_directions_frame,
        timer_channel_frame,
    )
    from custom_components.adjustable_bed.profiles.linak import (
        BED_CONTROL_6_2,
        BED_CONTROL_DETECT_MASK_UUID,
        LA10_STAGE_TIMEOUT_S,
        LA10_STAGES_UP,
    )

    axes = ("back", "legs", "head", "feet")
    movements = [(axis,) for axis in (*axes, "base")] + list(combinations(axes, 2))
    controls = [
        (f"{' and '.join(parts).capitalize()} {'up' if up else 'down'}",
         _hex(selected_directions_frame(dict.fromkeys(parts, up))))
        for parts in movements for up in (True, False)
    ]
    controls.extend((label, _hex(packet)) for label, packet in (
        ("Home and whole-bed down", commands.MOVE_ALL_DOWN),
        ("Whole-bed up", commands.MOVE_ALL_UP),
        ("Release on Standard or Advanced", commands.MOVE_STOP),
        ("Release on TD3 or Advanced with alarm", commands.WAKE),
        ("Completed staged drive", commands.MOVE_STOP),
        ("Toggle under-bed light", commands.LIGHTS_TOGGLE),
        ("Reset defaults", commands.RESET_DEFAULTS),
        ("Next massage mode", commands.MASSAGE_MODE_STEP),
        ("Back massage intensity up", commands.MASSAGE_HEAD_UP),
        ("Back massage intensity down", commands.MASSAGE_HEAD_DOWN),
        ("Leg massage intensity up", commands.MASSAGE_FOOT_UP),
        ("Leg massage intensity down", commands.MASSAGE_FOOT_DOWN),
        ("Both massage intensities up", commands.MASSAGE_ALL_UP),
        ("Both massage intensities down", commands.MASSAGE_ALL_DOWN),
        ("Automatic drive on", build_automatic_drive(True)),
        ("Automatic drive off", build_automatic_drive(False)),
        ("One-time recurrence", build_timer_recurrence(0, 0)),
        ("Daily recurrence", build_timer_recurrence(
            BED_CONTROL_6_2.alarm_recurrence_count, BED_CONTROL_6_2.alarm_recurrence_minutes,
        )),
        ("Query timer 1", timer_channel_frame()),
        ("Clear timer 1", timer_channel_frame(clear=True)),
    ))
    for i, (recall, save) in enumerate(
        zip(BED_CONTROL_6_2.memory_opcodes, BED_CONTROL_6_2.save_opcodes, strict=True), start=1,
    ):
        controls.extend(((f"Recall favorite {i}", _hex(control_frame(recall))),
                         (f"Save favorite {i}", _hex(control_frame(save)))))
    for label, zones in (
        ("Massage off", ()), ("Back massage only", ("back",)), ("Leg massage only", ("legs",)),
        ("Both massage zones", ("back", "legs")),
    ):
        controls.append((label, " → ".join(map(_hex, massage_selection_frames(frozenset(zones))))))
    stages = [" and ".join(axis for axis in axes if axis in stage) for stage in LA10_STAGES_UP]
    return _block(
        _table(("Control", "Bytes"), controls),
        _table(("Setting", "Value"), (
            ("Detect mask characteristic", f"`{BED_CONTROL_DETECT_MASK_UUID}`"),
            ("Movement and favorite refresh", f"{BED_CONTROL_6_2.hold_interval_ms} ms after each completed dispatch"),
            ("Massage zone gap", f"{BED_CONTROL_6_2.massage_zone_gap_s * 1000:g} ms"),
            ("LA10 High order", " → ".join(stages)),
            ("LA10 Flat order", " → ".join(reversed(stages))),
            ("LA10 wait for an axis to start", f"{LA10_STAGE_TIMEOUT_S:g} s per stage"),
            ("Max Bluetooth name length", f"{BED_CONTROL_6_2.name_code_units} UTF-16 code units"),
        )),
    )


BLOCKS.append(("docs/beds/linak.md", "linak-bed-control-6-2", bed_control_6_2))
