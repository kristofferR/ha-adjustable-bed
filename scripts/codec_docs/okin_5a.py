"""Generated blocks of the Okin 5A codec guide."""

from __future__ import annotations

from typing import get_args

from custom_components.adjustable_bed import controller_factory
from custom_components.adjustable_bed.codec import okin_5a as okin_5a_codec
from custom_components.adjustable_bed.codec import okin_cb37
from custom_components.adjustable_bed.const import (
    BED_TYPE_STAR_ELEVATE,
)
from custom_components.adjustable_bed.profiles import okin_5a as okin_5a_profiles
from custom_components.adjustable_bed.profiles import rize_aviada as aviada
from custom_components.adjustable_bed.profiles import rize_contempo_iii as rize
from custom_components.adjustable_bed.profiles import sealy, sleep_spa
from custom_components.adjustable_bed.profiles.ifit import IFIT
from custom_components.adjustable_bed.profiles.ifit_transformer import IFIT_TRANSFORMER
from custom_components.adjustable_bed.profiles.jerome_c3 import JEROME_C3
from custom_components.adjustable_bed.profiles.m_firm_900 import M_FIRM_900
from custom_components.adjustable_bed.profiles.power_bob_ultra import POWER_BOB_ULTRA
from custom_components.adjustable_bed.profiles.rize_clarity_ii import RIZE_CLARITY_II
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/okin-5a.md"

_OKIN_5A_NAMES = {
    "okin_7byte": "Nectar",
    "okin_nordic": "Mattress Firm 900 / iFlex",
    "okin_cb35": "Sealy Posturematic (CB35)",
    "star_elevate": "DewertOkin ELEVATE",
}
# Controllers the factory registry builds over each profile; ELEVATE has its own branch.
_OKIN_5A_CONTROLLERS = {
    "okin_7byte": ("okin_7byte", "Okin7ByteController"),
    "okin_nordic": ("okin_nordic", "OkinNordicController"),
    "okin_cb35": ("okin_cb35", "OkinCB35Controller"),
}
_OKIN_5A_TRANSPORT_NAMES: dict[okin_5a_codec.TransportKey, str] = {
    "okin": "Okin",
    "nus": "Nordic UART",
}
_OKIN_5A_LABELS: dict[okin_5a_profiles.Action, str] = {
    "stop": "STOP",
    "head_up": "Head up (ELEVATE actuator 1 up)",
    "head_down": "Head down (ELEVATE actuator 1 down)",
    "feet_up": "Foot up (ELEVATE actuator 2 up)",
    "feet_down": "Foot down (ELEVATE actuator 2 down)",
    "lumbar_up": "Lumbar up",
    "lumbar_down": "Lumbar down",
    "neck_up": "Neck up",
    "neck_down": "Neck down",
    "hips_up": "Hips up (Head End Tilt cover)",
    "hips_down": "Hips down (Head End Tilt cover)",
    "both_up": "Both actuators up",
    "both_down": "Both actuators down",
    "interrupt": "Group interrupt",
    "flat": "Flat",
    "zero_g": "Zero-G",
    "anti_snore": "Anti-Snore",
    "lounge": "Lounge",
    "tv": "TV",
    "incline": "Incline",
    "memory_1": "Memory 1 recall",
    "memory_2": "Memory 2 recall",
    "massage_toggle": "Massage toggle (also head and foot toggles)",
    "massage_on": "Massage on",
    "massage_off": "Massage off",
    "massage_mode": "Massage mode step (wave)",
    "massage_up": "Massage intensity up",
    "massage_down": "Massage intensity down",
    "massage_head_up": "Head massage strength up",
    "massage_head_down": "Head massage strength down",
    "massage_foot_up": "Foot massage strength up",
    "massage_foot_down": "Foot massage strength down",
    "light_on": "Light on",
    "light_off": "Light off",
    "light_toggle": "Light toggle (controller method; HA hides the button)",
    "light_brightness_up": "Light brightness up (controller method, no entity)",
    "light_brightness_down": "Light brightness down (controller method, no entity)",
    "light_color": "Light color change (controller method, no entity)",
}
_OKIN_5A_GROUPS: dict[str, tuple[okin_5a_profiles.Action, ...]] = {
    "motors": (
        "head_up",
        "head_down",
        "feet_up",
        "feet_down",
        "lumbar_up",
        "lumbar_down",
        "neck_up",
        "neck_down",
        "hips_up",
        "hips_down",
        "both_up",
        "both_down",
        "stop",
        "interrupt",
    ),
    "presets": (
        "flat",
        "zero_g",
        "anti_snore",
        "lounge",
        "tv",
        "incline",
        "memory_1",
        "memory_2",
    ),
    "massage": (
        "massage_toggle",
        "massage_on",
        "massage_off",
        "massage_mode",
        "massage_up",
        "massage_down",
        "massage_head_up",
        "massage_head_down",
        "massage_foot_up",
        "massage_foot_down",
    ),
    "lights": (
        "light_on",
        "light_off",
        "light_toggle",
        "light_brightness_up",
        "light_brightness_down",
        "light_color",
    ),
}


