"""Best Mattress Power Base profile tables for the Richmat guide."""

from custom_components.adjustable_bed.beds.best_mattress_power.labels import item_label
from custom_components.adjustable_bed.codec import richmat
from custom_components.adjustable_bed.profiles import best_mattress as profile

from ._common import _block, _table

GUIDE = "docs/beds/richmat.md"


def _key(code: int) -> str:
    return richmat.function(code).hex(" ").upper()


def render_models() -> str:
    return _block(
        _table(
            (
                "Model",
                "Additional motors",
                "Presets and memories",
                "Wake alarm",
                "Light",
                "Massage",
                "Bluetooth speaker",
            ),
            (
                (
                    profile.VARIANTS[code],
                    ", ".join(axis.replace("_", " ") for axis in model.normal_axes
                              if axis not in ("back", "legs")) or "–",
                    ", ".join(
                        profile.PRESET_ITEMS.get(item.name, item_label(item.name) or item.name)
                        .replace("_", " ")
                        for item in model.presets
                    ) or "–",
                    ("Repeat" if "repeat_alarm" in model.capabilities else "Countdown")
                    if model.alarms else "–",
                    "Toggle" if any(item.name == "BedLight" for item in model.motor_utilities)
                    else "–",
                    "Strength, mode" + (
                        ", timer" if any(item.name.endswith("MinuteTimer") for item in model.massage)
                        else ""
                    ) if model.massage else "–",
                    "Toggle" if any(item.name == "MusicBlueToothSwitch" for item in model.massage)
                    else "–",
                )
                for code in (*profile.PICKER, "VORM")
                for model in (profile.MODELS[code],)
            ),
        )
    )


def render_commands() -> str:
    return _block(
        _table(
            ("Control", "Framed up or recall", "Framed down or save"),
            [
                *(
                    (axis.replace("_", " "), _key(up), _key(down))
                    for axis, (up, down) in profile.MOTOR_KEYS.items()
                ),
                ("BM5000 lumbar", _key(0x41), _key(0x42)),
                ("Reset zero gravity position", _key(0x62), "–"),
                ("Sleep soothing", _key(0x86), "–"),
                ("Memory 3 (RERN)", _key(0x30), _key(0x2D)),
                *(
                    (preset.replace("_", " "), _key(recall), _key(save))
                    for preset, (recall, save) in profile.PRESETS.items()
                ),
                *(
                    (f"Massage timer ({minute} min)", _key(code), "–")
                    for minute, code in profile.TIMERS.items()
                ),
            ],
        )
    )


def render_probes() -> str:
    return _block(
        _table(
            ("Probe", "Framed", "Nordic"),
            (
                (
                    action.removeprefix("deviceFunctionItem").removeprefix(
                        "deviceFunctionVersionOne"
                    )
                    or "Check lumbar mattress",
                    richmat.function(code, action=action).hex(" ").upper(),
                    richmat.function(code, action=action, single=True).hex(" ").upper(),
                )
                for action, code in (
                    (profile.EXIT_LIMIT, 0),
                    *profile.PROBES,
                    *profile.VERSION_ONE_PROBES,
                )
            ),
        )
    )


BLOCKS = (
    (GUIDE, "best-mattress-power-models", render_models),
    (GUIDE, "best-mattress-power-commands", render_commands),
    (GUIDE, "best-mattress-power-probes", render_probes),
)
