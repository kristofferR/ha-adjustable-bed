"""Generated transport and command tables for Mattress1st Remote."""

from custom_components.adjustable_bed.codec.personal_comfort import xor
from custom_components.adjustable_bed.profiles import mattress1st as app
from scripts.codec_docs._common import _block, _hex, _table


def _render() -> str:
    commands = [
        ("Back up", (xor(app.DIRECTIONS["back_up"]),)),
        ("Back down", (xor(app.DIRECTIONS["back_down"]),)),
        ("Legs up", (xor(app.DIRECTIONS["legs_up"]),)),
        ("Legs down", (xor(app.DIRECTIONS["legs_down"]),)),
        ("Lift release / Stop", (xor(app.LIFT_RELEASE),)),
        ("Head lift target, 25", (app.value_frame(app.LIFT_TARGETS["head"], 25),)),
        ("Foot lift target, 10", (app.value_frame(app.LIFT_TARGETS["foot"], 10),)),
        *((name, (xor(app.PRESETS[key]),)) for key, name in (
            ("flat", "Flat"), ("zero_g", "Zero gravity"), ("anti_snore", "Anti-snore"),
        )),
        *(
            (f"{action} memory {slot}", (app.memory(slot, save=action == "Save"),))
            for slot in range(1, app.MEMORY_SLOTS + 1) for action in ("Recall", "Save")
        ),
        *(
            (key.replace("_", " ").capitalize(), (xor(opcode), xor(app.MASSAGE_RELEASE)))
            for key, opcode in app.MASSAGE_STEPS.items()
        ),
        ("Stop massage", (xor(app.MASSAGE_STOP),)),
        *((f"{zone.capitalize()} massage level, 5", (
            app.value_frame(opcode, 5),
        )) for zone, opcode in app.MASSAGE_LEVELS.items()),
        ("Full massage", app.full_massage()),
        *((f"Massage wave {n}", app.wave(opcode)) for n, opcode in enumerate(app.WAVES, 1)),
        ("Toggle under-bed light", (app.NIGHTLIGHT_TOGGLE,)),
        ("Light brightness, level 5", (app.nightlight_brightness(5),)),
        ("Light timeout, 5 minutes", (app.nightlight_timeout(300),)),
        ("Disable light timeout", (app.nightlight_timeout(0),)),
    ]
    return _block(
        _table(
            ("Role", "UUID"),
            [("Service", f"`{app.SERVICE_UUID}`"), ("Control", f"`{app.CONTROL_UUID}`")],
        ),
        _table(
            ("Command", "Frames in order"),
            [(name, " → ".join(map(_hex, frames))) for name, frames in commands],
        ),
    )


BLOCKS = [("docs/beds/reverie.md", "reverie-mattress1st", _render)]