def bed_types() -> dict[str, tuple[str, ...]]:
    """Bed types per profile, from the factory registry; ``tests`` check them against it."""
    registry = controller_factory._SIMPLE_CONTROLLERS
    return {
        **{
            key: tuple(
                bed_type
                for bed_type, spec in registry.items()
                if (spec.module, spec.class_name) == controller
            )
            for key, controller in _OKIN_5A_CONTROLLERS.items()
        },
        "star_elevate": (BED_TYPE_STAR_ELEVATE,),
        **dict.fromkeys(sealy.PROFILES, ("sealy_posturematic",)),
    }


def _okin_5a_tap(tap: okin_5a_profiles.Tap) -> str:
    return f"{tap.repeats} × {tap.repeat_ms} ms" if tap.repeats > 1 else "once"


def render_okin_5a_profiles() -> str:
    profiles = okin_5a_profiles.PROFILES
    types = bed_types()
    summary = _table(
        ("Profile", "Bed types", "Transport", "Writes", "Wake, once per session"),
        (
            (
                _OKIN_5A_NAMES[key],
                ", ".join(f"`{bed_type}`" for bed_type in types[key]),
                _OKIN_5A_TRANSPORT_NAMES[profile.transport],
                "with response" if profile.write_with_response else "without response",
                ", ".join(_hex(frame) for frame in profile.wake)
                + (" (with response)" if profile.wake_with_response else "")
                if profile.wake
                else "none",
            )
            for key, profile in profiles.items()
        ),
    )
    timing = _table(
        ("Profile", "Presets and memory recall", "STOP", "Light off"),
        (
            (
                _OKIN_5A_NAMES[key],
                _okin_5a_tap(profile.recall),
                _okin_5a_tap(profile.stop),
                _okin_5a_tap(profile.lights_off) if "light_off" in profile.frames else "n/a",
            )
            for key, profile in profiles.items()
        ),
    )
    return _block(
        "### Profile summary",
        summary,
        "### Timing",
        "Motor movement repeats at the entry's motor pulse count and delay, then sends "
        "STOP. Massage and light commands are single writes unless listed here.",
        timing,
    )


def render_okin_5a_transports() -> str:
    profiles = okin_5a_profiles.PROFILES
    return _block(
        _table(
            ("Transport", "Service", "Write", "Notify", "Profiles"),
            (
                (
                    _OKIN_5A_TRANSPORT_NAMES[key],
                    f"`{transport.service_uuid}`",
                    f"`{transport.write_uuid}`",
                    f"`{transport.notify_uuid}`",
                    ", ".join(
                        _OKIN_5A_NAMES[name]
                        for name, profile in profiles.items()
                        if profile.transport == key
                    ),
                )
                for key, transport in okin_5a_codec.TRANSPORTS.items()
            ),
        )
    )


def _okin_5a_commands(group: str) -> str:
    profiles = okin_5a_profiles.PROFILES
    missing = set(get_args(okin_5a_profiles.Action)) - {
        action for actions in _OKIN_5A_GROUPS.values() for action in actions
    } - set(IFIT.frames) - set(rize.RIZE_CONTEMPO_III.frames) - set(M_FIRM_900.frames) - set(POWER_BOB_ULTRA.frames) - set(aviada.RIZE_AVIADA.frames)
    if missing:
        raise ValueError(f"Okin 5A actions without a command table: {sorted(missing)}")
    return _block(
        _table(
            ("Command", *(_OKIN_5A_NAMES[key] for key in profiles)),
            (
                (
                    _OKIN_5A_LABELS[action],
                    *(
                        _hex(frame) if (frame := profile.frames.get(action)) else "n/a"
                        for profile in profiles.values()
                    ),
                )
                for action in _OKIN_5A_GROUPS[group]
            ),
        )
    )


def render_okin_5a_connection() -> str:
    profiles = okin_5a_profiles.PROFILES
    frames = {
        okin_5a_codec.MATTRESSFIRM_HANDSHAKE: "Mattress Firm handshake",
        okin_5a_codec.WAKE: "Wake / keep connected",
    }
    return _block(
        _table(
            ("Frame", "Bytes (hex)", "Sent by"),
            (
                (
                    name,
                    _hex(frame),
                    ", ".join(
                        _OKIN_5A_NAMES[key]
                        + (
                            f" ({profile.wake.index(frame) + 1} of {len(profile.wake)})"
                            if len(profile.wake) > 1
                            else ""
                        )
                        for key, profile in profiles.items()
                        if frame in profile.wake
                    ),
                )
                for frame, name in frames.items()
            ),
        )
    )


