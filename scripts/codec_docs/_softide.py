"""Softide tables over the shared AA codec and independent app profile."""

import json
from collections import Counter
from functools import cache
from pathlib import Path

from custom_components.adjustable_bed.profiles import softide as app
from custom_components.adjustable_bed.profiles import softide_335

from ._common import _block, _hex, _table

GUIDE = "docs/beds/sleep-assistant.md"


def profiles() -> str:
    return _block(
        _table(
            ("Model", "Primary remote", "Care remote", "Controls", "Primary programs"),
            (
                (
                    label,
                    app.SoftideProfile(key).layout or "None",
                    app.SoftideProfile(key, "care").layout or "None",
                    ", ".join(app.SoftideProfile(key).controls),
                    ", ".join(app.PROGRAMS[a][0] for a in app.SoftideProfile(key).programs),
                )
                for key, label in app.MODELS.items()
            ),
        )
    )


def commands() -> str:
    return _block(
        _table(
            ("Control", "Frame"),
            ((name.replace("_", " "), _hex(app.frame(name))) for name in app.WORDS),
        )
    )


def auxiliary() -> str:
    from custom_components.adjustable_bed.codec.sleep_assistant import SOFTIDE_LITERALS

    return _block(
        _table(
            ("Action", "Frame"),
            ((name.replace("_", " "), _hex(app.frame(name))) for name in SOFTIDE_LITERALS),
        )
    )


def programs() -> str:
    return _block(
        _table(
            ("Program", "Offset", "Frame"),
            (
                (label, f"{at} ms", _hex(frame))
                for action, (label, _) in app.PROGRAMS.items()
                for at, frame in app.program(action)
            ),
        )
    )


def timing() -> str:
    return _block(
        _table(
            ("Operation", "Schedule"),
            (
                ("Held motion", f"Immediate, then every {app.REFRESH_MS} ms"),
                ("Primary app ceiling", f"{app.PRIMARY_TIMEOUT_MS} ms; timer ends refresh"),
                ("Care app ceiling", "None; Home Assistant bounds every hold"),
                ("Primary release", "One immediate STOP"),
                ("Care release", "End refresh; no packet"),
                ("Massage follow-up", f"{app.QUERY_DELAY_MS} ms after action"),
                (
                    "Optional first-use massage preparation",
                    f"{app.FREQUENCY_DELAY_MS} ms before action",
                ),
                ("Program stages", ", ".join(f"{ms} ms" for ms in app.PROGRAM_OFFSETS_MS)),
                ("GATT request pacing", f"{app.REQUEST_DELAY_MS} ms"),
                ("Connection timeout", "10 s"),
                ("Startup writes", "None"),
                ("Moon display gate", f"{app.MOON_DISPLAY_SECONDS} s"),
                ("Moon packet gate", f"Reject elapsed intervals <= {app.MOON_GATE_MS} ms; every packet resets its clock"),
                ("Moon new-sample budget", str(app.MOON_SAMPLE_LIMIT)),
                ("Moon and Smart relaxation start", f"{app.SENSOR_START_DELAY_MS} ms after launch"),
                ("Moon stop completion", f"{app.MOON_END_DELAY_MS} ms after requesting Rest pose"),
                ("Moon countdown", f"{app.SENSOR_PROGRAM_SECONDS['one_button_sleep']} s"),
                ("Smart relaxation countdown", f"{app.SENSOR_PROGRAM_SECONDS['smart_relaxation']} s"),
                (
                    "Home Assistant tap policy",
                    "3 refreshes; held controls use the gesture duration",
                ),
            ),
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            (
                ("Write", app.SERVICE, app.WRITE),
                ("Notify", app.SERVICE, app.NOTIFY),
            ),
        )
    )


BLOCKS = [
    (GUIDE, "softide-" + name, renderer)
    for name, renderer in (
        ("profiles", profiles),
        ("transport", transport),
        ("commands", commands),
        ("auxiliary", auxiliary),
        ("programs", programs),
        ("timing", timing),
    )
]


