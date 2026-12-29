"""Bedgear tables over the shared HHC codec, from its own app profile."""

from custom_components.adjustable_bed.codec import motomotion as codec
from custom_components.adjustable_bed.profiles.bedgear import BedgearProfile
from custom_components.adjustable_bed.profiles.motosleep import (
    HEADBOARD_FAN_VALUES,
    HHC_MASSAGE_MODE,
    MOTO_AMP_CLEAR,
    MOTO_AMP_STEPS,
    MOTO_PAGES,
    MOTOSLEEP_EQ,
    WR219_MASSAGE_MINUTES,
    WR219_MASSAGE_TIMER,
    WRS_MASSAGE_BANKS,
    WRS_SOUND_BANK,
)
from scripts.codec_docs._cheers_z_series import BLOCKS as CHEERS_Z_SERIES_BLOCKS
from scripts.codec_docs._common import _block, _hex, _table
from scripts.codec_docs._hhc_music import sound_rows
from scripts.codec_docs._hollywood_dreams import BLOCKS as HOLLYWOOD_DREAMS_BLOCKS
from scripts.codec_docs._ss_sleep import BLOCKS as SS_SLEEP_BLOCKS
from scripts.codec_docs._vivasleep import BLOCKS as VIVASLEEP_BLOCKS

GUIDE = "docs/beds/motomotion.md"
PAIRS = ("15", "35", "E1", "81", "51", "44", "91", "13", "71", "61", "D1", "34", "23", "01", "97")


def profiles() -> str:
    rows = []
    for pair in PAIRS:
        p = BedgearProfile("HHC00000" + pair + "D00X")
        rows.append(
            (
                pair,
                p.panel,
                ", ".join(axis for axis, _, _ in p.axes),
                str(p.memory_slots),
                ", ".join(key for key, _ in p.presets),
            )
        )
    return _block(
        _table(
            (
                "Panel selector example (name[8:10])",
                "Layout",
                "Motor zones",
                "Memory slots",
                "Presets",
            ),
            rows,
        )
    )


def commands() -> str:
    controls = {}
    for pair in PAIRS:
        p = BedgearProfile("HHC00000" + pair + "D00X")
        for c in p.controls:
            controls[c.key, c.letter, c.release, c.held] = None
    return _block(
        _table(
            ("Control", "Plain bytes", "M-name bytes", "Press", "Release"),
            (
                (
                    key.replace("_", " "),
                    _hex(codec.letter_command(letter)),
                    _hex(codec.letter_command(letter, wrapped=True)),
                    "100 ms refresh" if held else "once",
                    release,
                )
                for key, letter, release, held in controls
            ),
        )
    )


def timing() -> str:
    p = BedgearProfile("HHC0000001D00X")
    return _block(
        _table(
            ("Behavior", "Value"),
            (
                ("First held tick and interval", f"{p.refresh_ms} ms, no immediate write"),
                ("Motor STOP", f"{p.stop_count} writes, {p.stop_interval_ms} ms apart"),
                (
                    "Short up, fewer than five ticks and no custom up",
                    f"{p.fallback_count} extra writes, {p.refresh_ms} ms apart",
                ),
            ),
        )
    )


def sound() -> str:
    p = BedgearProfile("HHC0000015DM0X")
    return _block(
        _table(
            ("Setting", "Frame"),
            sound_rows(
                lambda text: codec.short_transport(text, wrapped=p.wrapped), p.music_start_volume
            ),
        )
    )


def motosleep_pages() -> str:
    def axes(page: str) -> str:
        profile = MOTO_PAGES[page]
        return ", ".join(
            f"{key.replace('_', ' ')} `{up:#06x}`/`{down:#06x}`"
            for key, (up, down) in profile.motors.items()
        ) or "—"

    def special(page: str) -> str:
        if page in HEADBOARD_FAN_VALUES:
            return f"Fan cycle {HEADBOARD_FAN_VALUES[page]}"
        profile = MOTO_PAGES[page]
        controls = [f"Swing `{profile.swing:#06x}`"] if profile.swing is not None else []
        if page == "9":
            durations = ", ".join(map(str, WR219_MASSAGE_MINUTES))
            controls.append(f"Head and foot massage, {durations} min timer")
        return ", ".join(controls) or "—"

    return _block(_table(
        ("Page character", "Motors (up/down)", "Memory slots", "Special controls", "Preset saves"),
        (
            (
                f"`{page}`", axes(page), str(len(profile.memory_recall)), special(page),
                ", ".join(f"{key.replace('_', ' ')} `{word:#06x}`"
                          for key, word in profile.preset_saves.items()) or "—",
            )
            for page, profile in MOTO_PAGES.items()
        ),
    ))


