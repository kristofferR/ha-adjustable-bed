"""Best Mattress Power Base profile tables for the Richmat guide."""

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
                    model.label,
                    ", ".join(axis.replace("_", " ") for axis in model.extra_axes) or "–",
                    ", ".join(preset.replace("_", " ") for preset in model.presets) or "–",
                    "Countdown" if model.alarm_actions else "–",
                    "Toggle" if model.light else "–",
                    "Strength, mode, timer" if model.massage else "–",
                    "Toggle" if model.speaker else "–",
                )
                for model in profile.MODELS.values()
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
