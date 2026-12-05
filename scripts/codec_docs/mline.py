"""Generated M Line reference, from the production codec and app profile."""

from datetime import datetime

from custom_components.adjustable_bed.codec import mline as codec
from custom_components.adjustable_bed.codec import okin_nframe
from custom_components.adjustable_bed.codec import sinca_comfort as sinca_codec
from custom_components.adjustable_bed.profiles import meise_motion as meise
from custom_components.adjustable_bed.profiles import mline as app
from custom_components.adjustable_bed.profiles import sinca_comfort as sinca

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/mline.md"


def bed_types() -> dict[str, tuple[str, ...]]:
    return dict.fromkeys(app.PROFILES, ("mline",))


def profiles() -> str:
    return _block(
        _table(
            (
                "Protocol selector",
                "Bed type",
                "Refresh / release (ms)",
                "Status resend (ms)",
                "Startup",
            ),
            (
                (
                    p.key,
                    "mline",
                    f"{p.refresh_ms} / {p.release_ms}",
                    str(p.status_retry_ms) if p.status_retry_ms else "Skipped",
                    "Subscribe; read firmware/protocol; sync clock; check state",
                )
                for p in app.PROFILES.values()
            ),
        )
    )


def layouts() -> str:
    return _block(
        _table(
            ("Saved layout", "Controls"), ((key, label) for key, label in app.LAYOUT_LABELS.items())
        )
    )


def transports() -> str:
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            (
                ("Write without response", codec.NORDIC_SERVICE, codec.NORDIC_WRITE),
                ("Notify", codec.NORDIC_SERVICE, codec.NORDIC_NOTIFY),
                ("Write without response", codec.FFE_SERVICE, codec.FFE_WRITE),
                ("Notify", codec.FFE_NOTIFY_SERVICE, codec.FFE_NOTIFY),
                ("Firmware string", codec.INFO_SERVICE, codec.FIRMWARE),
                ("Protocol string", codec.INFO_SERVICE, codec.PROTOCOL_STRING),
            ),
        )
    )


def commands() -> str:
    return _block(
        _table(
            ("Action", "P1", "P2"),
            (
                (name, _hex(codec.control(name, "sleep")), _hex(codec.control(name, "okin")))
                for name in codec.WORDS
            ),
        )
    )


def auxiliary() -> str:
    return _block(
        _table(
            ("Auxiliary action", "Frame"),
            ((name, _hex(data)) for name, data in codec.AUXILIARY.items()),
        )
    )


def sinca_profiles() -> str:
    return _block(
        _table(
            ("Receiver", "Release (ms)", "Status resend (ms)", "Clock writes"),
            (
                (
                    sinca.PROTOCOL_LABELS[p.key],
                    str(p.release_ms),
                    str(p.status_repeat_ms),
                    str(p.clock_count),
                )
                for p in sinca.PROFILES.values()
            ),
        )
    )


def sinca_layouts() -> str:
    return _block(_table(("Saved layout", "Controls"), sinca.LAYOUT_LABELS.items()))


def sinca_commands() -> str:
    legacy, extended = sinca.PROFILES["sleep"], sinca.PROFILES["okin"]
    motors = {
        f"{axis} {direction}": word
        for axis, words in sinca.MOTORS.items()
        for direction, word in zip(("up", "down"), words, strict=True)
    }
    commands = {
        **motors,
        **sinca.PRESETS,
        **{f"massage {name}": word for name, word in sinca.MASSAGE.items()},
        "light toggle": sinca.LIGHT,
        "STOP": 0,
    }
    return _block(
        _table(
            ("Control", "Basic frame", "Extended frame"),
            (
                (key, _hex(legacy.control(word)), _hex(extended.control(word)))
                for key, word in commands.items()
            ),
        )
    )


def sinca_settings() -> str:
    legacy, extended = sinca.PROFILES["sleep"], sinca.PROFILES["okin"]
    when = datetime(2026, 11, 24, 13, 37, 42)
    settings = (
        ("Settings entry", codec.AUXILIARY["checkState"]),
        ("Basic status", legacy.status),
        ("Extended status", extended.status),
        ("Basic alarm query", legacy.alarm_frame()),
        ("Extended alarm query", extended.alarm_frame()),
        ("Basic alarm disable", legacy.alarm_frame(disable=True)),
        ("Extended alarm disable", extended.alarm_frame(disable=True)),
        *((f"{key} clock (example)", codec.clock(key, when)) for key in sinca.PROFILES),
        ("Turn privacy on", codec.AUXILIARY["openPrivacyMode"]),
        ("Turn privacy off", codec.AUXILIARY["closePrivacyMode"]),
        ("Read new history", codec.AUXILIARY["gainNewHistoricalData"]),
        ("Read all history", codec.AUXILIARY["gainAllHistoricalData"]),
        ("Acknowledge history", codec.AUXILIARY["confirmGainHistoryData"]),
        ("Disable automatic anti-snore", codec.anti_snore(False, 1, 1)),
        ("Enable automatic anti-snore (head, medium)", sinca_codec.anti_snore(1, 3)),
        ("Demonstrate anti-snore (elevation)", codec.anti_snore(True, 1, 2, demo=True)),
    )
    return _block(_table(("Setting", "Frame"), ((label, _hex(frame)) for label, frame in settings)))