def motosleep_sound() -> str:
    return _block(
        _table(("HHC sound mode", "Treble", "Bass", "Sound vibration"), (
            (mode.capitalize(), *map(str, values)) for mode, values in MOTOSLEEP_EQ.items()
        )),
        _table(("MOTO speaker key", "Frame after buffer clear"), (
            (label, _hex(codec.binary_command(opcode))) for label, opcode in MOTO_AMP_STEPS.values()
        )),
        f"Speaker controls start with {_hex(codec.binary_command(MOTO_AMP_CLEAR))}.",
        _table(("WRS vibration control", "First command in level bank"), (
            ("Head (DC motor)", f"`{WRS_MASSAGE_BANKS[0][0]:#06x}`"),
            ("Foot (DC motor)", f"`{WRS_MASSAGE_BANKS[0][1]:#06x}`"),
            ("Head (vibrator)", f"`{WRS_MASSAGE_BANKS[1][0]:#06x}`"),
            ("Foot (vibrator)", f"`{WRS_MASSAGE_BANKS[1][1]:#06x}`"),
            ("Sound vibration", f"`{WRS_SOUND_BANK:#06x}`"),
        )),
        _table(("Massage control", "Frame"), (
            ("HHC F/G/H mode", f"{_hex(codec.binary_command(HHC_MASSAGE_MODE))} then "
             f"{_hex(codec.binary_command(MOTO_AMP_CLEAR))}"),
            *((f"WR219 timer, {minutes} min", _hex(codec.binary_command(WR219_MASSAGE_TIMER, minutes * 60)))
              for minutes in WR219_MASSAGE_MINUTES),
        )),
    )


BLOCKS = [
    (GUIDE, "bedgear-layouts", profiles),
    (GUIDE, "bedgear-controls", commands),
    (GUIDE, "bedgear-sound", sound),
    (GUIDE, "bedgear-timing", timing),
    (GUIDE, "motosleep-pages", motosleep_pages),
    (GUIDE, "motosleep-sound", motosleep_sound),
    *VIVASLEEP_BLOCKS,
    *HOLLYWOOD_DREAMS_BLOCKS,
]


def l2motion_layouts() -> str:
    from custom_components.adjustable_bed.profiles.l2motion import LAYOUT_EXAMPLES, L2MotionProfile

    return _block(
        _table(
            ("Name selector example", "Layout", "Motor zones", "Memory slots", "Presets"),
            (
                (
                    pair,
                    p.panel,
                    ", ".join(axis for axis, _, _ in p.axes),
                    str(p.memory_slots),
                    ", ".join(key for key, _ in p.presets),
                )
                for pair in LAYOUT_EXAMPLES
                for p in (L2MotionProfile("HHC00000" + pair + "D00X"),)
            ),
        )
    )


def l2motion_controls() -> str:
    from custom_components.adjustable_bed.profiles.l2motion import LAYOUT_EXAMPLES, L2MotionProfile

    controls = dict.fromkeys(
        c for pair in LAYOUT_EXAMPLES for c in L2MotionProfile("HHC00000" + pair + "D00X").controls
    )
    return _block(
        _table(
            ("Control", "Plain bytes", "M-name bytes", "Press", "Release"),
            (
                (
                    c.key.replace("_", " "),
                    _hex(codec.letter_command(c.letter)),
                    _hex(codec.letter_command(c.letter, wrapped=True)),
                    "Periodic"
                    if c.held
                    else "Completed tap"
                    if c.key == "light_toggle"
                    else "Once on press",
                    c.release,
                )
                for c in controls
            ),
        )
    )


