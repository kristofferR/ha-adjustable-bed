"""Avanti Motion model, control and timing tables."""

from datetime import datetime

from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles.jiecang import (
    AVANTI_DATA_NOTIFY_MS,
    AVANTI_MODELS,
    AVANTI_MOTION,
    AVANTI_PICKER_DELAY_MS,
    AVANTI_RESUME,
    MOTION_LIGHT_TIMERS,
    MOTION_LIGHT_TOGGLE,
    MOTION_NAME_NOTIFY_MS,
    MOTION_RENAME_REPEAT_MS,
    is_bilateral,
    massage_command,
    memory_command,
    motion_command,
    motor_count,
    preset_command,
    wake_schedule,
)
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    profile = AVANTI_MOTION
    models = []
    movements = []
    for model in AVANTI_MODELS.values():
        layout = model.layout
        axes = profile.layouts[layout]
        split = "right_back" in axes
        names = {"head": "neck"}
        if split:
            names["back"] = "left back"
        if is_bilateral(layout):
            names["legs"] = "left legs"
        labels = [names.get(axis, axis.replace("_", " ")) for axis in axes]
        zones = "Left and right" if split else "Head and foot"
        models.append((
            model.label, str(motor_count(layout)), ", ".join(labels),
            zones if model.massage else "None",
            "Light and automatic light" if model.human else "Light" if model.light else "None",
        ))
        for axis, label in zip(axes, labels, strict=True):
            row = (
                label.capitalize(), _hex(motion_command(profile, layout, axis, True)),
                _hex(motion_command(profile, layout, axis, False)),
            )
            if row not in movements:
                movements.append(row)

    rows = []
    for layout, prefix in (("standard_2", ""), ("standard_4_bilateral", "Head and foot split, ")):
        for preset in ("flat", "zero_g", "anti_snore"):
            rows.append(((prefix + preset.replace("_", " ")).capitalize(), _hex(preset_command(layout, preset))))
        divided = is_bilateral(layout)
        rows.extend((
            ((prefix + "stop massage").capitalize(), _hex(codec.massage_stop(bilateral=divided))),
            ((prefix + "change massage pattern").capitalize(), _hex(codec.massage_mode(bilateral=divided))),
        ))
    rows.extend((
        ("Yoga", _hex(preset_command("standard_2", "yoga"))),
        ("Movement release", _hex(codec.SHORT_RELEASE)),
        ("Automatic light", _hex(codec.AUTOMATIC_LIGHT_TOGGLE)),
        ("White at full brightness, ten minutes", _hex(codec.rgb(255, 255, 255, 100, 600, True))),
        (f"Second power command after {MOTION_LIGHT_TOGGLE[0]} ms", _hex(MOTION_LIGHT_TOGGLE[1])),
        ("Clock example", _hex(codec.clock(datetime(2023, 1, 1)))),
        ("Daily wake alarm at 07:00, zero gravity", _hex(codec.alarm(True, (True,) * 7, 7, 0, "zero_g", 1, 1))),
        ("FF06 name Bed1", _hex(b"Bed1")), ("FE63 name Bed1", _hex(codec.g3_name(b"Bed1"))),
    ))
    for slot in range(1, profile.memory_slots + 1):
        for save in (False, True):
            rows.append((f"{'Save' if save else 'Recall'} memory {slot}", _hex(memory_command(profile, slot, save=save))))
    massage = _table(("Zone", "Off", "Low", "Medium", "High"), (
        (label, *(_hex(massage_command(profile, layout, zone, n)) for n in range(len(profile.massage_levels))))
        for layout, zone, label in (
            ("standard_2", "back", "Head or left on head split"),
            ("standard_2", "legs", "Foot"),
            ("standard_3_split_upper", "right", "Right on head split"),
            ("standard_4_independent_feet", "back", "Left on head and foot split"),
            ("standard_4_independent_feet", "right", "Right on head and foot split"),
        )
    ))
    timing = _table(("Control", "Milliseconds"), (
        ("Subscribe to data after discovery", str(AVANTI_DATA_NOTIFY_MS)),
        ("Subscribe to the name channel after data subscription", str(MOTION_NAME_NOTIFY_MS)),
        ("Send a brightness or timer change", str(AVANTI_PICKER_DELAY_MS)),
        ("Repeat the Bluetooth name write", str(MOTION_RENAME_REPEAT_MS)),
        ("Motor or Flat repeat interval", str(profile.hold.repeat_ms)),
        ("Motor release after last movement", str(profile.hold.releases[0][0])),
        ("Memory save", ", ".join(str(i * profile.memory_save.repeat_ms) for i in range(profile.memory_save.repeats))),
        ("Refresh bed settings", ", ".join(str(t) for t, _ in AVANTI_RESUME)),
    ))
    startup = _table(("First and second send after subscribing (ms)", "Startup query"), (
        (f"{first}, {second}", _hex(frame))
        for (first, frame), (second, _) in zip(profile.bootstrap[::2], profile.bootstrap[1::2], strict=True)
    ))
    wake = _table(("Immediate wake example (ms)", "Head low, foot high, zero gravity"), (
        (str(t), _hex(frame)) for t, frame in wake_schedule(profile, "standard_2", "zero_g", 1, 3)
    ))
    return _block(
        _table(("Selection", "Motors", "Movement", "Massage", "Lighting"), models),
        _table(("Movement", "Up", "Down"), movements), _table(("Command or example", "Bytes (hex)"), rows),
        massage, "Light timer options in minutes are " + ", ".join(str(t // 60) for t in MOTION_LIGHT_TIMERS) + ".",
        timing, startup, wake,
    )
