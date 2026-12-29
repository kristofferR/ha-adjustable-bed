"""Generated blocks of the Okin N-frame codec guide."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from custom_components.adjustable_bed.beds.adjustable_lumbar import (
    REFRESH_MS,
    SAVE_HOLD_MS,
    check_massage_frame,
    control_frame,
)
from custom_components.adjustable_bed.beds.okin_uuid.controller import (
    OKIN_UUID_REMOTES,
    OkinUuidComplexCommand,
)
from custom_components.adjustable_bed.codec import keeson as keeson_codec
from custom_components.adjustable_bed.codec import okin_nframe as okin_codec
from custom_components.adjustable_bed.const import (
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
    OKIMAT_VARIANTS,
)
from custom_components.adjustable_bed.profiles import (
    adjustable_lumbar,
    calma,
    customatic_demo,
    dewert_smart_remote,
    easy_rest,
    flex_remote,
    harlequin,
    leva,
    mattresspoint,
    minamoto,
    morpheus,
    okin_gateway_apps,
    okin_remote_bts,
    ormatek_smartbed,
    rize_home,
    shuda,
    simmons_blue,
    sleeptime,
    sleeptone,
    ultramatic,
    vispring,
)
from custom_components.adjustable_bed.profiles import n32_motion_bed as n32
from custom_components.adjustable_bed.profiles import okin_nframe as okin_profiles
from custom_components.adjustable_bed.profiles.adjustable_bed import (
    PROFILES as ADJUSTABLE_BED_PROFILES,
)
from custom_components.adjustable_bed.profiles.comfort_enhancement3 import PROFILES as APEX_PROFILES
from custom_components.adjustable_bed.profiles.n32_motion_bed import N32
from scripts.codec_docs._common import Block, _block, _hex, _table
from scripts.codec_docs._mattresspoint import render as render_mattresspoint
from scripts.codec_docs._roewa import render as render_roewa
from scripts.codec_docs._sleeptime import render as render_sleeptime
from scripts.codec_docs._sleeptone import render as render_sleeptone
from scripts.codec_docs._ultramatic import render as render_ultramatic

GUIDE = "docs/beds/okin-nframe.md"

_OKIN_KEY_LABELS = {
    "head_up": "Head up",
    "head_down": "Head down",
    "back_up": "Back up",
    "back_down": "Back down",
    "feet_up": "Feet up",
    "feet_down": "Feet down",
    "legs_up": "Legs up",
    "legs_down": "Legs down",
    "pillow_up": "Pillow up",
    "pillow_down": "Pillow down",
    "lumbar_up": "Lumbar up",
    "lumbar_down": "Lumbar down",
    "stair_out": "Stair out (open)",
    "stair_in": "Stair in (close)",
    "flat": "Flat",
    "restored_flat": "Restored Flat",
    "zero_g": "Zero-G",
    "tv": "TV",
    "anti_snore": "Anti-snore / Snore",
    "memory_1": "Memory 1",
    "memory_2": "Memory 2",
    "memory_3": "Memory 3",
    "memory_4": "Memory 4",
    "memory_store": "Memory store (arm)",
    "memory_flat": "Memory page: Flat",
    "memory_zg": "Memory page: ZG",
    "memory_anti": "Memory page: ANTI",
    "memory_program": "Memory page: Program",
    "memory_incline": "Memory page: Incline",
    "massage_wave": "Wave massage",
    "massage_head": "Head massage",
    "massage_foot": "Foot massage",
    "massage_off": "Massage off",
    "massage_head_up": "Head massage up",
    "massage_head_down": "Head massage down",
    "massage_foot_up": "Foot massage up",
    "massage_foot_down": "Foot massage down",
    "massage_step": "Massage on/off",
    "massage_stop": "Stop massage",
    "massage_head_toggle": "Head massage on/off",
    "massage_foot_toggle": "Foot massage on/off",
    "massage_wave_step": "Massage wave mode step",
    "light": "Under-bed light toggle",
    "control_mode_press_and_hold": "Control mode: press-and-hold",
    "control_mode_press_and_release": "Control mode: press-and-release",
    "sleep_cancel": "Sleep timer cancel",
    "alarm_cancel": "Alarm cancel / stop",
    "cu170_stop": "CU170 stop (DUMMY)",
    "foot_up": "Foot up",
    "foot_down": "Foot down",
    "neck_tilt_up": "Neck tilt up",
    "neck_tilt_down": "Neck tilt down",
    "motor_stop": "STOP / release",
    "preset_flat": "Flat",
    "preset_tv": "TV",
    "preset_zero_gravity": "Zero-G",
    "preset_anti_snore": "Anti-snore",
    "preset_lounge": "Lounge",
    "preset_memory_1": "Memory 1",
    "preset_memory_2": "Memory 2",
    "stop": "STOP / release",
    "memory": "Custom Mode (memory)",
    "store_memory_1": "Store memory 1",
    "store_memory_2": "Store memory 2",
    "massage_toggle": "Massage toggle",
    "massage_exit": "Massage exit",
    "massage_intensity_up": "Massage intensity up",
    "massage_intensity_down": "Massage intensity down",
    "massage_wave1": "Massage wave 1",
    "massage_wave2": "Massage wave 2",
    "massage_wave3": "Massage wave 3",
    "light_toggle": "Under-bed light toggle",
    "inclined_left": "Inclined Left",
    "inclined_middle": "Inclined Middle",
    "inclined_right": "Inclined Right",
    "lounge": "Lounge / Reading",
    "incline": "Incline",
    "light_on": "Light on",
    "light_off": "Light off",
    "wave_1": "Massage wave 1",
    "wave_2": "Massage wave 2",
    "wave_3": "Massage wave 3",
    "massage_timer_step": "Massage timer step",
    "save_memory_1": "Save memory 1",
    "save_memory_2": "Save memory 2",
    "save_memory_3": "Save memory 3",
    "save_memory_4": "Save memory 4",
    "reading": "Reading",
    "massage_head_strength": "Head massage strength step",
    "massage_foot_strength": "Foot massage strength step",
    "massage_timer": "Massage timer step",
    "flat_zero_g": "Flat + Zero-G chord",
}
_OKIN_GROUPS = {
    "Comfort Enhancement 3": tuple(APEX_PROFILES.values()),
    "OrmatekSmartBed": tuple(ormatek_smartbed.PROFILES.values()),
    "Okimat": (okin_profiles.OKIMAT,),
    "DewertOkin": (okin_profiles.DEWERTOKIN,),
    "RF ECO BT": (okin_profiles.RF_ECO_BT,),
    "Customatic": tuple(okin_profiles.CUSTOMATIC_PROFILES.values()),
    "Leggett Okin": tuple(okin_profiles.LEGGETT_PROFILES.values()),
    "SIMMONS": tuple(okin_profiles.SIMMONS_PROFILES.values()),
    "SleepEase": (okin_profiles.DOUBLESLEEP,),
    "Sleepy's legacy CB25": (okin_profiles.SLEEPYS_BOX25_LEGACY,),
    "AdjustableM5X4": tuple(
        {id(p): p for p in okin_profiles.STARCODE_ABM5_4_PROFILES.values()}.values()
    ),
    "eShine": tuple(okin_profiles.ESHINE_PROFILES.values()),
    "Okin CST": tuple(okin_profiles.CST_PROFILES.values()),
    "Independence": (customatic_demo.PROFILE,),
    "JobsAI": tuple(okin_profiles.JOBS_PROFILES.values()),
    "OKIN Bedding apps": tuple(okin_profiles.BEDDING_PROFILES.values()),
    "OKIN Motion Bed": (okin_profiles.OKIN_MOTIONBED,),
    "N32 Motion Bed": (N32,),
    "Shuda": (shuda.SHUDA,),
    "Resident Adjustable Base": (okin_profiles.RESIDENT,),
    "Ultramatic Smart Bed": (ultramatic.PROFILE,),
    "MattressPoint": tuple(mattresspoint.PROFILES.values()),
    "Sleeptime": (sleeptime.PROFILE,),
    "Sleeptone": tuple(sleeptone.PROFILES.values()),
    "Okin 64-Bit": tuple(okin_profiles.OKIN_64BIT_PROFILES.values()),
    "Adjustable bed (Lumbar)": tuple(okin_profiles.ADJUSTABLE_LUMBAR_PROFILES.values()),
}


def _okin_profiles() -> list[okin_profiles.OkinNFrameProfile]:
    return [profile for group in _OKIN_GROUPS.values() for profile in group]


def _okin_tap(tap: okin_profiles.Tap | None) -> str:
    if tap is None:
        return "n/a"
    if tap.repeats > 1:
        sends = f"{tap.repeats} × {tap.repeat_ms} ms"
    elif tap.releases and tap.repeat_ms:
        sends = f"once, then {tap.repeat_ms} ms"
    else:
        sends = "once"
    return f"{sends}, {tap.releases} STOP" if tap.releases else f"{sends}, no STOP"


def _okin_hold(profile: okin_profiles.OkinNFrameProfile) -> tuple[str, str, str]:
    hold = profile.hold
    refresh = f"{hold.repeat_ms} ms" if hold.repeat_ms else "entry pulse delay"
    repeats = str(hold.repeats) if hold.repeats else "entry pulse count"
    if profile.execution.hold == "stream":
        repeats += "; until release with a renewable hold"
    if not hold.releases:
        release = "none (refresh ends)"
    elif profile in ormatek_smartbed.PROFILES.values():
        release = (
            f"{hold.releases} STOP {hold.release_ms} ms apart, "
            f"first {hold.release_after_ms} ms after the hold ends"
        )
    else:
        release = f"{hold.releases} STOP"
        if hold.releases > 1:
            release += f" at {hold.release_ms} ms"
        if hold.release_after_ms:
            anchor = "the last write"
            if profile is sleeptime.PROFILE or profile in (*mattresspoint.PROFILES.values(), *sleeptone.PROFILES.values()):
                anchor = "release or cancellation"
            elif profile is customatic_demo.PROFILE:
                anchor = "release"
            release += f", {hold.release_after_ms} ms after {anchor}"
    return refresh, repeats, release


_ENVELOPES = {
    "plain": "plain frame",
    "gateway": "fixed E5 gateway envelope",
    "gateway_detected": "plain; RF-Gateway envelope when detected",
    "revision_selector": "plain (R1) or envelope (R0), by selector characteristic",
    "keeson_e6": "Keeson E6 frame; inclined keys plain",
}
_WRITES = {
    "response": "with response",
    "no_response": "without response",
    "characteristic": "from the characteristic's properties",
}


# AdjustableM5X4 selectors whose movement is a Keeson E6 or A5 5A frame.
_OKIN_OWN_MOTION = frozenset({"starcode_abm5_4_box15", "starcode_abm5_4_box1220"})
# The OKIN Bedding apps stream every action at 100 ms until its own deadline.
_DEADLINE = "held to its deadline, 2 STOP"


def _eshine_one_shot(profile: okin_profiles.OkinNFrameProfile) -> tuple[str, ...]:
    controls = []
    if "light" in profile.keys:
        controls.append("Night Light held, STOP, then state query")
    if "massage_on" in profile.keys:
        controls.append("massage once, then state query")
    return (
        profile.name,
        "held preset, then STOP",
        f"held up to {okin_profiles.ESHINE_MEMORY_RECALL_MAX_MS} ms, then STOP"
        if profile.memory_slots else "n/a",
        f"confirmed {okin_profiles.ESHINE_MEMORY_SAVE_MS} ms hold, then STOP"
        if profile.memory_slots else "n/a",
        "n/a",
        " / ".join(controls) or "n/a",
        "n/a",
    )


def _ormatek_one_shot(profile: okin_profiles.OkinNFrameProfile) -> tuple[str, ...]:
    press = _okin_tap(profile.recall)
    controls = []
    if "light" in profile.keys:
        controls.append(f"Light {press}")
    if "massage_stop" in profile.keys:
        controls.append("[massage sequence](#ormatek-smartbed-timing)")
    return (
        profile.name,
        press,
        press if profile.memory_slots else "n/a",
        "40 arm, 3 slot writes" if profile.memory_slots else "n/a",
        "n/a",
        " / ".join(controls) or "n/a",
        "n/a",
    )


def render_okin_nframe_profiles() -> str:
    profiles = _okin_profiles()
    lp_store = (
        f"{okin_profiles.LP_CONTROL_STORE_REPEATS} store writes at "
        f"{okin_profiles.LP_CONTROL_STORE_INTERVAL_MS} ms intervals, "
        f"{okin_profiles.LP_CONTROL_STORE_SETTLE_S:g} s after the final interval, then one slot write"
    )
    summary = _table(
        ("Profile", "Key", "Bed types", "Word", "Frame", "Write", "Axes", "Memory"),
        (
            (
                profile.name,
                f"`{profile.key}`",
                ", ".join(f"`{bed_type}`" for bed_type in profile.bed_types),
                f"{profile.width * 8}-bit",
                "Keeson E6 frame" if profile is sleeptone.PROFILES["box15"] else _ENVELOPES[profile.envelope],
                _WRITES[profile.write],
                "per selector" if profile is sleeptime.PROFILE else ", ".join(profile.axes) or "handset table",
                str(profile.memory_slots) if profile.keys else "handset table",
            )
            for profile in profiles
        ),
    )
    hold = _table(
        ("Profile", "Hold refresh", "Repeats", "Release"),
        (
            (profile.name, *_okin_hold(profile))
            if profile.key not in _OKIN_OWN_MOTION
            else (profile.name, "n/a", "n/a", "moves with its own frames")
            for profile in profiles
        ),
    )
    one_shot = _table(
        (
            "Profile",
            "Presets and recall",
            "Memory recall",
            "Memory save",
            "Sync, child lock",
            "Light, massage",
            "Control mode",
        ),
        (
            _ormatek_one_shot(profile)
            if profile in ormatek_smartbed.PROFILES.values()
            else _eshine_one_shot(profile)
            if profile in okin_profiles.ESHINE_PROFILES.values()
            else (
                profile.name,
                _okin_tap(profile.recall),
                _okin_tap(profile.recall),
                lp_store,
                "n/a",
                f"head/foot toggle and massage stop once; other taps {_okin_tap(profile.tap)}",
                "n/a",
            )
            if profile is okin_profiles.LEGGETT_PROFILES["lp_control"]
            else (profile.name, *([_DEADLINE] * 3), "n/a", _DEADLINE, "n/a")
            if profile in (*okin_profiles.BEDDING_PROFILES.values(), *okin_profiles.JOBS_PROFILES.values())
            else (
                profile.name,
                "held recall",
                "held M1/M2",
                "same frame, bounded save hold",
                "n/a",
                "one-shot, see profile",
                "n/a",
            )
            if profile in (ultramatic.PROFILE, sleeptime.PROFILE)
            else (profile.name, "held preset", "n/a", "n/a", "n/a", "held key", "n/a")
            if profile in sleeptone.PROFILES.values()
            else (
                profile.name,
                _okin_tap(profile.recall),
                "n/a" if profile is customatic_demo.PROFILE else _okin_tap(profile.recall),
                _okin_tap(profile.memory_save)
                + (" (or the handset's hold)" if not profile.keys else ""),
                _okin_tap(profile.long_press),
                _okin_tap(profile.tap)
                if not profile.keys
                or any(key.startswith(("light", "massage")) for key in profile.keys)
                else "n/a",
                _okin_tap(profile.control_mode),
            )
            for profile in profiles
        ),
    )
    store_ms, slot_ms = okin_profiles.LEGGETT_STORE_HOLD_MS
    return _block(
        "### Profile summary",
        summary,
        "### Hold and release timing",
        hold,
        "Entry pulse settings are the configured motor pulse count and delay.",
        "### One-shot timing",
        one_shot,
        f"Prodigy and U Series profiles also stream Flat for {okin_profiles.LEGGETT_POSITION_HOLD_MS} ms. "
        "Prodigy 2 and 2L also stream their memories and Snore. Prodigy profiles save a favorite "
        f"by holding the store key {store_ms} ms, then the slot {slot_ms} ms. "
        "The LP Control row gives its separate timing for Flat, memory recall and memory save.",
        f"Customatic named memory controls hold "
        f"{okin_profiles.CUSTOMATIC_APP_HOLD_MS} ms with no STOP. SIMMONS saves Custom "
        f"Mode by holding its recall key {okin_profiles.SIMMONS_SAVE_HOLD_MS} ms. "
        "AdjustableM5X4 presets and recalls are held keys on its refresh; it streams "
        f"Flat for {okin_profiles.STARCODE_ABM5_4_FLAT_HOLD_MS} ms and saves or resets for "
        f"{okin_profiles.STARCODE_ABM5_4_SAVE_HOLD_MS} ms. SleepEase P1 presets are held "
        "keys on its refresh too, as are eShine presets, its Flat + Zero-G chord and its "
        "light; its massage keys are one write. The OKIN Bedding apps hold every action "
        f"to its own deadline, saves for {okin_profiles.BEDDING_SAVE_HOLD_MS} ms except "
        "Rize Remedy II, whose save chord has no threshold; see their "
        "profiles.",
    )


def render_okin_nframe_transports() -> str:
    rows = (
        ("Service", okin_codec.SERVICE_UUID, "All profiles"),
        ("Write", okin_codec.WRITE_UUID, "All profiles"),
        ("Position notify", okin_codec.POSITION_UUID, "Okimat (receivers that expose it)"),
        ("Status notify", okin_codec.STATUS_UUID, "Leggett Okin"),
        (
            "Revision selector",
            okin_codec.REVISION_SELECTOR_UUID,
            "Leggett Okin (presence selects R1)",
        ),
        ("Settings write", okin_codec.SETTINGS_WRITE_UUID, "Leggett Okin Prodigy profiles"),
        ("Settings notify", okin_codec.SETTINGS_NOTIFY_UUID, "Leggett Okin Prodigy profiles"),
        ("Service", NORDIC_UART_SERVICE_UUID, "40-bit profiles"),
        ("Write", NORDIC_UART_WRITE_CHAR_UUID, "40-bit profiles"),
        (
            "Notify",
            NORDIC_UART_READ_CHAR_UUID,
            "SIMMONS, Simmons Blue, SleepEase, Sleepy's, AdjustableM5X4, eShine, Shuda, Sleeptime, Sleeptone BOX24",
        ),
    )
    return _block(
        _table(
            ("Role", "UUID", "Used by"), ((role, f"`{uuid}`", users) for role, uuid, users in rows)
        ),
        f"The settings channel opens with {_hex(okin_codec.SETTINGS_INIT)} after subscribing. "
        "SIMMONS also accepts FFE5/FFE9 with FFE0/FFE4, and AdjustableM5X4 two more "
        "transports; see their profiles.",
    )


def _okin_frame(profile: okin_profiles.OkinNFrameProfile, word: int, name: str = "") -> str:
    if profile.envelope == "gateway":
        return _hex(okin_codec.gateway_frame(word))
    if profile.envelope == "keeson_e6" and name not in profile.plain_keys:
        return _hex(keeson_codec.frame(word, header=0xE6, side=0))
    if profile.width == 5:
        return _hex(okin_codec.frame40(word))
    return _hex(okin_codec.frame(word, profile.width))


def _okin_key_table(
    profiles: tuple[okin_profiles.OkinNFrameProfile, ...], *, envelope: bool
) -> list[str]:
    names: list[str] = []
    for profile in sorted(profiles, key=lambda profile: -len(profile.keys)):
        names += [name for name in profile.keys if name not in names]
    longs: list[str] = []
    for profile in profiles:
        longs += [name for name in profile.long_keys if name not in longs]
    multi = len(profiles) > 1
    header = ["Command", "Word"]
    if multi:
        header.append("Profiles")
    header.append("Frame")
    if envelope:
        header.append("Envelope (R0)")
    rows = []
    for table, width in (("keys", 4), ("long_keys", 8)):
        for name in names if table == "keys" else longs:
            words = {
                getattr(profile, table)[name]
                for profile in profiles
                if name in getattr(profile, table)
            }
            for word in sorted(words):
                users = [p for p in profiles if getattr(p, table).get(name) == word]
                label = _OKIN_KEY_LABELS.get(name, f"`{name}`")
                if profiles[0] is N32:
                    label = {
                        "head_up": "Upper up",
                        "head_down": "Upper down",
                        "foot_up": "Lower up",
                        "foot_down": "Lower down",
                        "cervical_up": "Cervical up",
                        "cervical_down": "Cervical down",
                        **n32.PRESET_LABELS,
                    }.get(name, label)
                if name.isdigit():
                    label = f"Index {name}"
                digits = 2 * (8 if table == "long_keys" else max(width, profiles[0].width))
                if profiles[0].width == 12:
                    # The two 32-bit fields; the trailing padding is always zero.
                    row = [label, f"`{word >> 64:08X} {(word >> 32) & 0xFFFFFFFF:08X}`"]
                else:
                    row = [label, f"`0x{word:0{min(digits, 16)}X}`"]
                if multi:
                    labels = [p.name for p in users]
                    row.append(", ".join(labels) if len(users) < len(profiles) else "all")
                if table == "long_keys":
                    row.append(_hex(okin_codec.frame(word, 8)))
                else:
                    row.append(" or ".join(sorted({_okin_frame(p, word, name) for p in users})))
                if envelope:
                    row.append(_hex(okin_codec.gateway_frame(word)))
                rows.append(tuple(row))
    if any(0 in profile.keys.values() for profile in profiles):
        return _table(tuple(header), rows)
    stop_frames = " or ".join(sorted({_okin_frame(p, 0) for p in profiles}))
    zero = "`00000000 00000000`" if profiles[0].width == 12 else "`0x00000000`"
    stop = ["STOP / release", zero, *(["all"] if multi else []), stop_frames]
    if envelope:
        stop.append(_hex(okin_codec.gateway_frame(0)))
    return _table(tuple(header), [*rows, tuple(stop)])


def render_okin_nframe_keys() -> str:
    return _block(
        "#### DewertOkin keys",
        _okin_key_table(_OKIN_GROUPS["DewertOkin"], envelope=True),
        "#### RF ECO BT keys",
        _okin_key_table(_OKIN_GROUPS["RF ECO BT"], envelope=False)[:-1],
        "The stair profile has no STOP: release ends the refresh.",
        "#### Customatic keys",
        _okin_key_table(_OKIN_GROUPS["Customatic"], envelope=False),
        "#### Leggett Okin keys",
        _okin_key_table(_OKIN_GROUPS["Leggett Okin"], envelope=True),
        "#### SIMMONS keys",
        _okin_key_table(_OKIN_GROUPS["SIMMONS"], envelope=False),
        "SmartBed and unmatched names send the 40-bit frame, OKIN names the Keeson E6 "
        "frame. The inclined keys keep the 40-bit frame on both.",
        "#### SleepEase keys",
        _okin_key_table(_OKIN_GROUPS["SleepEase"], envelope=False),
        "SleepDriver (P1) words by the app's command index; index 1 is STOP. The "
        "profile's other static frames and the XiaoBao (P2) and P3 packets are listed "
        "in its section.",
        "#### Sleepy's legacy CB25 keys",
        _okin_key_table(_OKIN_GROUPS["Sleepy's legacy CB25"], envelope=False),
        "#### AdjustableM5X4 keys",
        _okin_key_table(_OKIN_GROUPS["AdjustableM5X4"], envelope=False),
        "Keyed by the app's action names. BOX15 and BOX1220 move with their own "
        "frames, so their profiles hold only the shared keys; BOX25_STAR sends "
        "StarCode only.",
        "#### eShine keys",
        _okin_key_table(_OKIN_GROUPS["eShine"], envelope=False),
        "The app's one key table; each product selector exposes the rows listed for it.",
        "#### Okin CST keys",
        _okin_key_table(_OKIN_GROUPS["Okin CST"], envelope=False),
        "The word column shows the primary and secondary fields. Each product lists "
        "the controls it supports; held motors send the OR of their primary words.",
        "#### OKIN Bedding app keys",
        _okin_key_table(_OKIN_GROUPS["OKIN Bedding apps"], envelope=False),
        "Each app's action table, by the app's action names.",
        "#### Resident Adjustable Base keys",
        _okin_key_table(_OKIN_GROUPS["Resident Adjustable Base"], envelope=False),
        "#### Okin 64-Bit keys",
        _okin_key_table(_OKIN_GROUPS["Okin 64-Bit"], envelope=False),
        "#### Adjustable bed (Lumbar) keys",
        _okin_key_table(_OKIN_GROUPS["Adjustable bed (Lumbar)"], envelope=False),
        "The 25_42_02 and 36_33_04a tables share these words; 35_22_01 sends StarCode "
        "`5A` frames, listed in its profile.",
    )


def _okin_remote_words(field: str) -> dict[int, list[str]]:
    words: dict[int, list[str]] = {}
    for code, remote in OKIN_UUID_REMOTES.items():
        if code not in OKIMAT_VARIANTS:
            continue
        value = getattr(remote, field)
        if isinstance(value, OkinUuidComplexCommand):
            value = value.data
        if value is not None:
            words.setdefault(value, []).append(code)
    return words


def render_okin_nframe_okimat() -> str:
    fields = (
        ("Back up / down", ("back_up", "back_down")),
        ("Legs up / down", ("legs_up", "legs_down")),
        ("Head (tilt) up / down", ("head_up", "head_down")),
        ("Feet up / down", ("feet_up", "feet_down")),
        ("Flat", ("flat",)),
        ("Memory 1-4", ("memory_1", "memory_2", "memory_3", "memory_4")),
        ("Memory save", ("memory_save",)),
        ("Under-bed light", ("toggle_lights",)),
        ("Sync both sides", ("sync",)),
        ("Child lock", ("child_lock",)),
        ("Zero-gravity", ("zero_gravity",)),
    )
    codes = [code for code in OKIN_UUID_REMOTES if code in OKIMAT_VARIANTS]
    rows = []
    for label, names in fields:
        words: set[int] = set()
        users: set[str] = set()
        for name in names:
            for word, remotes in _okin_remote_words(name).items():
                words.add(word)
                users.update(remotes)
        rows.append(
            (label, str(len(users)), ", ".join(f"`0x{word:08X}`" for word in sorted(words)))
        )
    massage = [code for code in codes if OKIN_UUID_REMOTES[code].massage]
    rows.append(("Massage", str(len(massage)), "per handset"))
    timed = sorted(
        {
            (save.count, save.wait_time)
            for code in codes
            if isinstance(save := OKIN_UUID_REMOTES[code].memory_save, OkinUuidComplexCommand)
        }
    )
    flats = _okin_remote_words("flat")
    flat_table = _table(
        ("Flat word", "Codes"),
        (
            (f"`0x{word:08X}`", ", ".join(sorted(users, key=int)))
            for word, users in sorted(flats.items())
        ),
    )
    slots: dict[int, list[str]] = {}
    for code in codes:
        remote = OKIN_UUID_REMOTES[code]
        keys = (remote.memory_1, remote.memory_2, remote.memory_3, remote.memory_4)
        top = max((slot for slot, key in enumerate(keys, 1) if key is not None), default=0)
        if top:
            slots.setdefault(top, []).append(code)
    slot_table = _table(
        ("Memory slots", "Codes"),
        ((str(top), ", ".join(sorted(users, key=int))) for top, users in sorted(slots.items())),
    )
    return _block(
        f"{len(codes)} selectable handset codes. Each row counts the codes that define the "
        "key and lists every command word they use for it.",
        _table(("Key", "Codes", "Command words"), rows),
        "Handset memory-save holds: "
        + ", ".join(f"{count} × {wait} ms" for count, wait in timed)
        + ". Other handsets use the profile's default memory save.",
        "Flat words per handset:",
        flat_table,
        "Memory slots per handset (the highest slot each code defines):",
        slot_table,
    )


def render_adjustable_lumbar() -> str:
    tables: tuple[adjustable_lumbar.Table, ...] = ("25_42_02", "35_22_01", "36_33_04a")
    common = tuple(okin_profiles.ADJUSTABLE_LUMBAR_KEYS)
    new_keys = tuple(adjustable_lumbar.STAR_KEYS)
    rows = [
        (action, *(_hex(control_frame(table, action)) for table in tables))
        for action in common
    ]
    rows.extend(
        (
            action,
            *(
                _hex(frame) if (frame := adjustable_lumbar.layout_frame(table, action)) else "—"
                for table in tables
            ),
        )
        for action in new_keys
    )
    rows.extend(
        (
            ("Connect status query", *(_hex(adjustable_lumbar.STATUS_QUERY[table]) for table in tables)),
            ("Massage status query", *(_hex(check_massage_frame(table)) for table in tables)),
        )
    )
    rows.extend(
        (f"Massage timer, {minutes} min", "—", _hex(adjustable_lumbar.massage_timer_frame(minutes)), "—")
        for minutes in adjustable_lumbar.MASSAGE_TIMERS
    )
    return _block(_table(("Control", *(f"`{table}`" for table in tables)), rows))


def render_adjustable_bed() -> str:
    from custom_components.adjustable_bed.profiles import adjustable_bed as app

    rows = (
        (profile.key, profile.table, action, _hex(frame))
        for profile in ADJUSTABLE_BED_PROFILES.values()
        for action, frame in profile.frames.items()
    )
    star = ADJUSTABLE_BED_PROFILES["35_22_01"]
    split_rows = (
        (control, _hex(left), _hex(right))
        for control, left, right in (
            *((key, star.frame(key, 1), star.frame(key, 2)) for key in ("head_up", "light", "stop", "voice_stop")),
            *((f"Timer {minutes} minutes", app.timer_frame(minutes, 1), app.timer_frame(minutes, 2))
              for minutes in app.TIMER_MINUTES),
            *((f"Direct {key}", app.side_voice_preset(key, "left"), app.side_voice_preset(key, "right"))
              for key in app.SIDE_PRESETS),
        )
    )
    return _block(
        _table(("Profile", "Asset", "Control", "Bytes"), rows),
        _table(("Split control", "Left", "Right"), split_rows),
        _table(
            ("Gesture", "Schedule", "Release"),
            (
                ("Connect", f"Status at {app.START_STATE_MS} ms, massage at {app.START_MASSAGE_MS} ms", "None"),
                ("Touch movement", f"Immediate, every {REFRESH_MS} ms", "STOP at 0 and 100 ms"),
                ("Split position movement", f"Immediate, every {REFRESH_MS} ms", "STOP at 0, 100 and 200 ms"),
                ("Save preset", f"Repeat for {SAVE_HOLD_MS} ms", "Ordinary release"),
                ("Set timer on a label", "One setting", "None"),
                ("Cycle timer", "One setting", "Two STOP writes, then massage query"),
            ),
        ),
    )


def render_resident_session() -> str:
    from custom_components.adjustable_bed.beds.resident import controller as resident

    p = okin_profiles
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            (
                (
                    "Control (with response)",
                    f"`{okin_codec.SERVICE_UUID}`",
                    f"`{okin_codec.WRITE_UUID}`",
                ),
                ("Notification", f"`{okin_codec.SERVICE_UUID}`", f"`{resident.NOTIFY_UUID}`"),
                ("Model read (ignored)", f"`{resident.INFO_SERVICE}`", f"`{resident.MODEL_UUID}`"),
            ),
        ),
        _table(
            ("Operation", "Frame", "Schedule"),
            (
                (
                    "Massage query",
                    _hex(resident.QUERY_MASSAGE),
                    f"now and +{p.RESIDENT_QUERY_DELAY_MS} ms on startup and massage release",
                ),
                (
                    "Clock query",
                    _hex(resident.QUERY_CLOCK),
                    f"{p.RESIDENT_CLOCK_QUERY_DELAY_MS} ms after clock setting",
                ),
                (
                    "Local clock (2026-11-10 07:08:09)",
                    _hex(okin_codec.calendar_record(0xE7, (126, 10, 10, 7, 8, 9))),
                    f"once at connect +{p.RESIDENT_CLOCK_DELAY_MS} ms, also manual sync",
                ),
            ),
        ),
        f"Model read: connect +{p.RESIDENT_INFO_DELAY_MS} ms; notification retry gaps: "
        + "/".join(str(ms) for ms in p.RESIDENT_NOTIFY_RETRIES_MS)
        + " ms. "
        + "Name prefixes (case-insensitive): "
        + ", ".join(f"`{v}`" for v in p.RESIDENT_NAME_PREFIXES)
        + ".",
    )


def render_superior_sleep() -> str:
    from custom_components.adjustable_bed.profiles import superior_sleep as p
    return _block(
        _table(("Profile", "Bed type", "App motor labels", "Presets", "Massage adjustments", "Programmable"), (
            (profile.key, "`superior_sleep`", ", ".join(profile.axes), ", ".join(profile.presets),
             ", ".join(profile.adjustments), ", ".join(profile.programmable))
            for profile in p.PROFILES.values()
        )),
        _table(("Name route", "Service", "Write without response", "Notify"), (
            (name, f"`{t.service}`", f"`{t.write}`", f"`{t.notify}`") for name, t in p.TRANSPORTS.items()
        )),
        _table(("Action", "Frame"), ((key, _hex(frame)) for key, frame in p.FRAMES.items())),
        _table(("Operation", "Timing"), (
            ("Held refresh", f"{p.REFRESH_MS} ms"),
            ("One-shot, STOP and queries", f"{p.ONCE_COUNT} attempts, {p.REFRESH_MS} ms apart"),
            ("Save/reset gesture", f"{p.SAVE_MS} ms of the recall/chord frame, then STOP"),
            ("Motion activation on/off", f"{p.MOTION_MS} ms refresh, then end without STOP"),
            ("Massage release", f"Refresh continues until query starts after {p.MASSAGE_RELEASE_MS} ms; no STOP"),
            ("Startup massage / post-alarm query", f"+{p.QUERY_DELAY_MS} ms from operation start"),
        )),
        "Selected speech targets: " + ", ".join(f"`{key}`" for key in p.SPEECH_ACTIONS) + ".",
    )


def render_rize_home() -> str:
    p = rize_home
    return _block(
        _table(
            ("Profile", "Bed type", "Motors", "Presets", "Programmable", "Poll query starts"),
            (
                (
                    profile.key,
                    "`rize_home`",
                    ", ".join(profile.axes),
                    ", ".join(profile.presets),
                    ", ".join(profile.programmable),
                    ", ".join(f"+{ms} ms" for ms in profile.poll_query_offsets_ms),
                )
                for profile in p.PROFILES.values()
            ),
        ),
        _table(
            ("Role", "UUID"),
            (
                ("Service", f"`{p.SERVICE_UUID}`"),
                ("Write without response", f"`{p.WRITE_UUID}`"),
                ("Notify / indicate", f"`{p.NOTIFY_UUID}`"),
            ),
        ),
        _table(("Action", "Frame"), ((action, _hex(frame)) for action, frame in p.FRAMES.items())),
        _table(
            ("Operation", "Timing"),
            (
                ("Held refresh", f"{p.REFRESH_MS} ms"),
                ("Once writes", ", ".join(f"+{ms} ms" for ms in p.ONCE_OFFSETS_MS)),
                ("Program / reset / sensor", f"{p.SAVE_MS} ms"),
                ("Intensity poll", f"{p.POLL_MS} ms"),
                (
                    "Massage release",
                    f"STOP at +{p.RELEASE_STOP_MS} ms; query {p.RELEASE_QUERY_MS} ms later",
                ),
                ("Startup settling", f"{p.MTU_SETTLE_MS} ms"),
                ("Subscription retry", f"once after {p.NOTIFY_RETRY_MS} ms"),
            ),
        ),
    )


def render_okin_motionbed() -> str:
    from custom_components.adjustable_bed.const import (
        KEESON_BASE_NOTIFY_CHAR_UUID,
        KEESON_BASE_WRITE_CHAR_UUID,
    )
    profile = okin_profiles.OKIN_MOTIONBED
    return _block(
        _table(("Role", "Service", "Characteristic", "Mode"), (
            ("Control", "last matching service in Android UUID order", f"`{KEESON_BASE_WRITE_CHAR_UUID}`", "write with response; requires write property"),
            ("Notification", "last matching service in Android UUID order", f"`{KEESON_BASE_NOTIFY_CHAR_UUID}`", "notify when supported; subscription failure does not gate writes"),
        )),
        _table(("Action", "Word", "Final frame"), (
            (key.replace("_", " "), f"`0x{word:08X}`", _hex(okin_codec.gateway_frame(word)))
            for key, word in profile.keys.items()
        )),
        f"Held directions refresh every {profile.hold.repeat_ms} ms, then send {profile.hold.releases} manual STOP. "
        f"Memory slots: {profile.memory_slots}. Presets, memory programming and light parameters write once.",
    )


def render_customatic_demo_controls() -> str:
    profile = customatic_demo.PROFILE
    labels = {
        "back_up": "Head up", "back_down": "Head down",
        "legs_up": "Foot up", "legs_down": "Foot down",
        "rotation_up": "Turn left", "rotation_down": "Turn right",
        "seat_up": "Seat up", "seat_down": "Seat down",
        "auto_flat": "Automatic flat", "auto_sit": "Automatic sitting up",
        "light_toggle": "Under-bed light toggle",
        "light_auto": "Automatic under-bed light",
        "light_timer": "Cycle under-bed light timer",
        "stop": "Neutral release / STOP",
    }
    return _block(
        _table(("Control", "Frame"), (
            *((labels[key], _hex(okin_codec.frame(word, profile.width))) for key, word in profile.keys.items()),
            ("Demo status query", _hex(customatic_demo.STATUS_QUERY)),
        )),
        f"Held controls refresh every {profile.hold.repeat_ms} ms. The first neutral attempt is "
        f"{profile.hold.release_after_ms} ms after release, followed by the second "
        f"{profile.hold.release_ms} ms later.",
    )


def render_rize_remedy_ii_controls() -> str:
    profile = okin_profiles.RIZE_REMEDY_II
    return _block(_table(
        ("Control", "Frame"),
        ((action.replace("_", " ").title(), _hex(okin_codec.frame(word, profile.width)))
         for action, word in profile.keys.items()),
    ))


def render_apex() -> str:
    from custom_components.adjustable_bed.profiles.comfort_enhancement3 import REMOTES, codes
    return _block(
        _table(("Index", "Exact remote codes", "Additional app groups", "Memory", "ZG", "TV / Zzz", "QS", "Massage", "Wake massage", "Flat", "UBL", "Tilt"),
               ((str(i), ", ".join(codes(i)), ", ".join(g[1] for g in r.groups) or "none",
                 "M1/M2" if r.m2 else "M1", *("yes" if v else "no" for v in (r.zg, r.tv, r.qs, r.massage, r.wake_massage, r.flat, r.light, r.tilt))) for i, r in enumerate(REMOTES))),
        _okin_key_table(tuple(APEX_PROFILES.values()), envelope=False),
    )


def render_ormatek_smartbed() -> str:
    yes = {False: "no", True: "yes"}
    return _block(
        _table(
            ("Remote", "Exact codes", "Extra movement", "Immediate presets",
             "Live massage", "System light", "Massage-page light", "Wake-up massage", "Wake-up positions"),
            (
                (str(index + 1), ", ".join(remote.codes),
                 ", ".join([label for _, label, _, _ in remote.extra_controls]
                           + ["Tilt"] * remote.tilt) or "none",
                 ", ".join(_OKIN_KEY_LABELS.get(key, key.replace("_", " ").capitalize())
                           for key in remote.direct_presets if key != "tilt") or "none",
                 yes[remote.massage], yes[remote.light], yes[remote.massage_page_light],
                 yes[remote.wake_massage],
                 ", ".join(ormatek_smartbed.WAKE_PRESETS[key] for key in remote.wake_actions))
                for index, remote in enumerate(ormatek_smartbed.REMOTES)
            ),
        ),
        _okin_key_table(tuple(ormatek_smartbed.PROFILES.values()), envelope=False),
    )


def render_ormatek_timing() -> str:
    return _block(
        _table(
            ("Operation", "Timing"),
            (
                ("Held control", f"Immediate, then every {ormatek_smartbed.REFRESH_MS} ms"),
                ("Release or cancellation", "STOP 200 ms and 300 ms after the hold ends"),
                ("Preset, recall or light tap", "One write, then STOP at +200 ms and +300 ms"),
                ("Save position", "40 arm frames then three memory frames, all 100 ms apart"),
                ("Live massage setup and steps", f"Zero and action frames {ormatek_smartbed.MASSAGE_INTERVAL * 1000:g} ms apart"),
                ("Stop massage", "Direct off and scheduled off together, repeated after 100 ms"),
                ("Wake-up frame", f"{ormatek_smartbed.WAKE_INTERVAL * 1000:g} ms between submissions"),
            ),
        ),
    )


def render_n32_session() -> str:
    from datetime import datetime

    return _block(
        _table(
            ("Role", "UUID"),
            (
                ("Service", f"`{NORDIC_UART_SERVICE_UUID}`"),
                ("Write, with response", f"`{NORDIC_UART_WRITE_CHAR_UUID}`"),
                ("Notify or indicate", f"`{NORDIC_UART_READ_CHAR_UUID}`"),
            ),
        ),
        _table(
            ("Operation", "Frame", "Schedule"),
            (
                *(
                    (f"Query slot {slot}", _hex(n32.query_frame(slot)), "startup and on request")
                    for slot in n32.SLOTS
                ),
                (
                    "Clock (2026-11-12 23:59:01)",
                    _hex(n32.clock_frame(datetime(2026, 11, 12, 23, 59, 1))),
                    f"connect +{n32.CLOCK_DELAY_S * 1000:g} ms",
                ),
                *(
                    (
                        f"Delete slot {slot}",
                        _hex(n32.alarm_frame(slot, 0, 0, 0, 0, 0)),
                        "then query the same slot",
                    )
                    for slot in n32.SLOTS
                ),
                (
                    "Slot 1, Monday 06:30, M1",
                    _hex(n32.alarm_frame(1, 6, 30, n32.alarm_week((0,)), n32.ALARM_MODES["m1"], 1)),
                    "set then query slot 1",
                ),
            ),
        ),
        _table(
            ("Property", "Value"),
            (
                ("Held refresh", f"{n32.REFRESH_MS} ms"),
                ("Frame-button threshold", f"{n32.FRAME_HOLD_MS} ms"),
                ("Release", f"{N32.hold.releases} STOP"),
                ("Alarm slots", ", ".join(map(str, n32.SLOTS))),
                (
                    "Alarm modes",
                    ", ".join(f"{name}: {code}" for name, code in n32.ALARM_MODES.items()),
                ),
            ),
        ),
    )


def render_leva_routes() -> str:
    """Render the three Leva wire routes and independent app-screen choices."""
    return _block(
        _table(
            ("Route", "Service", "Write characteristic", "Write mode"),
            (
                (route.title(), f"`{transport.service}`", f"`{transport.write}`",
                 "With response" if transport.response else "Without response")
                for route, transport in leva.TRANSPORTS.items()
            ),
        ),
        _table(
            ("Model", "Nordic UART Remote and Home", "OKIN Remote", "OKIN Home"),
            (
                (model.label, model.nordic_route.title(), "OKIN" if model.okin_remote else "None", "OKIN")
                for model in leva.MODELS.values()
            ),
        ),
    )


def render_leva_controls() -> str:
    """Show Remote controls for the routes on which each model has a Remote."""
    names = {
        "flat": "Flat", "zeroG": "zero gravity", "antiSnore": "anti-snore", "tv": "TV",
        "memory1": "recall memory 1", "memory2": "recall memory 2",
        "light": "light", "underBedLight": "under-bed light",
        "massageHeadPlus": "head massage", "massageFeetPlus": "feet massage",
        "massageTimer": "massage timer", "massageMode": "massage mode",
    }
    rows = []
    for model in leva.MODELS.values():
        profile = leva.LevaProfile(model, "nordic")
        rows.append((
            model.label,
            ", ".join(profile.axes).capitalize(),
            ", ".join(label for action, label in names.items() if profile.allows_tap(action, home=False)),
        ))
    return _block(_table(("Model", "Remote movement", "Remote presets and extras"), rows))


def render_leva_commands() -> str:
    """Render the literals through the actual encoder for each route."""
    routes = tuple(leva.TRANSPORTS.values())
    actions = dict.fromkeys(action for transport in routes for action in transport.words)
    return _block(
        _table(
            ("App command", "Evolution", "Ascent", "OKIN"),
            (
                (f"`{action}`", *(
                    _hex(transport.frame(action)) if action in transport.words else ""
                    for transport in routes
                ))
                for action in actions
            ),
        ),
    )


def render_leva_timing() -> str:
    return _block(
        _table(
            ("Route", "Held refresh", "Release copies", "Release gap", "Write retry gaps"),
            (
                (route.title(), f"{leva.REFRESH_MS} ms", str(transport.stop_copies),
                 f"{transport.stop_gap * 1000:g} ms" if transport.stop_copies > 1 else "",
                 ", ".join(f"{gap * 1000:g} ms" for gap in transport.retry_gaps))
                for route, transport in leva.TRANSPORTS.items()
            ),
        ),
        f"The link settles for {leva.SETUP_SECONDS * 1000:g} ms after notification setup. "
        f"Ascent clock sync writes {leva.CLOCK_COPIES} records at "
        f"{leva.CLOCK_GAP_SECONDS * 1000:g} ms gaps and settles for "
        f"{leva.CLOCK_SETTLE_SECONDS * 1000:g} ms.",
    )


def render_shuda_controls() -> str:
    from datetime import datetime

    alarm = okin_codec.ShortAlarmReport(
        1, shuda.edited_week(range(5)), shuda.ALARM_MODES["memory_1"], 7, 30, 1
    )
    return _block(
        _okin_key_table((shuda.SHUDA,), envelope=False),
        _table(
            ("Alarm and clock operation", "Example frame"),
            (
                ("Sync local clock (2026-11-24 14:37:42)", _hex(shuda.clock_frame(
                    datetime(2026, 11, 24, 14, 37, 42)
                ))),
                ("Set slot 1, weekdays at 07:30, memory 1", _hex(shuda.alarm_frame(alarm))),
                ("Turn off the same slot, retaining its schedule", _hex(shuda.alarm_frame(
                    okin_codec.ShortAlarmReport(1, alarm.week, alarm.mode, 7, 30, 0)
                ))),
                *((f"Query slot {slot}", _hex(shuda.query_frame(slot)))
                  for slot in (*shuda.ORDINARY_SLOTS, 3)),
            ),
        ),
        _table(
            ("Setting", "Value"),
            (
                ("Held refresh", f"{shuda.REFRESH_MS} ms"),
                ("Save gesture", f"{shuda.SAVE_HOLD_MS / 1000:g} seconds"),
                ("Maximum recall hold", f"Less than {shuda.RECALL_LIMIT_MS / 1000:g} seconds"),
                ("Release", f"{shuda.SHUDA.hold.releases} STOP"),
                ("Alarm wake actions", ", ".join(f"`{mode}` ({value})" for mode, value in shuda.ALARM_MODES.items())),
            ),
        ),
    )


def render_minamoto() -> str:
    """Render Minamoto's two explicit control and alarm routes."""
    from custom_components.adjustable_bed.alarm import AlarmRequest

    local_time = datetime(2026, 12, 1, 7, 45, 58)
    controls = [
        (
            action.replace("_", " ").capitalize(),
            _hex(minamoto.control_frame("p1", action)),
            _hex(minamoto.control_frame("p2", action)),
        )
        for action in (*minamoto.CONTROL_WORDS, "memory_2")
    ]
    utility = [
        (
            route.upper(),
            _hex(minamoto.clock_frame(route, local_time)),
            ", ".join(_hex(frame) for frame in minamoto.query_frames(route)),
        )
        for route in minamoto.MEMORY_2
    ]
    examples = (
        ("Set slot 1, Monday at 08:10, Memory 1", 1, True, 8, 10, (0,)),
        ("Set slot 2, Saturday at 22:37, Memory 2", 2, True, 22, 37, (5,)),
        ("Disable slot 1", 1, False, 0, 0, ()),
        ("Disable slot 2", 2, False, 0, 0, ()),
    )
    alarms = []
    for label, slot, enabled, hour, minute, weekdays in examples:
        request = AlarmRequest(
            slot=slot, enabled=enabled, hour=hour, minute=minute, weekdays=weekdays,
            wake_action=f"memory_{slot}", reference_time=local_time,
        )
        empty_sibling = minamoto.AlarmReport(3 - slot, 0, 0, 0, 0, False)
        alarms.append((
            label,
            _hex(minamoto.p1_alarm_frame(minamoto.alarm_target("p1", request), empty_sibling)),
            _hex(minamoto.p2_alarm_frame(minamoto.alarm_target("p2", request))),
        ))
    return _block(
        _table(("Control", "P1", "P2"), controls),
        _table(("Route", "Clock example (2026-12-01 07:45:58 local)", "Alarm list query"), utility),
        _table(("Alarm example", "P1 with the other slot empty", "P2"), alarms),
        _table(
            ("Timing", "Delay"),
            (
                ("Held position refresh", f"{minamoto.REFRESH_INTERVAL * 1000:g} ms"),
                ("Memory save hold", f"{minamoto.MEMORY_SAVE_MS / 1000:g} s"),
                ("STOP after release", ", ".join(
                    f"+{offset * 1000:g} ms" for offset in minamoto.RELEASE_OFFSETS
                )),
                ("P2 alarm query gap", f"{minamoto.QUERY_GAP * 1000:g} ms"),
                ("Requery after an alarm write", f"{minamoto.ALARM_REQUERY_DELAY * 1000:g} ms"),
            ),
        ),
    )


