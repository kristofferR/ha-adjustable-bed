"""Intellibed's implemented controls, grouped under their proven codecs."""

from custom_components.adjustable_bed.profiles.intellibed import (
    COLOR_OFFSETS_MS,
    HHC_TIMER_INCREMENT,
    MOVE_INTERVAL_MS,
    PROFILES,
)
from scripts.codec_docs._common import _block, _hex, _table


def controls(key: str) -> str:
    p = PROFILES[key]
    colors = ()
    if p.colors:
        power_at, *components_at = COLOR_OFFSETS_MS
        colors = (
            _table(
                ("Color", f"Power on at {power_at} ms",
                 *(f"Component at {offset} ms" for offset in components_at)),
                (
                    (color.label, _hex(p.encode(p.actions["light_on"])), *map(_hex, color.frames()))
                    for color in p.colors.values()
                ),
            ),
        )
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            (
                ("Write (HA acknowledged path)", f"`{p.write_service}`", f"`{p.write_uuid}`"),
                ("Subscribe", f"`{p.notify_service}`", f"`{p.notify_uuid}`"),
                (
                    "App UI dispatch filter, not a subscription",
                    "Not applicable",
                    f"`{p.ui_notify_uuid}`",
                ),
            ),
        ),
        _table(
            ("Control", "Bytes", "Delay"),
            (
                *((action.label, _hex(p.encode(action)), f"{action.delay_ms} ms, once")
                  for action in (*p.actions.values(), *p.presets.values(), *p.timers.values())),
                *((action.label, _hex(p.encode(action)), f"Every {MOVE_INTERVAL_MS} ms while held")
                  for action in p.movements.values()),
                *([("Increase massage timer", _hex(HHC_TIMER_INCREMENT), "0 ms, once")]
                  if p.timers else []),
            ),
        ),
        *colors,
    )


BLOCKS = [
    ("docs/beds/keeson.md", "intellibed-old", lambda: controls("old")),
    ("docs/beds/motomotion.md", "intellibed-hhc", lambda: controls("hhc")),
]