def sfd1_transport() -> str:
    return _block(_table(
        ("Setup option", "Service", "Write", "Notify"),
        ((route.label, route.service, route.write, route.notify) for route in softide_335.ROUTES.values()),
    ))


@cache
def _cover_name(motor: str) -> str:
    translations = Path(softide_335.__file__).parents[1] / "translations/en.json"
    covers = json.loads(translations.read_text(encoding="utf-8"))["entity"]["cover"]
    return covers[softide_335.MOTOR_TRANSLATION_KEYS.get(motor, motor)]["name"]


def _sfd1_motors(layout: str) -> str:
    controls = softide_335.movement_for_layout(layout)
    motors = dict.fromkeys(control.rpartition("_")[0] for control in controls)
    return ", ".join(map(_cover_name, motors))


def _sfd1_movement() -> list[tuple[str, bytes]]:
    """Each held key, qualified by its layouts where it departs from the usual row."""
    layouts: dict[tuple[str, bytes], list[str]] = {}
    for layout in (*softide_335.MODEL_LAYOUTS, softide_335.FALLBACK_LAYOUT):
        for control, frame in softide_335.movement_for_layout(layout).items():
            layouts.setdefault((control, frame), []).append(layout)
    variants = Counter(control for control, _ in layouts)
    rows = []
    for (control, frame), names in layouts.items():
        motor, _, direction = control.rpartition("_")
        label = f"{_cover_name(motor)} {direction}"
        if softide_335.MOVEMENT.get(control) != frame:
            label += f" ({', '.join(names)})"
        elif variants[control] > 1:
            label += " (other layouts)"
        rows.append((label, frame))
    return rows


def sfd1_commands() -> str:
    refresh = f"Immediate, then every {softide_335.REFRESH_MS} ms while held"
    release = " and ".join(f"{offset} ms" for offset in softide_335.RELEASE_OFFSETS_MS)
    return _block(_table(
        ("Control", "Frame", "Schedule"),
        (
            *((name, _hex(frame), refresh) for name, frame in _sfd1_movement()),
            *((name, _hex(frame), "Once per press") for name, frame in softide_335.PRESETS.items()),
            *((name, _hex(frame), "Once per press") for name, frame in (
                ("Anti-snore", softide_335.ANTI_SNORE), ("Movie", softide_335.MOVIE),
                ("Reading", softide_335.READING), ("Light toggle", softide_335.LIGHT_TOGGLE),
                ("Head massage", softide_335.MASSAGE_HEAD), ("Foot massage", softide_335.MASSAGE_FOOT),
                ("Head and foot massage", softide_335.MASSAGE_BOTH),
                ("Stop massage", softide_335.MASSAGE_STOP),
                ("Massage timer step", softide_335.MASSAGE_TIMER),
            )),
            ("Key release", _hex(softide_335.RELEASE), f"{release} after the press ends"),
        ),
    ))


def softide_335_models() -> str:
    fallback = ", ".join(
        model for model in softide_335.MODEL_CHOICES
        if softide_335.layout_for_model(model) == softide_335.FALLBACK_LAYOUT
    )
    return _block(_table(
        ("Remote layout", "Model IDs", "Movement"),
        (
            *(
                (layout, ", ".join(map(str, models)), _sfd1_motors(layout))
                for layout, models in softide_335.MODEL_LAYOUTS.items()
            ),
            (softide_335.FALLBACK_LAYOUT, fallback, _sfd1_motors(softide_335.FALLBACK_LAYOUT)),
        ),
    ))


BLOCKS.extend([
    (GUIDE, "softide-335-models", softide_335_models),
    (GUIDE, "softide-335-transport", sfd1_transport),
    (GUIDE, "softide-335-commands", sfd1_commands),
])