def render_simmons_blue() -> str:
    from datetime import datetime

    app = simmons_blue
    common = ("stop", "flat", "memory_1", "memory_2", "light")
    return _block(
        _table(
            ("Layout", "Additional held controls"),
            (
                (layout.label, ", ".join(f"`{control}`" for control in layout.held))
                for layout in app.LAYOUTS.values()
            ),
        ),
        _table(
            ("Control", "Frame", "Layouts"),
            (
                (
                    f"`{key}`",
                    _hex(app.control(key)),
                    "All" if key in common else ", ".join(
                        layout.label for layout in app.LAYOUTS.values() if key in layout.held
                    ),
                )
                for key in app.PROFILE.keys
            ),
        ),
        _table(
            ("Operation", "Frame"),
            (
                *((f"Query alarm {slot}", _hex(app.query_alarm(slot))) for slot in app.SLOTS),
                ("Alarm 1, Monday 07:30, Memory 1", _hex(app.alarm_frame(
                    1, app.alarm_week((0,)), app.WAKE_MODES["memory_1"], 7, 30, 1
                ))),
                ("Turn off alarm 2 at 08:15", _hex(app.alarm_frame(
                    2, 0, app.WAKE_MODES["flat"], 8, 15, 0
                ))),
                ("Clock (2026-11-24 13:45:06 local)", _hex(app.clock_frame(
                    datetime(2026, 11, 24, 13, 45, 6)
                ))),
            ),
        ),
        _table(
            ("Behavior", "Value"),
            (
                ("Write", "Nordic UART, with response"),
                ("Held refresh", f"{app.REFRESH_MS} ms"),
                ("Release", f"{app.PROFILE.hold.releases} STOP"),
                ("Memory save hold", f"{app.SAVE_HOLD_MS} ms"),
                ("Alarm modes", ", ".join(
                    f"{app.WAKE_LABELS[mode]} ({value})" for mode, value in app.WAKE_MODES.items()
                )),
            ),
        ),
    )


