"""Every Keeson profile's frozen frames pass through the shared codec byte for byte."""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any, cast

import pytest

from custom_components.adjustable_bed.beds import (
    coolbase,
    innova,
    ore_comfort_bed,
    rondure,
)
from custom_components.adjustable_bed.beds.adjustamattress import protocol as adjustamattress
from custom_components.adjustable_bed.beds.glideaway_motion import controller as glideaway_motion
from custom_components.adjustable_bed.beds.keeson import okin_apps as keeson_okin_apps
from custom_components.adjustable_bed.beds.keeson.layout_app import AppController
from custom_components.adjustable_bed.beds.keeson.members_mark import (
    SELECTIONS,
    MembersMarkController,
)
from custom_components.adjustable_bed.beds.malouf import controller as malouf
from custom_components.adjustable_bed.beds.sleepys import controller as sleepys
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.codec import okin_nframe
from custom_components.adjustable_bed.const import (
    BED_TYPE_KEESON,
    KEESON_VARIANTS,
    PURPLE_SMART_BASE_CHOICES,
    VARIANT_AUTO,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.profiles import keeson as profiles
from custom_components.adjustable_bed.profiles.keeson import KeesonCommands as K
from custom_components.adjustable_bed.profiles.keeson import KeesonProfile
from custom_components.adjustable_bed.profiles.keeson import SinoCommands as S
from scripts import wire_store
from tests.keeson_vectors import ERGOMOTION_4_P1_SIDE_VECTORS, FROZEN_FRAMES
from tests.test_controller_contract import _FactoryCoordinator, _make_connected_client

# Controllers that keep their own key tables; only the frame is profile data.
E6_CONTROLLERS = frozenset(
    {
        *(f"betterliving2_p{wire}_{layout}" for wire in (1, 2, 3) for layout in (2, 3)),
        "jalon_13", "jalon_15", "jalon_24", "yamada_p1", "yamada_p2",
        "glideaway_motion",
        "jalon_bed",
        "ortho_falcon",
        "ortho_falcon_102",
        "ortho_titan",
        "ortho_titan_10",
        "malouf_legacy_okin",
        "sleepys_box15",
        "scott_living",
        "adjustamattress",
        "adjustamattress_p2",
        "rondure",
        "coolbase",
        "bf",
        "cherish",
        "okimattmotion",
        "comfort_enhancements",
        "comfortbase",
    }
)
# Their full command plans are captured by the wire snapshot.
_SNAPSHOT_CENSUS = {
    "bf": "bf_cherish",
    "cherish": "bf_cherish",
    "comfort_enhancements": "comfort_enhancements",
    "ortho_falcon": "ortho_falcon",
    "ortho_falcon_102": "ortho_falcon",
    "ortho_titan": "ortho_falcon",
    "ortho_titan_10": "ortho_falcon",
}
APP_REPORTED = frozenset(
    {
        *E6_CONTROLLERS,
        "adjustable_lite",
        "adjustable_lite_ksbt03c",
        *PURPLE_SMART_BASE_CHOICES,
        "ergomotion_sync_mancini",
        "ergomotion_sync_rio_6",
        "mmkdt",
        "restonic_a",
        "restonic_b",
        "innova",
        "simon_li",
        "okin_seating",
        "heal_every_night",
        *(app for app in ore_comfort_bed.ORE_COMFORT_BED_APPS),
    }
)
_MOTORS = {
    "head": (K.MOTOR_HEAD_UP, K.MOTOR_HEAD_DOWN),
    "feet": (K.MOTOR_FEET_UP, K.MOTOR_FEET_DOWN),
}
_STEP_MASSAGE = (K.MASSAGE_HEAD_UP, K.MASSAGE_HEAD_DOWN, K.MASSAGE_FOOT_UP, K.MASSAGE_FOOT_DOWN)


def _decode(data: bytes) -> bytes:
    """Re-encode a literal from its fields through the codec."""
    if data[:3] in (b"\xe5\xfe\x16", b"\xe6\xfe\x16"):
        side = data[7] if len(data) == 9 else None
        return codec.frame(int.from_bytes(data[3:7], "big"), header=data[0], order="big", side=side)
    if data in (
        codec.STATUS_QUERY,
        codec.ALARM_DISMISS,
        codec.ALARM_QUERY,
    ):
        return data
    if data[:3] == b"\xe1\x80\x03":
        return codec.checked(data[:-1])
    if len(data) == 2 and data[0] == 0:
        return okin_nframe.request(data[1])
    if len(data) == 9 and data[:2] in (b"\x07\x04", b"\x07\x05", b"\x07\x06"):
        return okin_nframe.record(data[1], data[2:])
    if data[:2] == b"\xef\x02":
        return codec.rename(data[2:17].rstrip(b"\x00"))
    if data[0] in (0xE2, 0xEA, 0xEB) and data[1:3] == b"\xfe\x16":
        return codec.checked(data[:-1])  # App clock and alarm fields; see each controller.
    if data[:3] == b"\xe5\xfe\x17":
        pulses = int.from_bytes(data[3:5], "little"), int.from_bytes(data[5:7], "little")
        return codec.position_target(*pulses)
    if data[:2] == b"\xed\x80":
        return codec.alarm_table(data[2], data[3:15])
    if data[:3] == b"\xed\x80\x03":
        return codec.alarm_table(data[2], data[3:15])
    if data[:3] == b"\xe7\x80\x01":
        return codec.clock_fields(data[3:9])
    if data[:1] == b"{":
        return data  # JSON text: covered by the census, which builds it through the codec.
    if data[:2] == b"\x07\xd0":
        return codec.custom_massage(999 if data[6] == 0x10 else data[8])
    if data[:2] == b"\x09\x0a":
        return codec.rgb((data[7], data[8], data[9]))
    if data[:2] == b"\x0a\x02":
        return codec.rgb((255 - data[9], 255 - data[10], 255 - data[11]), inverted=True)
    if len(data) == 6:
        carrier = "p2"
    elif data[0] == 0x05:
        carrier = "p2_side"
    else:
        carrier = "p2_checked" if data[6] == codec.checksum(data[:6]) else "p2_padded"
    return codec.p2(int.from_bytes(data[2:6], "big"), cast(codec.Carrier, carrier))


def _keeson_census(profile: KeesonProfile, *, exposed: bool) -> set[bytes]:
    """Frames ``KeesonController`` can send for a profile; ``exposed`` keeps entity-reachable ones."""
    words: set[int] = set()
    motors = dict(_MOTORS)
    if profile.tilt or not exposed:
        motors["tilt"] = (K.MOTOR_TILT_UP, K.MOTOR_TILT_DOWN)
    if profile.lumbar or not exposed:
        motors["lumbar"] = (K.MOTOR_LUMBAR_UP, K.MOTOR_LUMBAR_DOWN)
    motion = {word for pair in motors.values() for word in pair}
    motion |= {word for word, held in profile.held_controls.values() if held}
    words |= {
        word
        for preset, word in profile.presets.items()
        if not (exposed and preset in profile.unlisted_presets)
    }
    words |= set(profile.memory.values())
    if profile.memory_save is not None:
        words |= set(profile.memory_save.words.values())
    words |= {word for word, _held in profile.held_controls.values()}
    if profile.lights == "toggle" and (profile.lights_listed or not exposed):
        words.add(K.TOGGLE_SAFETY_LIGHTS)
    elif profile.lights == "discrete":
        words |= {S.LIGHT_ON, S.LIGHT_OFF}
    if profile.massage == "absolute":
        words |= {S.MASSAGE_HEAD_INTENSITY_BASE + level for level in range(11)}
        words |= {S.MASSAGE_FOOT_INTENSITY_BASE + level for level in range(11)}
        words |= {S.MASSAGE_HEAD_WAVE_BASE + pattern for pattern in range(1, 11)}
    elif profile.massage == "zone_keys" and exposed:
        words |= {K.MASSAGE_STEP, K.MASSAGE_HEAD_UP, K.MASSAGE_FOOT_UP, K.MASSAGE_TIMER_STEP}
    elif profile.massage == "zone_keys_only" and exposed:
        words |= {K.MASSAGE_HEAD_UP, K.MASSAGE_FOOT_UP, K.MASSAGE_TIMER_STEP}
    elif profile.massage == "zone_steps" or not exposed or profile.massage == "step":
        words |= {*_STEP_MASSAGE, K.MASSAGE_TIMER_STEP}
        if profile.massage != "zone_steps" or not exposed:
            words.add(K.MASSAGE_STEP)
    if profile.massage_off is not None:
        words.add(profile.massage_off)
    if profile.wave_controls:
        words |= {
            K.MASSAGE_WAVE_STEP,
            K.MASSAGE_WAVE_PREVIOUS,
            K.MASSAGE_INTENSITY_1,
            K.MASSAGE_INTENSITY_2,
            K.MASSAGE_INTENSITY_3,
        }
    frames = {profiles.encode(profile, word, "Bed") for word in words}
    if profile.carrier == "json":
        frames |= {
            codec.json_command(word, "Bed", ctrm=ctrm, km=3, keykt=1)
            for word in motion
            for ctrm in (0, 1)
        }
    else:
        frames |= {profiles.encode(profile, word) for word in motion}
    frames |= {
        step if isinstance(step, bytes) else profiles.encode(profile, step, "Bed")
        for _wait, step in profile.release.steps
    }
    if profile.status_poll_ms:
        frames.add(codec.STATUS_QUERY)
    if profile.single_side:
        # Every K1 word is also sent to one half.
        frames |= {
            profiles.encode(profile, int.from_bytes(frame[3:7], profile.order), side=side)
            for frame in frames
            for side in codec.SIDE_SELECTORS
        }
    return frames


def _words_named(controller: type, table: type) -> set[int]:
    """Words of ``table`` that ``controller``'s source refers to."""
    names = set(re.findall(rf"{table.__name__}\.([A-Z0-9_]+)", inspect.getsource(controller)))
    return {getattr(table, name) for name in names}


def _snapshot_frames(bed_type: str) -> set[bytes]:
    """K1 key frames the wire snapshot captures for every route of a bed type."""
    scenarios = wire_store.load(family=_SNAPSHOT_CENSUS[bed_type])["scenarios"]
    return {
        bytes.fromhex(write[3])
        for entry in scenarios.values()
        if entry.get("info", {}).get("bed_type") == bed_type
        for command in entry.get("commands", {}).values()
        for write in command.get("writes", ())
        if isinstance(write[3], str) and write[3][2:6] == "fe16" and write[3][:2] in ("e5", "e6")
    }


def _e6_census(key: str) -> set[bytes]:
    """Key frames the controllers that keep their own tables send."""
    profile = profiles.PROFILES[key]
    words = {codec.RELEASE}
    if key.startswith("betterliving2_"):
        from custom_components.adjustable_bed.profiles import betterliving2 as app

        wire = key.split("_")[1].upper()
        rows = json.loads((Path(__file__).parent / "fixtures/betterliving2/vectors.json").read_text())
        return {app.command(wire, row["inputs"]["opcode"]) for row in rows
                if row["protocol"] == wire and row["kind"] == "command"}
    if key in ("yamada_p1", "yamada_p2"):
        from custom_components.adjustable_bed.profiles import yamada as app

        return {profiles.encode(profile, word) for word in app.WORDS.values()}
    if key == "comfortbase":
        from custom_components.adjustable_bed.profiles import comfortbase as app

        words |= {word for _label, up, down in app.AXES.values() for word in (up, down)}
        words |= {*app.PRESETS.values(), *app.MEMORY.values(), *app.MASSAGE.values(), app.LIGHT_TOGGLE}
        return {profiles.encode(profile, word) for word in words}
    if key == "jalon_bed":
        from custom_components.adjustable_bed.profiles import jalon_bed as app
        words |= {word for pair in app.MOTORS.values() for word in pair}
        words |= {*app.HELD.values(), *app.MASSAGE.values(), app.LIGHT}
        return {profiles.encode(profile, word) for word in words}
    if key == "glideaway_motion":
        gm = glideaway_motion
        words |= {word for pair in gm.AXES.values() for word in pair}
        words |= {*gm.PRESETS.values(), *gm.MASSAGE.values(), gm.LIGHT}
        return {profiles.encode(profile, word) for word in words} | {codec.ALARM_QUERY}
    if key == "malouf_legacy_okin":
        words |= _words_named(malouf.MaloufLegacyOkinController, malouf.MaloufCommands)
    elif key == "sleepys_box15":
        b15 = sleepys.SleepysBox15Commands
        motors = ("HEAD_UP", "HEAD_DOWN", "FOOT_UP", "FOOT_DOWN", "LUMBAR_UP", "LUMBAR_DOWN")
        words |= {getattr(b15, name) for name in motors}
        words |= {b15.FLAT_BYTE4 << 8 | b15.FLAT_BYTE6 << 24}
        words |= {b15.ZERO_G_BYTE4 << 8 | b15.ZERO_G_BYTE6 << 24}
    elif key == "scott_living":
        from custom_components.adjustable_bed.profiles import scott_living as app

        return {codec.frame(action.mask, header=0xE6, side=1)
                for layout in app.LAYOUTS for action in app.profile(layout).actions}
    elif key == "rondure":
        words |= _words_named(rondure.RondureController, rondure.RondureCommands)
        sides = {
            codec.frame(word, header=0xE6, side=selector)
            for word in words
            for selector in profile.split_sides.values()
        }
        return {profiles.encode(profile, word) for word in words} | sides
    elif key == "coolbase":
        words |= _words_named(coolbase.CoolBaseController, coolbase.CoolBaseCommands)
    elif key in _SNAPSHOT_CENSUS:
        return _snapshot_frames(key)
    else:
        model = "P1" if key == "adjustamattress" else "P2"
        am = adjustamattress
        actions = (*am.MOVEMENT, *am.PRESETS, *am.CYCLIC, *am.TIMERS, *am.DEDICATED)
        frames = {am.frame(model, action) for action in (*actions, "queryMassage")}
        return {frame for frame in frames if frame and frame[0] in (0xE5, 0xE6)}
    return {profiles.encode(profile, word) for word in words}


def _app_census(profile: KeesonProfile) -> set[bytes]:
    """Frames the INNOVA, Okin and ORE app controllers send from their key tables."""
    if profile.key in E6_CONTROLLERS:
        return _e6_census(profile.key)
    words = {codec.RELEASE}
    if profile is profiles.INNOVA:
        words |= {*innova._COMMON_HELD.values()}
        words |= {word for layout in innova._LAYOUT_HELD.values() for word in layout.values()}
        words |= {*profile.presets.values(), K.TOGGLE_LIGHTS, *_STEP_MASSAGE}
        words |= {
            innova.COMBINED_UP,
            innova.COMBINED_DOWN,
            innova.MASSAGE_LEVEL,
            innova.MASSAGE_TIMER,
        }
        renames = {innova.innova_rename_frame(name) for name in ("A", "BED")}
        return {profiles.encode(profile, word) for word in words} | renames
    if profile.key in ("simon_li", "okin_seating"):
        table = (
            keeson_okin_apps.SIMON_KEYS
            if profile is profiles.SIMON_LI
            else keeson_okin_apps.SEATING_KEYS
        )
        words |= set(table.values())
    elif profile is profiles.HEAL_EVERY_NIGHT:
        apps = keeson_okin_apps
        words |= {*apps.HEAL_MOVEMENT_KEYS, apps.HEAL_PRESET_STOP, *apps.HEAL_PRESETS.values()}
        words |= {*apps.HEAL_MEMORY_SAVE.values(), apps.HEAL_TIMER}
        words |= {apps.HEAL_LIGHT_ON, apps.HEAL_LIGHT_OFF}
        words |= {apps.HEAL_HEAD_MASSAGE + level for level in range(apps.HEAL_ZONE_MAX + 1)}
        words |= {apps.HEAL_FOOT_MASSAGE + level for level in range(apps.HEAL_ZONE_MAX + 1)}
        words |= {apps.HEAL_WAVE + level - 1 for level in range(1, apps.HEAL_WAVE_MAX + 1)}
    elif profile.key == "comfortfurniture":
        from custom_components.adjustable_bed.profiles.comfortfurniture import PROFILE

        words |= PROFILE.words
    else:
        ore = ore_comfort_bed
        words |= {
            word
            for axes in ore.LAYOUTS.values()
            for _k, _t, up, down in axes
            for word in (up, down)
        }
        words |= {ore.RECALL_ZERO_G, ore.RECALL_FLAT, *ore.RECALL_MEMORY.values()}
        words |= {ore.SAVE_ZERO_G, ore.SAVE_FLAT, *ore.SAVE_MEMORY.values()}
        words |= {ore.LIGHT_ON, ore.LIGHT_OFF, *ore.MASSAGE_TIMER.values()}
        words |= {
            base + level
            for base in ore.MASSAGE_BASE.values()
            for level in range(ore.MASSAGE_LEVEL_MAX + 1)
        }
    return {profiles.encode(profile, word) for word in words}


def _keeson_layout_app_census(app: str) -> set[bytes]:
    """Fixed frames the Keeson layout app controller sends for every layout and Q-Plus side."""
    frames: set[bytes] = set()
    for layout in profiles.APP_LAYOUTS[app]:
        profile = profiles.app_profile(app, layout)
        sides = ("both", "side_a", "side_b") if app == "qplus_app" else ("both",)
        controllers = (
            (MembersMarkController(cast(Any, object()), profile, side=side) for side in SELECTIONS.values())
            if app == "members_mark"
            else (AppController(cast(Any, object()), profile, side=side) for side in sides)
        )
        for controller in controllers:
            words = (codec.RELEASE, *(action.mask for action in profile.actions))
            frames |= {controller._frame(word) for word in words}
        if profile.p2_keys is not None:
            frames.add(codec.STATUS_QUERY)
        if profile.shutdown_count:
            frames.add(codec.ALARM_DISMISS)
    return frames


def test_every_profile_has_vectors() -> None:
    assert set(FROZEN_FRAMES) == {
        *profiles.PROFILES,
        *profiles.APP_LAYOUTS,
        profiles.ERGOMOTION_4,
    }


def test_ergomotion_4_vectors_are_its_report_fixture() -> None:
    """Every frame the report's command traces spell; tests/test_ergomotion4.py replays them."""
    fixtures = Path(__file__).parent / "fixtures" / "ergomotion4"
    traced = {
        step[1]
        for case in json.loads((fixtures / "commands.json").read_text())
        for phase in ("press", "release")
        for step in case[phase]
        if step[0] == "write"
    }
    assert traced <= FROZEN_FRAMES[profiles.ERGOMOTION_4]


@pytest.mark.parametrize(
    ("profile", "literal"),
    [(profile, literal) for profile, frames in FROZEN_FRAMES.items() for literal in sorted(frames)],
)
def test_frozen_frame_round_trips_through_codec(profile: str, literal: str) -> None:
    data = bytes.fromhex(literal)
    assert _decode(data) == data


@pytest.mark.parametrize("key", sorted(profiles.PROFILES))
def test_profile_sends_only_frozen_frames(key: str) -> None:
    profile = profiles.PROFILES[key]
    frozen = {bytes.fromhex(literal) for literal in FROZEN_FRAMES[key]}
    if key == "jd_jingzao":
        stretch = profiles.encode(profile, profiles.JD_JINGZAO_STRETCH)
        assert _keeson_census(profile, exposed=True) | {stretch} == frozen
        return
    if key == "okimattmotion":
        from tests.test_okimattmotion import profile_frames

        assert profile_frames() == frozen
        return
    if key in ("jalon_13", "jalon_15", "jalon_24"):
        from custom_components.adjustable_bed.profiles.jalon import COMMANDS
        assert {profiles.encode(profile, word).hex() for word in COMMANDS.values()} == FROZEN_FRAMES[key]
        return
    if key == profiles.SIALIY.key:
        assert _app_census(profile) == frozen
        return
    if key == profiles.CHEERS_REMOTE.key:
        from custom_components.adjustable_bed.profiles import cheers_remote

        ore = ore_comfort_bed
        shared = {word for *_names, up, down in ore.LAYOUTS[2] for word in (up, down)} | {
            codec.RELEASE, ore.RECALL_ZERO_G, ore.RECALL_FLAT, *ore.RECALL_MEMORY.values(),
            *ore.SAVE_MEMORY.values(), ore.LIGHT_ON, ore.LIGHT_OFF, *ore.MASSAGE_TIMER.values(),
            *(base + level for base in ore.MASSAGE_BASE.values() for level in range(4)),
        }
        own = {cheers_remote.PRESET_STOP, cheers_remote.RESET_MEMORY}
        assert {profiles.encode(profile, word) for word in shared | own} == frozen
        return
    if key in APP_REPORTED:
        app_controller = key in ("innova", "simon_li", "okin_seating", "heal_every_night")
        app_controller |= key in E6_CONTROLLERS
        app_controller |= key in ore_comfort_bed.ORE_COMFORT_BED_APPS
        census = _app_census(profile) if app_controller else _keeson_census(profile, exposed=True)
        assert {frame.hex() for frame in census - frozen} == set()
    else:
        # Without a report, the pre-v5 controller's frames are the complete vector set.
        assert {f.hex() for f in _keeson_census(profile, exposed=False) ^ frozen} == set()


@pytest.mark.parametrize("app", sorted(profiles.APP_LAYOUTS))
def test_keeson_layout_app_sends_only_frozen_frames(app: str) -> None:
    frozen = {bytes.fromhex(literal) for literal in FROZEN_FRAMES[app]}
    assert {frame.hex() for frame in _keeson_layout_app_census(app) - frozen} == set()


def test_k1_frame_layout() -> None:
    assert codec.frame(0x12345678).hex() == "e5fe1678563412f2"
    assert codec.frame(0x12345678, order="big").hex() == "e5fe1612345678f2"
    assert codec.frame(0, header=0xE6, side=0).hex() == "e6fe16000000000005"
    with pytest.raises(ValueError):
        codec.frame(1 << 32)
    with pytest.raises(ValueError):
        codec.frame(0, header=0xE7)


@pytest.mark.parametrize(
    ("records", "literal"),
    [
        # Glideaway Motion's cleared table and AdjustaMattress P1's default record.
        ("", "ed80030000000000000000000000008f"),
        ("00000013", "ed80030000001300000000000000007c"),
        # A Keeson layout app weekly table record.
        ("061e0413", "ed8003061e04130000000000000000" + "54"),
    ],
)
def test_alarm_table_layout(records: str, literal: str) -> None:
    frame = codec.alarm_table(codec.ALARM_WEEKLY, bytes.fromhex(records))
    assert frame.hex() == literal
    with pytest.raises(ValueError):
        codec.alarm_table(codec.ALARM_WEEKLY, bytes(13))


@pytest.mark.parametrize("key", ["base", "ergomotion"])
@pytest.mark.parametrize("side", list(ERGOMOTION_4_P1_SIDE_VECTORS))
def test_side_frames_match_the_ergomotion_4_report(key: str, side: codec.Side | None) -> None:
    word, literal = ERGOMOTION_4_P1_SIDE_VECTORS[side]
    assert profiles.encode(profiles.PROFILES[key], word, side=side).hex() == literal


def test_only_base_and_ergomotion_have_side_frames() -> None:
    assert {key for key, p in profiles.PROFILES.items() if p.single_side} == {"base", "ergomotion"}
    with pytest.raises(ValueError):
        profiles.encode(profiles.CB1322, 1, side="left")


@pytest.mark.parametrize("variant", sorted(KEESON_VARIANTS))
async def test_every_keeson_variant_route_is_a_profile_over_the_codec(variant: str) -> None:
    coordinator = _FactoryCoordinator()
    # Purple's explicit profiles advertise their layout offline and qualify the
    # writer on the real setup path in test_purple_smart_base.
    client = None if variant in PURPLE_SMART_BASE_CHOICES else _make_connected_client()
    controller = await create_controller(coordinator, BED_TYPE_KEESON, variant, client)
    profile = getattr(controller, "profile", None)
    assert isinstance(profile, KeesonProfile)
    assert profile.key in FROZEN_FRAMES
    if variant != VARIANT_AUTO:
        assert profile.key == variant


@pytest.mark.parametrize("row", [
    row for row in json.loads((Path(__file__).parent / "fixtures/kingkoil/vectors.json").read_text())
    if row["id"].startswith("V")
], ids=lambda row: "kingkoil-" + row["id"])
def test_kingkoil_frozen_literals_use_existing_p2_codec(row) -> None:
    """All 24 accepted instances, before using the shared carrier for a new app."""
    parameters = row["inputs"].get("parameters")
    encoded = (codec.p2(int.from_bytes(bytes(value & 255 for value in parameters), "big"))
               if parameters is not None else codec.STATUS_QUERY)
    assert encoded == bytes.fromhex(row["expected_bytes"])


def test_myisense_base_uses_unmodified_k1_frames() -> None:
    from custom_components.adjustable_bed.profiles.myisense import BASE, WORDS
    from tests.keeson_vectors import MYISENSE_FRAMES

    for word, literal in zip(WORDS.values(), MYISENSE_FRAMES, strict=True):
        assert profiles.encode(BASE, word) == codec.frame(word) == bytes.fromhex(literal)
