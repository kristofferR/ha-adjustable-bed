"""Smart Bed and Smart Bed LEA control, query and timing tables."""

from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles.jiecang import (
    LEA_LIGHT_TOGGLE,
    LEA_MASSAGE_PAGE,
    LEA_MASSAGE_TIMER,
    LEA_MODELS,
    LEA_QUERY_ACTUATORS,
    LEA_QUERY_TIMER,
    LEA_STRENGTH_SETTLE_MS,
    LEA_TIMER_QUERY_MS,
    LEA_TOUCH_UP,
    QUERY_VIBRATION,
    SMART_BED_LEA,
    massage_command,
    memory_command,
    motion_command,
    preset_command,
)
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    profile, layout = SMART_BED_LEA, "standard_2"
    names = {"back": "Back", "both": "Back and legs", "legs": "Legs"}
    controls = [
        *((preset.replace("_", " ").capitalize(), preset_command(layout, preset)) for preset in ("flat", "zero_g", "anti_snore")),
        *((f"{action} memory {slot} (app: {'ABC'[slot - 1]})", memory_command(profile, slot, save=action == "Save"))
          for slot in range(1, profile.memory_slots + 1) for action in ("Recall", "Save")),
        ("Light toggle", LEA_LIGHT_TOGGLE),
        ("Start massage", codec.massage_start()), ("Stop massage", codec.massage_stop()),
        ("Change massage mode", codec.massage_mode()), ("Cycle massage timer", LEA_MASSAGE_TIMER),
        ("Touch-up (status query)", LEA_TOUCH_UP),
    ]
    queries = {LEA_QUERY_ACTUATORS: "Positions and light", QUERY_VIBRATION: "Massage strength", LEA_QUERY_TIMER: "Massage timer"}
    return _block(
        _table(("Bed type", "Massage", "Light"), (
            (model.label.split(" (")[0], *("yes" if fitted else "no" for fitted in (model.massage, model.light)))
            for model in LEA_MODELS.values()
        )),
        _table(("Movement", "Up", "Down"), (
            (names[axis], *(_hex(motion_command(profile, layout, axis, up)) for up in (True, False)))
            for axis in profile.layouts[layout]
        )),
        _table(("Control", "Bytes (hex)"), ((label, _hex(frame)) for label, frame in controls)),
        _table(("Massage strength", "Head", "Foot"), (
            (str(level), *(_hex(massage_command(profile, layout, zone, level)) for zone in ("back", "legs")))
            for level in range(len(profile.massage_levels))
        )),
        _table(("Gesture", "Milliseconds"), (
            ("Movement repeat while held", str(profile.hold.repeat_ms)),
            ("Touch-up after letting go", str(profile.hold.releases[0][0])),
            ("Timer query after a massage timer step", str(LEA_TIMER_QUERY_MS)),
            ("Ignore reported strength after a change", str(LEA_STRENGTH_SETTLE_MS)),
        )),
        _table(("Query", "Bytes (hex)", "After subscribing (ms)", "After the first position report (ms)"), (
            (label, _hex(query), *(
                ", ".join(str(offset) for offset, frame in schedule if frame == query) or "none"
                for schedule in (profile.bootstrap, LEA_MASSAGE_PAGE)
            )) for query, label in queries.items()
        )),
    )