def render_jobs_settings() -> str:
    from custom_components.adjustable_bed.beds.serenity.jobs import (
        SLEEP_ACTIONS,
        WAKE_ACTIONS,
        AlarmKind,
        alarm_frame,
    )

    rows = [
        ("Clock", "local calendar", _hex(okin_codec.record(6, (26, 11, 27, 5, 8, 9, 10)))),
        ("Read sleep", "", _hex(okin_codec.request(0xC0))),
        ("Read wake", "", _hex(okin_codec.request(0xD0))),
    ]
    channels: tuple[tuple[AlarmKind, dict[str, int]], ...] = (
        ("sleep", SLEEP_ACTIONS),
        ("wake", {**WAKE_ACTIONS, "automatic, Model X or Y": 12, "automatic, Model Z": 7}),
    )
    for kind, actions in channels:
        rows.append((f"Clear {kind}", "", _hex(alarm_frame(kind, 0, 0, 0, 0))))
        rows.extend(
            (kind, action, _hex(alarm_frame(kind, 255, code, 8, 0)))
            for action, code in actions.items()
        )
    return _block(_table(("Setting", "Action (recurring daily at 08:00)", "Frame"), rows))


def render_calma() -> str:
    from datetime import datetime

    from custom_components.adjustable_bed.alarm import AlarmRequest

    labels = ("Extend motor 1", "Retract motor 1", "Extend motor 2", "Retract motor 2", "STOP")
    rows = [(label, _hex(okin_codec.frame40(key))) for label, key in zip(
        labels, (*calma.MOVEMENT.values(), calma.STOP), strict=True
    )]
    rows.extend(
        (label, _hex(okin_codec.frame40(calma.PRESETS[preset])))
        for preset, label in (
            ("flat", "Flat"),
            ("memory_1", "Recall or save memory 1"),
            ("memory_2", "Recall or save memory 2"),
            ("zero_g", "Recall or save zero gravity"),
            ("anti_snore", "Recall or save anti-snore"),
            ("tv", "Recall or save TV"),
        )
    )
    sunday = datetime(2026, 11, 29, 6, 30, 51)
    enabled = AlarmRequest(
        enabled=True, hour=6, minute=30, weekdays=(6,), wake_action="anti_snore",
        reference_time=sunday,
    )
    disabled = AlarmRequest(enabled=False, reference_time=sunday)
    cached = okin_codec.CalmaAlarmReport(0x81, calma.WAKE_ACTIONS["anti_snore"], 6, 30, True)
    rows.extend(
        (label, _hex(frame))
        for label, frame in (
            ("Reset saved positions", okin_codec.frame40(calma.RESET_MEMORY)),
            ("Toggle under-bed light", okin_codec.frame40(calma.LIGHT_TOGGLE)),
            ("Read light state", calma.LIGHT_QUERY),
            ("Read alarm", calma.ALARM_QUERY),
            ("Sync local clock (Sunday 2026-11-29 06:30:51)", calma.clock_frame(sunday)),
            ("Enable anti-snore alarm at 06:30 on Sundays", calma.alarm_frame(enabled, None)),
            ("Disable alarm, retaining schedule", calma.alarm_frame(disabled, cached)),
            ("Disable alarm, schedule unknown", calma.alarm_frame(disabled, None)),
        )
    )
    return _block(_table(("Control", "Okin N-frame"), rows))