# Each StarCode encoder: its layout and an example built from frozen vector fields.
_OKIN_5A_STARCODE: tuple[tuple[str, str, bytes], ...] = (
    ("Normal", "`5A 01 [32-bit word, big-endian] A5`", okin_5a_codec.normal(0x00000800)),
    (
        "Setting",
        "`5A E0 04 [parameter] [value] [value 2] [value 3] A5`",
        okin_5a_codec.extended(0x06, 0x03, 0x03),
    ),
    ("Position target", "`5A F0 03 [axis] [target] 00 A5`", okin_5a_codec.position_target(2, 50)),
    ("Request", "`5A [code] 00 A5`", okin_5a_codec.request(0xB0)),
    (
        "Clock",
        "`5A 14 07 [seven field bytes] A5`",
        okin_5a_codec.clock((0x4A, 7, 16, 4, 13, 45, 30)),
    ),
)


def render_okin_5a_starcode() -> str:
    return _block(
        _table(
            ("Frame", "Layout", "Example"),
            ((name, layout, _hex(frame)) for name, layout, frame in _OKIN_5A_STARCODE),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "okin-5a-profiles", render_okin_5a_profiles),
    (GUIDE, "okin-5a-transports", render_okin_5a_transports),
    (GUIDE, "okin-5a-connection", render_okin_5a_connection),
    (GUIDE, "okin-5a-motors", lambda: _okin_5a_commands("motors")),
    (GUIDE, "okin-5a-presets", lambda: _okin_5a_commands("presets")),
    (GUIDE, "okin-5a-massage", lambda: _okin_5a_commands("massage")),
    (GUIDE, "okin-5a-lights", lambda: _okin_5a_commands("lights")),
    (GUIDE, "okin-5a-starcode", render_okin_5a_starcode),
]


def render_sealy_commands() -> str:
    return "\n".join(
        _table(
            ("Control", "Bytes"),
            ((key.replace("_", " "), _hex(frame)) for key, frame in sealy.FRAMES.items()),
        )
    )


def render_sealy_timing() -> str:
    return "\n".join(
        _table(
            ("Operation", "Behavior"),
            (
                ("Bed type", "`sealy_posturematic`"),
                ("Product choices", ", ".join(sealy.LAYOUTS.values())),
                ("Movement refresh", f"{sealy.REFRESH_MS} ms; single UI dispatch waits 50 ms"),
                ("Ordinary and one-touch STOP", f"2 writes, {sealy.REFRESH_MS} ms apart"),
                ("Massage toggle/on/off", f"2 writes, {sealy.REFRESH_MS} ms apart"),
                (
                    "Programming and non-Element reset",
                    f"{sealy.PROGRAM_MS} ms finite hold, then ordinary release",
                ),
                ("Element reset", f"Ordinary STOP twice, then one reset at {sealy.PROGRAM_MS} ms"),
                (
                    "Startup",
                    f"Initializer with response, subscribe, send local clock, query anti-pinch and massage after {sealy.QUERY_DELAY_MS} ms",
                ),
                ("Normal write mode", "Without response"),
            ),
        )
    )


BLOCKS += [
    (GUIDE, "sealy-commands", render_sealy_commands),
    (GUIDE, "sealy-timing", render_sealy_timing),
]


def render_ifit_commands() -> str:
    return _block(_table(
        ("Control", "Bytes", "Screen refresh"),
        ((action, _hex(frame), f"{IFIT.refresh_ms[action]} ms" if action in IFIT.refresh_ms else "none")
         for action, frame in IFIT.frames.items()),
    ))


BLOCKS += [(GUIDE, "ifit-commands", render_ifit_commands)]


def _render_iflex_commands(profile: okin_5a_profiles.Okin5AProfile) -> str:
    holds = profile.execution.hold_controls or ()
    rows = [
        (action.replace("_", " ").capitalize(), _hex(frame),
         f"{profile.hold_refresh_ms} ms while held" if action in holds else "Once")
        for action, frame in profile.frames.items()
    ]
    rows.extend((
        ("Session activation", _hex(profile.wake[0]), "On the qualified live link"),
        ("Session teardown", _hex(rize.TEARDOWN), "Before intentional close"),
    ))
    return _block(_table(("Control", "Bytes", "Timing"), rows))


