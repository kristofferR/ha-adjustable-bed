"""Layout, gesture and session tables for 智能床遥控器."""

from itertools import batched

from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import richmat_blbm as p

from ._common import Block, _block, _hex, _table


def render() -> str:
    labels = {
        "head_up": "Head up", "head_down": "Head down",
        "feet_up": "Foot up", "feet_down": "Foot down",
        "flat": "Flat", "zero_g": "Zero gravity", "anti_snore": "Anti-snore",
    }

    def keys():
        for layout, model in p.LAYOUTS.items():
            profile = model.profile
            for button, code in (profile.codes or {}).items():
                yield layout, labels[button], _hex(profile.frame(code))
            for slot, (recall, save) in enumerate(profile.memory, 1):
                yield layout, f"Recall memory {slot}", _hex(profile.frame(recall))
                yield layout, f"Save memory {slot}", _hex(profile.frame(save))
            for _key, label, code in model.long_press_presets:
                yield layout, label, _hex(profile.frame(code))

    return _block(
        _table(("Layout choice", "Memory slots", "Additional long presses"), (
            (model.label, str(len(model.profile.memory)), ", ".join(
                label for _, label, _ in model.long_press_presets
            ) or "None")
            for model in p.LAYOUTS.values()
        )),
        _table(("Layout", "Control", "Write"), keys()),
        _table(("Operation", "Write or reply", "Timing"), (
            ("Startup", _hex(p.STARTUP), f"{p.STARTUP_MS} ms after selecting the writer"),
            ("Movement refresh", "Repeat direction key", f"Immediately, then every {p.TICK_MS} ms"),
            ("Movement release", _hex(codec.command(codec.STOP)), "Immediately on release"),
            ("Tap release", _hex(codec.command(codec.STOP)), f"{p.TICK_MS} ms after the key"),
            ("Confirmed long press", "Long-press key, then release",
             f"Key at {p.LONG_PRESS_MS} ms, release {p.TICK_MS} ms later"),
            ("Set alarm (256 minute example)",
             " / ".join(_hex(frame) for frame in codec.countdown(256, p.ALARM_QUALIFIER)),
             f"Writes {p.ALARM_SPACING_MS} ms apart"),
            ("Disable alarm", " / ".join(_hex(frame) for frame in codec.countdown(0, 0)),
             f"Writes {p.ALARM_SPACING_MS} ms apart"),
            ("Alarm on reply", _hex(p.ALARM_ON), "Notification"),
            ("Alarm off reply", _hex(p.ALARM_OFF), "Notification"),
        )),
        "<details><summary>Bluetooth local-name prefixes</summary>\n\n"
        + "\n".join(", ".join(f"`{alias}`" for alias in aliases) for aliases in batched(
            sorted(p.SCAN_PREFIXES), 12, strict=False,
        ))
        + "\n\n</details>",
    )


BLOCKS: tuple[Block, ...] = (("docs/beds/richmat.md", "richmat-blbm", render),)