def render_calma_alternate() -> str:
    routes = (
        (calma.Receiver.CB25_STAR, False), (calma.Receiver.CB25_STAR, True),
        (calma.Receiver.CB37, False), (calma.Receiver.ELEVATE, True),
    )
    return _block(_table(
        ("Control", "CB25", "CB25 StarCode", "CB37", "Elevate"),
        (
            (key.replace("_", " ").capitalize(), *(
                _hex(calma.alternate_motion(receiver, key, star=star))
                for receiver, star in routes
            ))
            for key in (*calma.MOVEMENT, "stop", "flat")
        ),
    ))


def render_dandy_home() -> str:
    from custom_components.adjustable_bed.alarm import AlarmRequest
    from custom_components.adjustable_bed.const import (
        NORDIC_UART_SERVICE_UUID,
        NORDIC_UART_WRITE_CHAR_UUID,
    )
    from custom_components.adjustable_bed.profiles import dandy_home as p

    controls = [
        (f"{label} {direction}", _hex(okin_codec.frame40(word)))
        for axis, label in (("back", "Left head"), ("legs", "Legs"), ("head", "Right head"))
        for direction, word in zip(("up", "down"), p.MOVEMENT[axis], strict=True)
    ]
    controls.append(("Stop", _hex(okin_codec.frame40(p.STOP))))
    controls.extend(
        (label, _hex(okin_codec.frame40(p.PRESETS[key])))
        for key, label in (
            ("flat", "Flat"), ("zero_g", "Zero gravity"), ("snooze", "Snooze"),
            ("memory_1", "Memory 1"), ("memory_2", "Memory 2"), ("memory_3", "Memory 3"),
        )
    )
    stop_times = ", ".join(str(round(offset * 1000)) for offset in p.STOP_OFFSETS_S)
    now = datetime(2026, 12, 3, 5, 7, 9)
    alarm = AlarmRequest(
        enabled=True, hour=6, minute=45, weekdays=(0, 6), wake_action="memory_1",
        reference_time=now,
    )
    return _block(
        _table(("Service", "Write characteristic", "Write mode"), [
            (NORDIC_UART_SERVICE_UUID, NORDIC_UART_WRITE_CHAR_UUID, "Without response"),
        ]),
        _table(("Control", "Okin N-frame"), controls),
        _table(("Timing", "Value"), [
            ("Hold refresh", f"{p.REFRESH_S * 1000:g} ms"),
            ("Maximum hold", f"{(p.EXECUTION.hold_ceiling_ms or 0) / 1000:g} s"),
            ("STOP offsets", f"{stop_times} ms"),
            ("Recall", f"{p.RECALL_WRITES} writes within {p.RECALL_MAX_S:g} s"),
            ("Save", f"{p.SAVE_WRITES} writes at {p.REFRESH_S * 1000:g} ms intervals"),
        ]),
        _table(("Alarm dialect", "Query", "Clock example", "Alarm example", "Clear"), [
            (dialect.name, _hex(query), _hex(p.alarm_clock(dialect, now)),
             _hex(p.alarm_frame(dialect, p.alarm_target(dialect, alarm))),
             _hex(p.alarm_frame(dialect, p.Version6AlarmStatus(None, 0, None, False))))
            for dialect, query in p.ALARM_QUERIES.items()
        ]),
    )