def meise_layouts() -> str:
    return _block(_table(
        ("Layout", "Movement", "Memory recall", "Other controls"),
        (
            (key, layout.name, str(layout.memory_slots), (
                "TV, save M1, TV and Zero gravity" if layout.six else
                "TV, light toggle if fitted" if layout.tv else "Light toggle if fitted"
            ))
            for key, layout in meise.LAYOUTS.items()
        ),
    ))


def meise_controls() -> str:
    profiles = tuple(meise.Profile(meise.LAYOUTS["six"], key) for key in ("sleep", "smart", "okin"))
    rows = [
        (f"{axis} {direction}", *(_hex(profile.motor(axis, up)) for profile in profiles))
        for axis in profiles[0].layout.axes
        for direction, up in (("up", True), ("down", False))
    ]
    common = (
        ("Ambient light", "light"),
        ("Start massage", "massageAll"),
        ("Stop massage", "massageStopAll"),
        *((label, action) for _, label, action in meise.MASSAGE),
        ("Release", "stopCommand"),
    )
    rows.extend(
        (label, *(_hex(codec.control(action, profile.protocol)) for profile in profiles))
        for label, action in common
    )
    return _block(_table(("Control", "Sleep", "Smart", "OKIN"), rows))


def meise_settings() -> str:
    layouts = meise.LAYOUTS["six"]
    sleep, okin = meise.Profile(layouts, "sleep"), meise.Profile(layouts, "okin")
    when = datetime(2026, 12, 6, 19, 42, 35)
    frames = (
        ("Interrupt an active recall before saving", okin_nframe.frame40(meise.SAVE_INTERRUPT)),
        *((f"Save {key}", sleep.save(key)) for key in meise.SAVE_WORDS),
        ("TV recall", sleep.preset("tv")),
        *((f"{key} clock (example)", codec.clock(key, when)) for key in codec.PROTOCOLS if key != "unknown"),
        ("Raw alarm query", sleep.alarm_query),
        ("OKIN alarm query", okin.alarm_query),
        ("Raw alarm clear", sleep.alarm_clear),
        ("OKIN alarm clear", okin.alarm_clear),
        ("Raw alarm set (M1, Monday and Tuesday at 07:42)", sleep.alarm(0x86, "memory_1", 7, 42)),
        ("OKIN alarm set (M1, Monday and Tuesday at 07:42)", okin.alarm(0x86, "memory_1", 7, 42)),
        ("Enable automatic anti-snore (head, medium)", sinca_codec.anti_snore(1, 3)),
        ("Disable automatic anti-snore", codec.anti_snore(False, 0, 0)),
        *(
            (f"Test anti-snore {name}", codec.anti_snore(True, 1, position, demo=True))
            for name, position in meise.POSITIONS.items()
        ),
        ("Settings query", codec.AUXILIARY["checkState"]),
        ("Turn privacy on", codec.AUXILIARY["openPrivacyMode"]),
        ("Turn privacy off", codec.AUXILIARY["closePrivacyMode"]),
        ("Read new history", codec.AUXILIARY["gainNewHistoricalData"]),
        ("Read all history", codec.AUXILIARY["gainAllHistoricalData"]),
        ("Acknowledge history", codec.AUXILIARY["confirmGainHistoryData"]),
    )
    return _block(_table(("Setting", "Frame"), ((label, _hex(frame)) for label, frame in frames)))


BLOCKS: list[Block] = [
    (GUIDE, "mline-profiles", profiles),
    (GUIDE, "mline-layouts", layouts),
    (GUIDE, "mline-transports", transports),
    (GUIDE, "mline-commands", commands),
    (GUIDE, "mline-auxiliary", auxiliary),
    (GUIDE, "sinca-profiles", sinca_profiles),
    (GUIDE, "sinca-layouts", sinca_layouts),
    (GUIDE, "sinca-commands", sinca_commands),
    (GUIDE, "sinca-settings", sinca_settings),
    (GUIDE, "meise-layouts", meise_layouts),
    (GUIDE, "meise-controls", meise_controls),
    (GUIDE, "meise-settings", meise_settings),
]