def l2motion_auxiliary() -> str:
    from custom_components.adjustable_bed.beds.bedgear.music import MODES, Music
    from custom_components.adjustable_bed.profiles.l2motion import L2MotionProfile

    def sound(mode: str) -> str:
        frame = codec.short_transport(Music().aggregate(mode).decode("ascii"), wrapped=True)
        assert frame is not None
        return _hex(frame)

    p = L2MotionProfile("HHC0000015DE0X")
    return _block(
        _table(
            ("Setting", "Value or frame"),
            (
                ("First periodic tick and interval", f"{p.refresh_ms} ms"),
                ("Motor release", f"{p.stop_count} writes, {p.stop_interval_ms} ms apart"),
                ("Short normal-UP filler", f"{p.fallback_count} writes, {p.refresh_ms} ms apart"),
                (
                    "Red / green / blue at full scale",
                    "; ".join(_hex(codec.ascii_command(c, 120)) for c in (315, 316, 317)),
                ),
                ("Light timer, 10 minutes", _hex(codec.ascii_command(319, 10))),
                (
                    "Synchronization on / off",
                    "; ".join(_hex(codec.ascii_command(c)) for c in (12, 15)),
                ),
                (
                    "Wireless / wired synchronization",
                    "; ".join(_hex(codec.ascii_command(33049, v)) for v in (0, 1)),
                ),
                (
                    "Alarm 06:30, strengths off / 1 / 2",
                    "; ".join(
                        _hex(codec.decimal_fields("063000", v)) for v in ("0017", "0118", "0219")
                    ),
                ),
                *((f"Initial {mode} sound, volume 11", sound(mode)) for mode in MODES),
            ),
        )
    )


BLOCKS.extend(
    [
        (GUIDE, "l2motion-layouts", l2motion_layouts),
        (GUIDE, "l2motion-controls", l2motion_controls),
        (GUIDE, "l2motion-auxiliary", l2motion_auxiliary),
    ]
)


def moodbase_layouts() -> str:
    from custom_components.adjustable_bed.profiles.moodbase import LAYOUT_EXAMPLES, MoodBaseProfile

    return _block(_table(
        ("Name selector", "Layout", "Axes and letter pairs", "Memory slots", "Presets"),
        (
            (
                pair + (" / H" if marker == "H" else ""),
                p.panel,
                ", ".join(f"{axis} ({up}/{down})" for axis, up, down in p.axes),
                str(p.memory_slots),
                ", ".join(key.replace("_", " ") for key, _ in p.presets),
            )
            for pair in LAYOUT_EXAMPLES
            for marker in (("X", "H") if pair in ("15", "35", "45", "85", "C1") else ("X",))
            for p in (MoodBaseProfile(f"HHC00000{pair}D00{marker}"),)
        ),
    ))


def moodbase_controls() -> str:
    from custom_components.adjustable_bed.profiles.moodbase import (
        LAYOUT_EXAMPLES,
        SAVE_SNORE,
        MoodBaseProfile,
    )

    controls: dict[tuple[str, str, bool, str], None] = dict.fromkeys(
        (c.key, c.letter, c.held, c.release)
        for pair in LAYOUT_EXAMPLES
        for flag in ("X", "H")
        for c in MoodBaseProfile(f"HHC00000{pair}D00{flag}").controls
    )
    controls.update(dict.fromkeys((
        ("save memory 1", "Z", False, "none"),
        ("save memory 2", "a", False, "none"),
        ("save anti-snore position", SAVE_SNORE, False, "none"),
        ("motion stop", "b", False, "five writes"),
        ("status query", "z", False, "never sent on M"),
    )))
    return _block(_table(
        ("Control", "Plain bytes", "M-name bytes", "Gesture", "Release"),
        (
            (
                key.replace("_", " "),
                _hex(codec.letter_command(letter)),
                _hex(wrapped) if (wrapped := codec.short_transport(f"${letter}", wrapped=True)) else "suppressed",
                "Periodic" if held else "Completed tap" if key == "light_toggle" else "Direct",
                release,
            )
            for key, letter, held, release in controls
        ),
    ))