def _render_gateway_app(app: okin_gateway_apps.GatewayApp) -> str:
    p = okin_gateway_apps
    layouts = [
        (
            selector, layout.label, ", ".join(layout.motors).replace("feet", "foot").capitalize(),
            str(layout.slots), *(_hex(okin_codec.gateway_frame(word)) for word in layout.combined),
        )
        for selector, layout in app.layouts.items()
    ]
    frames = [
        (f"{'Foot' if axis == 'feet' else axis.capitalize()} {direction}", _hex(okin_codec.gateway_frame(word)))
        for axis, keys in app.motion_keys.items()
        for direction, word in zip(("up", "down"), keys, strict=True)
    ]
    frames.extend(
        (f"Recall and save phase for memory {slot}", _hex(okin_codec.gateway_frame(word)))
        for slot, word in enumerate(app.memory_keys, 1)
    )
    frames.extend((
        ("Arm memory save", _hex(okin_codec.gateway_frame(p.ARM_MASK))),
        *((label, _hex(okin_codec.gateway_frame(app.icon_keys[key]))) for key, label in (
            (13, "Synchronization"), (14, "Outlet"), (20, "Under-bed light"), (25, "Child lock"),
        )),
        ("Release / STOP", _hex(okin_codec.gateway_frame(0))),
    ))
    roles = [("Command", p.WRITE_UUID), ("Feedback", p.FEEDBACK_UUID)]
    timing = [
        ("Hold and recall refresh", f"{p.REFRESH_MS} ms"),
        ("Release after submitted hold", f"Immediate neutral, then {app.release_ticks} neutral attempts, first due immediately and the rest {p.REFRESH_MS} ms apart"),
        ("Confirmed memory save", f"{p.ARM_TICKS} arm attempts, then {p.SAVE_TICKS} selected slot attempts, at {p.REFRESH_MS} ms intervals"),
    ]
    if app.shortcut_no_release is not None:
        frames.append(("Synchronization shortcut", _hex(okin_codec.gateway_frame(app.icon_keys[app.shortcut_no_release]))))
        timing.append(("Synchronization shortcut", f"Refresh every {p.REFRESH_MS} ms while held"))
    if app.startup_lock_delay_ms is not None:
        timing.append((
            "Startup lock check",
            f"After {app.startup_lock_delay_ms} ms, {p.STARTUP_LOCK_TICKS} lock and "
            f"{p.STARTUP_IDLE_TICKS} neutral attempts at {p.REFRESH_MS} ms intervals",
        ))
    feedback = [
        (_hex(signature), role.replace("_", " ").capitalize(), appearance)
        for signature, (role, appearance) in app.feedback.items()
    ]
    return _block(
        _table(("Selector", "Layout", "Individual sections", "Memory slots", "Combined up", "Combined down"), layouts),
        _table(("Control", "Gateway frame"), frames),
        _table(("Role", "Characteristic"), roles),
        _table(("Operation", "Nominal timing"), timing),
        _table(("Feedback slice", "App indicator", "Appearance"), feedback),
    )