BLOCKS += [
    (GUIDE, "m-firm-900-commands", lambda: _render_iflex_commands(M_FIRM_900)),
    (GUIDE, "rize-contempo-iii-commands", lambda: _render_iflex_commands(rize.RIZE_CONTEMPO_III)),
    (GUIDE, "rize-clarity-ii-commands", lambda: _render_iflex_commands(RIZE_CLARITY_II)),
    (GUIDE, "jerome-c3-commands", lambda: _render_iflex_commands(JEROME_C3)),
    (GUIDE, "power-bob-ultra-commands", lambda: _render_iflex_commands(POWER_BOB_ULTRA)),
    (GUIDE, "ifit-transformer-commands", lambda: _render_iflex_commands(IFIT_TRANSFORMER)),
]



def render_rize_aviada_commands() -> str:
    profile = aviada.RIZE_AVIADA
    rows = [
        (
            action.replace("_", " ").capitalize(),
            _hex(frame),
            "Once per lift hold" if action in aviada.LIFT
            else f"Once on tap, or every {aviada.MASSAGE_REFRESH_MS} ms while held"
            if action in aviada.MASSAGE_HOLDS
            else "Once",
        )
        for action, frame in profile.frames.items()
    ]
    rows.extend((
        ("Massage intensity release", _hex(aviada.MASSAGE_RELEASE), "Before a tap or after a hold"),
        ("Session open", _hex(profile.wake[0]), "On the qualified live link"),
        ("Session close", _hex(aviada.SESSION_CLOSE), "Before intentional disconnect"),
    ))
    return _block(_table(("Control", "Bytes", "Timing"), rows))


BLOCKS += [(GUIDE, "rize-aviada-commands", render_rize_aviada_commands)]


def render_sleep_spa_commands() -> str:
    motor_labels = {"back": "Head", "legs": "Foot", "lumbar": "Lumbar", "pillow": "Neck"}
    keys = [
        (f"{motor_labels[axis]} {direction}", key)
        for axis, pair in sleep_spa.MOTORS.items()
        for direction, key in zip(("up", "down"), pair, strict=True)
    ]
    keys += [("STOP", sleep_spa.STOP)]
    keys += [(label.replace("_", " ").capitalize(), key) for label, key in sleep_spa.PRESETS.items()]
    keys += [
        ("Reset saved positions" if name == "reset" else f"Save {name.replace('_', ' ')}", key)
        for name, key in sleep_spa.SAVE.items()
    ]
    keys += [("Massage on", sleep_spa.MASSAGE_POWER[True]),
             ("Massage off", sleep_spa.MASSAGE_POWER[False])]
    ordinary = _table(
        ("Control", "StarCode", "Bitmap"),
        ((label, _hex(key.frame(True)), _hex(key.frame(False))) for label, key in keys),
    )
    callbacks = _table(
        ("Callback", "Frames in order"),
        (
            ("Wake", _hex(okin_5a_codec.WAKE)),
            ("F23-family color cycle", " → ".join(map(_hex, (sleep_spa.CYCLE.frame(True), okin_5a_codec.STOP)))),
            ("CB25Star and CB254202 color cycle", "Two cycle keys, followed by the active STOP"),
            ("Special CB25 RGB mode", f"35 copies of {_hex(sleep_spa.rgb_mode_frames('STAR252201000000', False, True)[0])} in bitmap mode"),
            ("Modern sonic page refresh", " → ".join(map(_hex, sleep_spa.SONIC_ENTRY))),
            ("Old sonic page refresh", " → ".join(map(_hex, sleep_spa.SONIC_STATUS))),
            ("Sonic mode or frequency follow-up", " → ".join(map(_hex, sleep_spa.SONIC_STATUS))),
            ("Play USB audio", " → ".join(map(_hex, sleep_spa.USB_SELECTION))),
            ("Advanced alarm query", _hex(okin_5a_codec.request(0xC0))),
            ("CB37 configuration, first page", _hex(okin_cb37.QUERY_CONFIG)),
            ("CB37 software version", _hex(okin_cb37.QUERY_SOFTWARE)),
            ("CB37 Flat", _hex(okin_cb37.FLAT)),
            ("CB37 STOP", _hex(okin_cb37.STOP)),
            ("CB37 light and massage queries", " / ".join(map(_hex, (okin_cb37.QUERY_LIGHT, okin_cb37.QUERY_MASSAGE)))),
            ("CB37 cycle light color", _hex(okin_cb37.LIGHT_CYCLE)),
        ),
    )
    return _block([*ordinary, "", *callbacks])


BLOCKS += [(GUIDE, "sleep-spa-commands", render_sleep_spa_commands)]