def moodbase_auxiliary() -> str:
    from custom_components.adjustable_bed.profiles.moodbase import (
        CARRIER_SERVICE_UUID,
        CHARACTERISTIC_UUID,
        COLOR_COMMANDS,
        COLOR_INTERVAL_MS,
        SETTINGS_DELAY_MS,
        SYNC_DISABLE,
        SYNC_ENABLE,
        SYNC_MODE_COMMAND,
        TIMER_COMMAND,
        TIMER_DEFAULT_MINUTES,
        TIMER_MAX_MINUTES,
        VIBRATION_MAX,
        MoodBaseProfile,
    )

    p = MoodBaseProfile("HHC0000001DM0X")
    rows = [
        ("Service and write/notify channel", f"`{CARRIER_SERVICE_UUID}` / `{CHARACTERISTIC_UUID}`", "Case-insensitive identifier substrings; write without response"),
        ("Held controls", f"First tick at {p.refresh_ms} ms; repeat every {p.refresh_ms} ms", f"STOP, where used, sends {p.stop_count} writes {p.stop_interval_ms} ms apart"),
        ("Short release fallback", f"{p.fallback_count} extra frames {p.refresh_ms} ms apart", "Only after a completed release with fewer than five ticks and no release callback"),
    ]
    for index, (channel, command) in enumerate(zip(("Red", "Green", "Blue"), COLOR_COMMANDS, strict=True)):
        rows.append((channel, _hex(codec.ascii_command(command, 120)), f"Maximum channel value at +{index * COLOR_INTERVAL_MS} ms nominally"))
    rows.extend((
        ("Light timer on", _hex(codec.ascii_command(TIMER_COMMAND, TIMER_DEFAULT_MINUTES)), f"Set {TIMER_DEFAULT_MINUTES} minutes, after {SETTINGS_DELAY_MS} ms"),
        ("Light timer off", _hex(codec.ascii_command(TIMER_COMMAND, 0)), f"Set zero, after {SETTINGS_DELAY_MS} ms"),
        ("Light timer maximum", _hex(codec.ascii_command(TIMER_COMMAND, TIMER_MAX_MINUTES)), f"Minutes from 0 to {TIMER_MAX_MINUTES}"),
        ("Alarm off", _hex(codec.decimal_fields("073000", "0017")), f"07:30 example, {SETTINGS_DELAY_MS} ms after query"),
        ("Alarm strength 1", _hex(codec.decimal_fields("073000", "0118")), f"07:30 example, {SETTINGS_DELAY_MS} ms after query"),
        ("Alarm strength 2", _hex(codec.decimal_fields("064500", "0219")), f"06:45 example, {SETTINGS_DELAY_MS} ms after query"),
        ("Synchronize bases", _hex(codec.ascii_command(SYNC_ENABLE)), "Available when the bed reports bound and unsynchronized"),
        ("Stop synchronization", _hex(codec.ascii_command(SYNC_DISABLE)), "Available when the bed reports bound and synchronized"),
        ("Wireless mode", _hex(codec.ascii_command(SYNC_MODE_COMMAND, 0)), "Sync settings when unbound"),
        ("Wired mode", _hex(codec.ascii_command(SYNC_MODE_COMMAND, 1)), "Sync settings when unbound"),
        ("Vibration", _hex(codec.music_command("V", VIBRATION_MAX)), f"Level 0–{VIBRATION_MAX}; M names add the shared envelope"),
    ))
    music = MoodBaseProfile("HHC0000015DM0X")
    rows.extend(
        (setting, frame, "Music page, M names")
        for setting, frame in sound_rows(
            lambda text: codec.short_transport(text, wrapped=music.wrapped), music.music_start_volume
        )
    )
    return _block(_table(("Behavior", "Value or example bytes", "Notes"), rows))


BLOCKS.extend([
    (GUIDE, "moodbase-layouts", moodbase_layouts),
    (GUIDE, "moodbase-controls", moodbase_controls),
    (GUIDE, "moodbase-auxiliary", moodbase_auxiliary),
])


def _hhc_profiles(adjustable_lift_bed: bool):
    from custom_components.adjustable_bed.profiles.adjustable_lift_bed import (
        AdjustableLiftBedProfile,
    )
    from custom_components.adjustable_bed.profiles.ergobed import LAYOUT_EXAMPLES, ErgoBedProfile

    profile_type = AdjustableLiftBedProfile if adjustable_lift_bed else ErgoBedProfile
    return [(selector, profile_type(f"HHC00000{selector}DE00")) for selector in LAYOUT_EXAMPLES]


def ergobed_layouts(*, adjustable_lift_bed: bool = False) -> str:
    layouts = {}
    for selector, profile in _hhc_profiles(adjustable_lift_bed):
        layout = (
            getattr(profile, "panel_label", profile.panel),
            ", ".join(f"{axis} ({up}/{down})" for axis, up, down in profile.axes),
            ", ".join(key.replace("_", " ") for key, _ in profile.presets),
            str(profile.memory_slots),
        )
        layouts.setdefault(layout, []).append(selector)
    return _block(
        _table(
            ("Selector examples", "Panel", "Motor controls", "Presets", "Memory slots"),
            ((", ".join(selectors), *layout) for layout, selectors in layouts.items()),
        )
    )