def render_vispring() -> str:
    profile = vispring
    controls = [
        *((key.replace("_", " ").capitalize(), word) for key, word in profile.MOVEMENT.items()),
        *profile.ACCESSORIES.values(), ("Release / STOP", 0),
    ]
    return _block(
        _table(("Control", "Gateway frame", "Plain frame"), [
            (label, _hex(okin_codec.gateway_frame(word)), _hex(okin_codec.frame(word)))
            for label, word in controls
        ]),
        _table(("Role", "Service UUID", "Characteristic UUID"), [
            ("Key commands", profile.SERVICE, profile.KEY_WRITE),
            ("LED notifications", profile.SERVICE, profile.LED_NOTIFY),
            ("Plain-format selector", profile.SERVICE, profile.PLAIN_SELECTOR),
            ("CSS Range request", profile.CSS_SERVICE, profile.CSS_WRITE),
            ("CSS Range notifications", profile.CSS_SERVICE, profile.CSS_NOTIFY),
            *(("Device Information", profile.DIS_SERVICE, uuid) for uuid in profile.DIS_ORDER),
        ]),
        _table(("Operation", "Timing or payload"), [
            ("CSS request", _hex(profile.CSS_REQUEST)),
            ("Hold refresh", f"Immediate, then every {profile.REFRESH_MS} ms"),
            ("Held release", f"Immediate neutral followed by {profile.RELEASE_TICKS} scheduled repeats. "
                             "The first follows as soon as the initial write completes. "
                             f"The repeats are nominally {profile.REFRESH_MS} ms apart."),
        ]),
    )


def render_swissflex() -> str:
    return _render_gateway_app(okin_gateway_apps.SWISSFLEX)


def render_rummel_remote() -> str:
    return _render_gateway_app(okin_gateway_apps.RUMMEL_REMOTE)


def render_bicoflex() -> str:
    p = okin_gateway_apps
    return _render_smart_remote_app(
        p.BICOFLEX, ("Memory save key", p.BICOFLEX_SAVE), ("Pocket light", p.BICOFLEX_POCKET_LIGHT)
    )


def render_ruf_betten_motor() -> str:
    return _render_smart_remote_app(okin_gateway_apps.RUF_BETTEN_MOTOR)


def _render_smart_remote_app(app: okin_gateway_apps.GatewayApp, *extra: tuple[str, int]) -> str:
    from custom_components.adjustable_bed.const import OKIN_SMART_REMOTE_CSS_SERVICE_UUID

    p = okin_gateway_apps
    layouts = [
        (selector, layout.label, ", ".join(layout.motors).replace("feet", "foot").capitalize())
        for selector, layout in app.layouts.items()
    ]
    controls = [
        (f"{axis.capitalize()} {direction}", word)
        for axis, keys in (*app.motion_keys.items(), ("all", next(iter(app.layouts.values())).combined))
        for direction, word in zip(("up", "down"), keys, strict=True)
    ] + [
        *((f"Memory {slot}", word) for slot, word in enumerate(app.memory_keys, 1)),
        *extra,
        ("Release / STOP", 0),
    ]
    return _block(
        _table(("Item or layout", "App label", "Individual controls"), layouts),
        _table(("Control", "P1", "P2"), [
            (label, _hex(okin_codec.gateway_frame(word)), _hex(okin_codec.frame(word))) for label, word in controls
        ]),
        _table(("Service", "Role", "Characteristic"), [
            (okin_codec.SERVICE_UUID, "Command", p.WRITE_UUID),
            (okin_codec.SERVICE_UUID, "Feedback", p.FEEDBACK_UUID),
            (okin_codec.SERVICE_UUID, "P2 selector", okin_codec.REVISION_SELECTOR_UUID),
            (OKIN_SMART_REMOTE_CSS_SERVICE_UUID, "Range query", okin_codec.SETTINGS_WRITE_UUID),
            (OKIN_SMART_REMOTE_CSS_SERVICE_UUID, "Range feedback", okin_codec.SETTINGS_NOTIFY_UUID),
            *((p.INFO_SERVICE, role.capitalize(), uuid) for uuid, role in p.INFO_ROLES.items()),
        ]),
        _table(("Operation", "Value"), [
            ("Hold refresh", f"{p.REFRESH_MS} ms"),
            ("Release", f"Immediate neutral plus {app.release_ticks} neutral attempts"),
            ("Auxiliary query after subscribing", _hex(okin_codec.SETTINGS_INIT)),
        ]),
    )


def render_hastens() -> str:
    from custom_components.adjustable_bed.beds.hastens import INFO_SERVICE, MODEL_UUID
    from custom_components.adjustable_bed.execution import HOLD_CEILING_MS

    profile = okin_profiles.HASTENS
    controls = {"back": "Head", "legs": "Foot", "combined": "Head and foot"}
    labels = {f"{axis}_{direction}": f"{label} {direction}"
              for axis, label in controls.items() for direction in ("up", "down")}
    frames = [
        (label, _hex(okin_codec.gateway_frame(mask)), _hex(okin_codec.frame(mask)))
        for label, mask in [
            *((labels[key], mask) for key, mask in profile.keys.items()),
            *((f"Recall memory {slot} (HE150)", mask)
              for slot, mask in enumerate(okin_profiles.HASTENS_PRESET_KEYS, 1)),
            ("Save position (HE150)", okin_profiles.HASTENS_SAVE_KEY),
            ("Release / STOP", 0),
        ]
    ]
    roles = [
        ("Movement", okin_codec.SERVICE_UUID, okin_codec.WRITE_UUID),
        ("Feedback", okin_codec.SERVICE_UUID, okin_codec.STATUS_UUID),
        ("P2 marker", okin_codec.SERVICE_UUID, okin_codec.REVISION_SELECTOR_UUID),
        ("Exact model read", INFO_SERVICE, MODEL_UUID),
    ]
    timing = [
        ("Held refresh", f"{profile.hold.repeat_ms} ms nominal"),
        ("Maximum hold", f"{HOLD_CEILING_MS / 1000:g} seconds"),
        ("Release", f"Immediate neutral, then {profile.hold.releases - 1} neutral ticks at {profile.hold.release_ms} ms"),
    ]
    return _block(
        _table(("Control", "P1, marker absent", "P2, marker present"), frames),
        _table(("Role", "Service", "Characteristic"), roles),
        _table(("Operation", "Timing"), timing),
    )


def render_dewert_smart_remote() -> str:
    app = dewert_smart_remote
    labels = {
        "back": "Head", "legs": "Foot", "combined": "Combined",
        "bed_height": "Lift", "chair": "Chair position",
    }
    frames = [
        (f"{label} {direction}", app.PROFILE.keys[f"{motor}_{direction}"])
        for motor, label in labels.items()
        for direction in ("up", "down")
    ]
    frames.extend((
        ("Toggle lamp", app.LIGHT_KEYS["lamp"]),
        ("Toggle under-bed light", app.LIGHT_KEYS["under_bed_light"]),
        ("Release / STOP", 0),
    ))
    return _block(
        _table(
            ("App layout", "Directional controls"),
            ((layout, ", ".join(labels[motor] for motor in motors)) for layout, motors in app.LAYOUTS.items()),
        ),
        _table(
            ("Control", "P1A, marker absent", "P1B, marker present"),
            ((label, _hex(okin_codec.gateway_frame(mask)), _hex(okin_codec.frame(mask))) for label, mask in frames),
        ),
        _table(
            ("Role", "Service", "Characteristic"),
            (
                ("Movement, release and P1B feedback request", okin_codec.SERVICE_UUID, okin_codec.WRITE_UUID),
                ("Control feedback", okin_codec.SERVICE_UUID, okin_codec.STATUS_UUID),
                ("P1B marker", okin_codec.SERVICE_UUID, okin_codec.REVISION_SELECTOR_UUID),
                ("Optional Range request", app.RANGE_SERVICE, okin_codec.SETTINGS_WRITE_UUID),
                ("Optional Range feedback", app.RANGE_SERVICE, okin_codec.SETTINGS_NOTIFY_UUID),
            ),
        ),
        _table(
            ("Query", "Payload", "Timing"),
            (
                ("P1B control feedback", _hex(app.FEEDBACK_REQUEST), f"On connect, then after {app.POLL_SECONDS:g} idle seconds"),
                ("Optional Range", _hex(okin_codec.SETTINGS_INIT), "After the Range notification subscription"),
            ),
        ),
    )


def render_legacy_remote(bed_type: str) -> str:
    from custom_components.adjustable_bed.execution import HOLD_CEILING_MS
    from custom_components.adjustable_bed.profiles import okin_legacy_remotes as app

    profile = app.PROFILES[bed_type]
    controls = [
        (f"{axis.capitalize()} {direction}", mask, ", ".join(
            key for key, layout in profile.layouts.items() if axis in layout.axes
        ))
        for axis, masks in profile.directions.items()
        for direction, mask in zip(("up", "down"), masks, strict=True)
    ]
    all_layouts = ", ".join(profile.layouts)
    controls.extend((
        ("Lower all sections", app.ALL_DOWN, all_layouts),
        *((f"Memory {slot}", mask, all_layouts) for slot, mask in enumerate(profile.memory_keys, 1)),
        ("Under-bed light", app.LIGHT, all_layouts),
        *((label, mask, all_layouts) for label, mask in profile.accessory_keys.values()),
        ("Neutral", 0, all_layouts),
    ))
    timing = [
        ("Key refresh", f"{app.REFRESH_MS} ms"),
        ("Maximum hold", f"{HOLD_CEILING_MS / 1000:g} seconds"),
        ("Neutral burst", f"Immediate zero, then {app.RELEASE_AFTER_REFRESH - 1} at {app.REFRESH_MS} ms "
            f"({app.RELEASE_BEFORE_REFRESH - 1} before the first held refresh)"),
    ]
    if profile.confirmed_save:
        controls.append(("Arm memory save", app.SAVE_ARM, all_layouts))
        timing.append(("Confirmed memory save", f"{app.SAVE_ARM_TICKS} arm writes, then {app.SAVE_SLOT_TICKS} slot writes, at {app.REFRESH_MS} ms intervals"))
    roles = [
        ("Direction and neutral", okin_codec.SERVICE_UUID, okin_codec.WRITE_UUID),
        ("LED notifications", okin_codec.SERVICE_UUID, okin_codec.STATUS_UUID),
        ("R1 marker", okin_codec.SERVICE_UUID, okin_codec.REVISION_SELECTOR_UUID),
    ]
    if profile.auxiliary_status:
        roles.extend((
            ("AUX notifications", app.AUX_SERVICE, app.AUX_NOTIFY),
            (f"AUX startup {_hex(app.AUX_STARTUP)}", app.AUX_SERVICE, app.AUX_WRITE),
        ))
    return _block(
        _table(("Layout", "Motors"), [
            (layout.label, ", ".join(layout.axes)) for layout in profile.layouts.values()
        ]),
        _table(("Control", "Layouts", "R0", "R1"), [
            (label, layouts, _hex(okin_codec.gateway_frame(mask)), _hex(okin_codec.frame(mask)))
            for label, mask, layouts in controls
        ]),
        _table(("Role", "Service", "Characteristic"), roles),
        _table(("Operation", "Timing"), timing),
    )


def render_easy_rest() -> str:
    rows = [
        (control.replace("_", " ").capitalize(), _hex(okin_codec.frame40(key)))
        for control, key in easy_rest.MOVEMENT.items()
    ]
    rows.extend((
        ("Flat", _hex(okin_codec.frame40(easy_rest.FLAT))),
        ("STOP", _hex(okin_codec.frame40(easy_rest.STOP))),
        *((key.replace("_", " ").capitalize(), _hex(okin_codec.frame40(word)))
          for key, word in easy_rest.PRESETS.items()),
        ("Toggle under-bed light", _hex(okin_codec.frame40(easy_rest.LIGHT_TOGGLE))),
        *((f"Cycle massage {key}", _hex(okin_codec.frame40(word)))
          for key, word in easy_rest.MASSAGE_KEYS.items()),
        ("Query light and massage", _hex(easy_rest.STATUS_QUERIES[0])),
        ("Query alarm", _hex(easy_rest.STATUS_QUERIES[1])),
    ))
    receiver = easy_rest.Receiver
    alternate = []
    for control in easy_rest.MOVEMENT:
        alternate.append((
            control.replace("head_foot", "combined").replace("_", " ").capitalize(),
            _hex(easy_rest.movement_frame(receiver.CB254202, True, control)),
            _hex(easy_rest.movement_frame(receiver.CB37, False, control)),
            _hex(easy_rest.movement_frame(receiver.ELEVATE, False, control))
            if control in easy_rest.ELEVATE_MOVEMENT else "Unavailable",
        ))
    alternate.extend((
        ("Flat", *(_hex(easy_rest.flat_frame(model, star)) for model, star in (
            (receiver.CB254202, True), (receiver.CB37, False), (receiver.ELEVATE, False),
        ))),
        ("STOP", *(_hex(easy_rest.stop_frame(model, star)) for model, star in (
            (receiver.CB254202, True), (receiver.CB37, False), (receiver.ELEVATE, False),
        ))),
    ))
    return _block(
        _table(("Control", "Okin N-frame"), rows),
        _table(("Control", "CB25 Star format", "CB37 Common", "Star Elevate"), alternate),
    )


def render_hilding_anders() -> str:
    labels = ("Head up", "Head down", "Foot up", "Foot down", "Lower head and foot")
    profile = okin_profiles.HILDING_ANDERS
    rows = [
        (label, _hex(okin_codec.gateway_frame(mask)))
        for label, mask in zip(labels, profile.keys.values(), strict=True)
    ]
    rows.append(("Release", _hex(okin_codec.gateway_frame(0))))
    timing = [
        ("Held refresh", f"{profile.hold.repeat_ms} ms nominal"),
        ("Release", f"Immediate neutral, then up to {profile.hold.releases - 1} neutral writes at {profile.hold.release_ms} ms"),
    ]
    return _block(
        _table(("Role", "Characteristic"), [("Movement and release", okin_profiles.HILDING_ANDERS_WRITE_UUID)]),
        _table(("Control", "Gateway frame"), rows),
        _table(("Operation", "Timing"), timing),
    )


def render_harlequin_receivers() -> str:
    return _block(_table(
        ("Receiver", "App model ID", "Bluetooth name starts with", "Manufacturer ID", "Selector in manufacturer value"),
        [
            (p.label, str(p.model), f"`{p.name_prefix}`", f"`0x{harlequin.MANUFACTURER_ID:02x}`",
             f"7 or more bytes, byte 7 is `{p.selector:02x}`" if p.sleep
             else f"5 or 6 bytes, byte 5 is `{p.selector:02x}`")
            for p in harlequin.PROFILES.values()
        ],
    ))


def render_harlequin_controls() -> str:
    profiles = tuple(harlequin.PROFILES[key] for key in ("okin24", "xiaobao", "okin24_split", "xiaobao_split"))

    def row(
        label: str, frame: Callable[[harlequin.HarlequinProfile], bytes | None],
    ) -> tuple[str, ...]:
        return (label, *(_hex(data) if (data := frame(profile)) else "Unavailable" for profile in profiles))

    rows = [
        row(label, lambda p, word=word: p.position(word, 2))
        for label, word in zip(("Head up", "Head down", "Foot up", "Foot down"),
                               harlequin.DIRECTIONS.values(), strict=True)
    ]
    rows.extend((row("Direction release", lambda p: p.position(0, 2)),
                 row("Stop", lambda p: p.stop(2))))
    rows.extend(row(label, lambda p, key=key: p.recall(key, 2)) for label, key in zip(
        ("Flat", "Zero gravity", "Reading", "TV", "Anti-snore", "Memory 1", "Memory 2"),
        harlequin.PRESETS, strict=True,
    ))
    rows.extend((
        row("Stretch", lambda p: p.stretch(2)),
        row("Toggle massage", lambda p: None if p.sleep else p.massage("toggle", 2)),
        row("Turn massage on", lambda p: p.massage("on", 2) if p.sleep else None),
        row("Turn massage off", lambda p: p.massage("off", 2) if p.sleep else None),
        row("Cycle massage intensity", lambda p: p.massage("intensity", 2) if p.split_sleep else None),
        *(row(f"Cycle massage {key}", lambda p, key=key: p.massage(key, 2)) for key in ("timer", "mode")),
        *(row(f"Cycle massage {key}", lambda p, key=key: None if p.split_sleep else p.massage(key, 2))
          for key in ("head", "foot")),
        *(row(f"Save {key.replace('_', ' ')}", lambda p, key=key: p.save(key, 2) if p.sleep else None)
          for key in harlequin.SAVE_SELECTORS),
        row("Set alarm example (daily at 06:45, Memory 1)", lambda p: p.alarm_setup(6, 45, 0xFF, 5, True, 2)),
        row("Disable alarm", lambda p: p.alarm_close(2)),
    ))
    return _block(_table((
        "Control", "Okin 24", "XiaoBao and XiaoBao Single (massage steps from off)",
        "Okin 24 Split, right", "XiaoBao Split, right",
    ), rows))


def render_harlequin_timing() -> str:
    refresh = f"Immediate, then every {harlequin.REFRESH_MS} ms until release"
    return _block(_table(("Control", "Okin 24 and Okin 24 Split", "XiaoBao receivers"), [
        ("Held direction", refresh, refresh),
        ("Recall", f"{refresh}, up to {harlequin.PRESET_HOLD_LIMIT_MS / 1000:g} seconds", "One write"),
        ("Stretch", refresh, "One write"),
    ]))