def ergobed_controls(*, adjustable_lift_bed: bool = False) -> str:
    from custom_components.adjustable_bed.profiles.ergobed import ErgoBedProfile

    controls = dict.fromkeys(
        control
        for _, profile in _hhc_profiles(adjustable_lift_bed)
        for control in profile.controls
    )
    rows = [
        (
            control.key.replace("_", " "),
            _hex(codec.letter_command(control.letter)),
            f"First tick, then every {ErgoBedProfile.refresh_ms} ms" if control.held else "Once",
        )
        for control in controls
    ]
    rows.extend(
        (f"Save memory {slot}", _hex(codec.letter_command(letter)), "Once")
        for slot, letter in enumerate("Za", 1)
    )
    return _block(_table(("Control", "Bytes", "Writes"), rows))


def ergobed_settings(*, adjustable_lift_bed: bool = False) -> str:
    from datetime import datetime

    from custom_components.adjustable_bed.profiles.adjustable_lift_bed import (
        CHARACTERISTIC,
        SERVICE,
    )
    from custom_components.adjustable_bed.profiles.ergobed import (
        CHARACTERISTIC_MARKER,
        COLOR_COMMANDS,
        SERVICE_MARKER,
        SETTINGS_INTERVAL_MS,
        STARTUP_DELAY_MS,
        TIMER_MAX_SECONDS,
        alarm_frame,
        clock_frame,
        color_frame,
        timer_frame,
    )

    transport = (
        (f"`{SERVICE}` / `{CHARACTERISTIC}`", "One exact service / shared write and notify characteristic")
        if adjustable_lift_bed else
        (f"`{SERVICE_MARKER.upper()}` / `{CHARACTERISTIC_MARKER.upper()}`", "Service / shared write and notify characteristic, matched by UUID substring")
    )
    clock_layouts = "layouts without alarm" if adjustable_lift_bed else "alarm layouts"
    rows = [
        ("Transport", *transport),
        ("Status query", _hex(codec.TIMER_PREFIX), f"Before each settings write and at {STARTUP_DELAY_MS} ms after discovery on {clock_layouts}"),
        ("Local clock", _hex(clock_frame(datetime(2026, 1, 1, 9, 7, 5))), "09:07:05 example, immediately after the startup query"),
    ]
    rows.extend(
        (channel, _hex(color_frame(command, value)), f"{value}/255, at +{(index * 2 + 1) * SETTINGS_INTERVAL_MS} ms")
        for index, (channel, command, value) in enumerate(
            zip(("Red", "Green", "Blue"), COLOR_COMMANDS, (255, 128, 0), strict=True)
        )
    )
    rows.append(("Light timer", _hex(timer_frame(120)), f"120 s example. Range 0–{TIMER_MAX_SECONDS} s, {SETTINGS_INTERVAL_MS} ms after query"))
    rows.extend(
        (label, _hex(alarm_frame(hour, minute, strength)), f"{hour:02d}:{minute:02d} example, {SETTINGS_INTERVAL_MS} ms after query")
        for strength, (label, hour, minute) in enumerate(
            (("Alarm off", 7, 30), ("Alarm strength 1", 12, 34), ("Alarm strength 2", 23, 45))
        )
    )
    return _block(_table(("Setting", "Value or example bytes", "Schedule"), rows))


BLOCKS.extend([
    (GUIDE, "ergobed-layouts", ergobed_layouts),
    (GUIDE, "ergobed-controls", ergobed_controls),
    (GUIDE, "ergobed-settings", ergobed_settings),
    (GUIDE, "adjustable-lift-bed-layouts", lambda: ergobed_layouts(adjustable_lift_bed=True)),
    (GUIDE, "adjustable-lift-bed-controls", lambda: ergobed_controls(adjustable_lift_bed=True)),
    (GUIDE, "adjustable-lift-bed-settings", lambda: ergobed_settings(adjustable_lift_bed=True)),
    *CHEERS_Z_SERIES_BLOCKS,
    *SS_SLEEP_BLOCKS,
])