def render_morpheus() -> str:
    example_time = datetime(2026, 12, 1, 7, 8, 9)
    return _block(
        _table(("Role", "UUID", "Mode"), (
            ("Service", f"`{NORDIC_UART_SERVICE_UUID}`", "exact UUID"),
            ("Write", f"`{NORDIC_UART_WRITE_CHAR_UUID}`", "without response"),
            ("Status", f"`{NORDIC_UART_READ_CHAR_UUID}`", "notify or indicate"),
        )),
        _table(("Control", "Bytes"), (
            *((action, _hex(morpheus.control_frame(action))) for action in morpheus.CONTROLS),
            ("Release", _hex(morpheus.STOP)),
            ("Query massage", _hex(morpheus.MASSAGE_QUERY)),
            ("Query alarm", _hex(morpheus.ALARM_QUERY)),
            ("Clock (2026-12-01 07:08:09)", _hex(morpheus.clock_frame(example_time))),
            ("Alarm (Monday to Friday, 07:30, Zero gravity)", _hex(
                morpheus.alarm_frame(
                    morpheus.alarm_repeat((0, 1, 2, 3, 4)), "zero_g", 7, 30,
                    enabled=True, now=example_time,
                )
            )),
        )),
        _table(("Gesture", "App timing"), (
            ("Positions page press", f"Immediate, refresh every {morpheus.REFRESH_MS} ms"),
            ("Positions page release", f"Send STOP after {morpheus.RELEASE_MS} ms"),
            ("Memory hold", f"Show confirmation {morpheus.MEMORY_TOAST_MS} ms after the timer starts"),
            ("Massage key", "One write, then queries after "
             + ", ".join(map(str, morpheus.MASSAGE_QUERY_OFFSETS_MS)) + " ms"),
            ("Connect", f"Clock immediately, massage query after {morpheus.STARTUP_MASSAGE_QUERY_MS} ms"),
        )),
        _table(("Status", "Headers"), (
            ("Massage", _hex(morpheus.MASSAGE_HEADER)),
            ("Alarm", ", ".join(_hex(header) for header in morpheus.ALARM_HEADERS)),
        )),
        _table(("Alarm wake action", "Code"), (
            (f"`{action}`", str(code)) for action, code in morpheus.WAKE_CODES.items()
        )),
    )


def render_flex_remote() -> str:
    app = flex_remote
    controls = {
        **app.MOVEMENT,
        "overlapping_back_and_legs_up": app.MOVEMENT["back_up"] | app.MOVEMENT["legs_up"],
        **app.ACCESSORIES,
        "release": 0,
    }
    return _block(
        _table(("Service", "Characteristic", "Role"), [
            (f"`{app.KEY_SERVICE}`", f"`{app.KEY_WRITE}`", "Held key and zero release"),
            ("Key service", f"`{app.KEY_NOTIFY}`", "Key indicators and status"),
            ("Key service", f"`{app.K1_MARKER}`", "K1 selector by presence"),
            (f"`{app.CSS_SERVICE}`", f"`{app.CSS_NOTIFY}`", "Optional Range notification"),
            ("CSS service", f"`{app.CSS_WRITE}`", f"Range request {_hex(app.CSS_RANGE_REQUEST)}"),
        ]),
        _table(("Control", "K0", "K1"), [
            (key.replace("_", " ").capitalize(),
             _hex(app.key_frame(mask, k1=False)), _hex(app.key_frame(mask, k1=True)))
            for key, mask in controls.items()
        ]),
        _table(("Phase", "Timing"), [
            ("Pressed", f"Immediate key write and immediate first refresh, then every {app.REFRESH_MS} ms"),
            ("Released", f"Immediate zero and {app.RELEASE_TICKS} timer ticks"),
            ("Released before first refresh", f"Immediate zero and {app.RELEASE_TICKS + 1} timer ticks"),
        ]),
    )


def render_okin_smart_remote() -> str:
    from collections import defaultdict

    p = okin_remote_bts
    layouts = defaultdict(list)
    for item, layout in p.LAYOUTS.items():
        layouts[layout].append(item)

    def features(layout: okin_remote_bts.Layout) -> str:
        names = [label for field, label in (
            ("combined", "combined movement"), ("flat", "flat"), ("save", "save key"),
            ("massage", "massage"), ("light", "light"), ("sync", "sync"),
            ("outlet", "outlet"), ("lock", "lock"),
        ) if getattr(layout, field)]
        if layout.slots:
            names.append(f"{layout.slots} memory {'slot' if layout.slots == 1 else 'slots'}")
        return ", ".join(names)

    # The seating labels share the two auxiliary motor words.
    directions = [
        (f"{axis} {direction}", mask)
        for axis, pair in p.MOTORS.items() if axis not in ("neck", "rise")
        for direction, mask in zip(("up", "down"), pair, strict=True)
    ]
    actions = (
        *directions, *p.PRESETS.items(), ("Save memory", p.SAVE_MEMORY),
        *p.MASSAGE.items(), *p.ACCESSORIES.items(), ("Neutral", 0),
    )
    return _block(
        _table(("Role", "Service", "Characteristic"), (
            ("Key write", okin_codec.SERVICE_UUID, okin_codec.WRITE_UUID),
            ("LED notifications", okin_codec.SERVICE_UUID, okin_codec.STATUS_UUID),
            ("Compact format marker", okin_codec.SERVICE_UUID, okin_codec.REVISION_SELECTOR_UUID),
            ("CSS notifications", p.CSS_SERVICE, okin_codec.SETTINGS_NOTIFY_UUID),
            (f"CSS startup {_hex(okin_codec.SETTINGS_INIT)} and CSS rename", p.CSS_SERVICE, okin_codec.SETTINGS_WRITE_UUID),
            ("Plain-name write", p.NAME_SERVICE, p.NAME_WRITE),
        )),
        _table(("Control", "Legacy", "Compact"), (
            (label.replace("_", " ").capitalize(), _hex(okin_codec.gateway_frame(mask)), _hex(okin_codec.frame(mask)))
            for label, mask in actions
        )),
        _table(("Handset items", "Motors", "Other controls"), (
            (", ".join(items), ", ".join(layout.axes), features(layout))
            for layout, items in layouts.items()
        )),
        _table(("Operation", "Timing"), (
            ("Held key", f"Immediate change and first refresh, then every {p.REFRESH_MS} ms"),
            ("Release", f"Immediate zero, then {p.RELEASE_TICKS} zero ticks ({p.RELEASE_TICKS + 1} before the first refresh)"),
        )),
    )


BLOCKS: list[Block] = [
    (GUIDE, "dandy-home-controls", render_dandy_home),
    (GUIDE, "calma-controls", render_calma),
    (GUIDE, "calma-alternate-controls", render_calma_alternate),
    (GUIDE, "hastens-controls", render_hastens),
    (GUIDE, "dewert-smart-remote-controls", render_dewert_smart_remote),
    (GUIDE, "hilding-anders-controls", render_hilding_anders),
    (GUIDE, "flex-remote-controls", render_flex_remote),
    (GUIDE, "swissflex-controls", render_swissflex),
    (GUIDE, "okin-smart-remote-controls", render_okin_smart_remote),
    (GUIDE, "vispring-controls", render_vispring),
    (GUIDE, "rummel-remote-controls", render_rummel_remote),
    (GUIDE, "bicoflex-controls", render_bicoflex),
    (GUIDE, "ruf-betten-motor-controls", render_ruf_betten_motor),
    (GUIDE, "froli-remote-controls", lambda: render_legacy_remote("froli_remote")),
    (GUIDE, "roewa-legacy-controls", lambda: render_legacy_remote("roewa_legacy")),
    (GUIDE, "easy-rest-controls", render_easy_rest),
    (GUIDE, "harlequin-receivers", render_harlequin_receivers),
    (GUIDE, "harlequin-controls", render_harlequin_controls),
    (GUIDE, "harlequin-timing", render_harlequin_timing),
    (GUIDE, "roewa-controls", render_roewa),
    (GUIDE, "leva-routes", render_leva_routes),
    (GUIDE, "leva-controls", render_leva_controls),
    (GUIDE, "leva-commands", render_leva_commands),
    (GUIDE, "leva-timing", render_leva_timing),
    (GUIDE, "ultramatic-controls", render_ultramatic),
    (GUIDE, "morpheus-wire-reference", render_morpheus),
    (GUIDE, "mattresspoint-controls", render_mattresspoint),
    (GUIDE, "sleeptime-controls", render_sleeptime),
    (GUIDE, "sleeptone-controls", render_sleeptone),
    (GUIDE, "rize-home", render_rize_home),
    (GUIDE, "superior-sleep", render_superior_sleep),
    (GUIDE, "okin-motionbed", render_okin_motionbed),
    (GUIDE, "customatic-demo-controls", render_customatic_demo_controls),
    (GUIDE, "rize-remedy-ii-controls", render_rize_remedy_ii_controls),
    (GUIDE, "apex-controls", render_apex),
    (GUIDE, "ormatek-smartbed-controls", render_ormatek_smartbed),
    (GUIDE, "ormatek-smartbed-timing", render_ormatek_timing),
    (GUIDE, "n32-session", render_n32_session),
    (GUIDE, "shuda-controls", render_shuda_controls),
    (GUIDE, "minamoto-controls", render_minamoto),
    (GUIDE, "simmons-blue", render_simmons_blue),
    (GUIDE, "adjustable-bed-commands", render_adjustable_bed),
    (GUIDE, "adjustable-lumbar-commands", render_adjustable_lumbar),
    (GUIDE, "resident-session", render_resident_session),
    (GUIDE, "okin-nframe-jobs-settings", render_jobs_settings),
    (GUIDE, "okin-nframe-profiles", render_okin_nframe_profiles),
    (GUIDE, "okin-nframe-transports", render_okin_nframe_transports),
    (GUIDE, "okin-nframe-keys", render_okin_nframe_keys),
    (GUIDE, "okin-nframe-okimat", render_okin_nframe_okimat),
]


def render_meisemobell() -> str:
    from custom_components.adjustable_bed.profiles import meisemobell as p
    rows = []
    for route in p.PROFILES:
        t = p.TRANSPORTS[route]
        rows.append((route, t.service, t.write, t.notify_service, t.notify, "without response"))
    transport = _table(("Route", "Write service", "Write", "Notify service", "Notify", "Mode"), rows)
    controls = _table(("Control", *p.PROFILES), [
        (action, *(_hex(p.control(route, action)) for route in p.PROFILES))
        for action in next(iter(p.PROFILES.values())).keys
    ])
    settings = _table(("Operation", *p.PROFILES), [
        ("Query alarms", *(" then ".join(_hex(f) for f in p.queries(route)) for route in p.PROFILES)),
        ("Clock (2026-11-27 06:30:00 local)", *(_hex(p.clock(route, datetime(2026,11,27,6,30))) for route in p.PROFILES)),
        ("Disable both alarms", _hex(p.alarm_pair(p.Alarm(),p.Alarm())), " then ".join(_hex(p.alarm_slot(slot,p.Alarm())) for slot in (1,2))),
        ("Alarm 1 (Mon 06:30, memory 1)", _hex(p.alarm_pair(p.Alarm(6,30,130,17,True),p.Alarm())), _hex(p.alarm_slot(1,p.Alarm(6,30,130,5,True)))),
    ])
    modes = _table(("Wake action", *p.PROFILES), [
        (action, *(str(p.ALARM_TYPES[route][index]) for route in p.PROFILES))
        for index, action in enumerate(p.WAKE_ACTIONS)
    ])
    timing = _table(("Behavior", "Timing"), [
        ("Held control", f"Immediate, refresh every {p.REFRESH_MS} ms"),
        ("Release / cancel", f"STOP immediately and {p.STOP_MS} ms later"),
        ("Save memory", f"Same memory frame held for {p.SAVE_MS} ms, then release"),
        ("Reset memories", f"{p.RESET_COPIES} copies every {p.RESET_MS} ms; ends refresh without terminal STOP"),
    ])
    return _block(transport, controls, settings, modes, timing)


BLOCKS.append((GUIDE, "meisemobell", render_meisemobell))
