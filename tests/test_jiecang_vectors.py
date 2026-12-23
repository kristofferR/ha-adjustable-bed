"""Every Jiecang profile's frozen frames pass through the shared codec byte for byte."""

from __future__ import annotations

import pytest

from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles import jiecang as profiles
from tests.jiecang_vectors import FROZEN_FRAMES

PROFILES = {"legacy": profiles.LEGACY, **profiles.APP_PROFILES}


def _census(profile: profiles.JiecangProfile) -> set[str]:
    """Every fixed frame the profile can send through the codec."""
    frames = {release.hex() for _, release in profile.hold.releases + profile.bootstrap}
    if profile.recall.release is not None:
        frames.add(profile.recall.release.hex())
    for slot in range(1, profile.memory_slots + 1):
        for save in (False, True):
            frames.add(profiles.memory_command(profile, slot, save=save).hex())
    if profile is profiles.LEGACY:
        frames |= {
            codec.motion(axis, up).hex() for axis in ("back", "legs") for up in (True, False)
        }
        frames |= {profiles.preset_command(None, p).hex() for p in ("flat", "zero_g", "anti_snore")}
        frames |= {
            codec.massage(zone, level).hex() for zone in ("back", "legs") for level in range(11)
        }
        frames |= {
            codec.light_toggle().hex(),
            codec.massage_start().hex(),
            codec.massage_stop().hex(),
            codec.massage_mode().hex(),
        }
        return frames
    frames.add(profiles.light_toggle_command(profile).hex())
    presets = ("flat", "zero_g", "anti_snore")
    if profile is not profiles.COMFORT_MOTION:
        presets += ("yoga",)
        # The Dream apps' automatic (human-sensing) light toggle.
        frames.add(codec.AUTOMATIC_LIGHT_TOGGLE.hex())
    for layout, axes in profile.layouts.items():
        bilateral = profiles.is_bilateral(layout)
        for axis in axes:
            for up in (True, False):
                frames.add(profiles.motion_command(profile, layout, axis, up).hex())
        frames |= {profiles.preset_command(layout, preset).hex() for preset in presets}
        for zone in profiles.massage_zones(layout):
            for level in range(len(profile.massage_levels)):
                frames.add(profiles.massage_command(profile, layout, zone, level).hex())
        frames.add(codec.massage_stop(bilateral=bilateral).hex())
        frames.add(codec.massage_mode(bilateral=bilateral).hex())
    return frames


@pytest.mark.parametrize(
    ("profile", "literal"),
    [(profile, literal) for profile, frames in FROZEN_FRAMES.items() for literal in sorted(frames)],
)
def test_frozen_frame_round_trips_through_codec(profile, literal):
    data = bytes.fromhex(literal)
    opcode, length = data[2], data[3]
    assert codec.frame(opcode, data[4 : 4 + length]) == data


@pytest.mark.parametrize("key", sorted(PROFILES))
def test_profile_sends_only_frozen_frames(key):
    census = _census(PROFILES[key])
    assert census <= FROZEN_FRAMES[key]
    if key == "legacy":
        # Without a report, the pre-v5 controller's frames are the complete vector set.
        assert census == FROZEN_FRAMES[key]


def test_avanti_motion_vectors():
    """All 182 attempts, including notification descriptors and the separate name channels."""
    from datetime import datetime

    from tests.jiecang_vectors import AVANTI_VECTORS

    assert len(AVANTI_VECTORS) == 182
    presets = ("memory_1", "memory_2", "zero_g", "flat", "anti_snore", "yoga")
    minutes = (0, 1, 2, 3, 4, 5, 10, 15, 20, 25, 30)
    for row, args, literal in AVANTI_VECTORS:
        expected = bytes.fromhex(literal)
        if row.startswith("sub"):
            assert expected == b"\x01\x00"
        elif row in ("name1", "name3"):
            route, name = args
            raw = name.encode("ascii")
            assert (raw if route == 1 else codec.g3_name(raw)) == expected
        elif row == "sync":
            year, month, day, _, hour, minute, second = args
            assert codec.clock(datetime(year, month, day, hour, minute, second)) == expected
        elif row in ("toggle", "white", "time", "brightness", "rgb"):
            color, level, timer, power = args
            assert codec.rgb(*bytes.fromhex(color), level, minutes[timer] * 60, power) == expected
        elif len(args) == 7:
            enabled, days, hour, minute, position, first, second = args
            mask = tuple(day in days for day in range(1, 8))
            if first == 10:
                assert literal == "f1f15108010000070002010016e7"
                with pytest.raises(ValueError, match="back level"):
                    codec.alarm(enabled, mask, hour, minute, presets[position], first, second)
            else:
                assert codec.alarm(enabled, mask, hour, minute, presets[position], first, second) == expected
        else:
            assert args
            assert codec.frame(args[0], bytes(args[1:])) == expected


def test_vitapur_risepro_vectors():
    """The profile sends every frozen frame except the app's hidden combined button."""
    from datetime import datetime

    from tests.jiecang_vectors import VITAPUR_VECTORS as V

    profile = profiles.VITAPUR
    presets = {
        profiles.preset_command(layout, preset).hex()
        for layout in profile.layouts for preset in ("flat", "zero_g", "anti_snore", "yoga")
    }
    fixed = _census(profile) | presets | {
        frame.hex() for frame in (
            codec.SHORT_RELEASE, profiles.NEOMOTION_LIGHT_FALLBACK,
            profiles.VITAPUR_SLEEP, profiles.VITAPUR_WAKE_UP,
        )
    }
    fixed.discard(codec.light_toggle().hex())  # The census toggle is another app's.
    computed = {
        "LIGHT-1": codec.rgb(255, 255, 255, 100, 0, True),
        "LIGHT-2": codec.rgb(255, 0, 0, 50, 600, True),
        "LIGHT-3": codec.rgb(0, 0, 255, 0, 1800, False),
        "TIME-1": codec.clock(datetime(2026, 12, 22, 21, 5, 9)),
        "ALARM-1": codec.alarm_for_code(True, (False,) * 7, 7, 0, profile.wake_codes["zero_g"], 1, 1),
        "ALARM-2": codec.alarm_for_code(
            False, (True,) * 5 + (False,) * 2, 6, 30, profile.wake_codes["wake_up"], 0, 3,
        ),
        "ALARM-3": codec.alarm_for_code(True, (True,) * 7, 23, 59, profile.wake_codes["memory_1"], 3, 0),
        "NAME-1": codec.g3_name(b"Bed1"),
        "NAME-2": codec.g3_name(b"ABCDEFGHIJKLMNOP"),
        "NAME-3": b"Bed1",
    }
    for key, frame in computed.items():
        assert frame.hex() == V[key], key
    hidden = {V["OLD-05"], V["OLD-06"]}
    assert fixed == {frame for key, frame in V.items() if key not in computed} - hidden


def test_smart_bed_lea_vectors():
    """The profile sends every live frame of the app and none of its dead ones."""
    from tests.jiecang_vectors import LEA_DEAD_FRAMES, LEA_VECTORS

    profile = profiles.SMART_BED_LEA
    frames = {
        frame.hex() for frame in (
            profiles.LEA_TOUCH_UP, profiles.LEA_LIGHT_TOGGLE, profiles.LEA_MASSAGE_TIMER,
            codec.massage_start(), codec.massage_stop(), codec.massage_mode(),
            *(frame for _, frame in profile.bootstrap + profiles.LEA_MASSAGE_PAGE),
        )
    }
    for up in (True, False):
        frames |= {profiles.motion_command(profile, "standard_2", axis, up).hex() for axis in ("back", "both", "legs")}
    frames |= {profiles.preset_command("standard_2", preset).hex() for preset in ("flat", "zero_g", "anti_snore")}
    frames |= {
        profiles.memory_command(profile, slot, save=save).hex() for slot in (1, 2, 3) for save in (True, False)
    }
    frames |= {
        profiles.massage_command(profile, "standard_2", zone, level).hex()
        for zone in ("back", "legs") for level in range(8)
    }
    assert frames == set(LEA_VECTORS.values())
    assert not frames & LEA_DEAD_FRAMES


def test_dream_motion_2_vectors():
    """All 114 vectors of the Dream Motion 2.4.3 report, rebuilt from the codec and the profile."""
    import json
    from datetime import datetime
    from typing import Any, cast

    from custom_components.adjustable_bed.beds.jiecang.motion_app import snap_timer
    from tests.jiecang_vectors import DREAM_MOTION, DREAM_MOTION_HIDDEN, DREAM_MOTION_VECTORS

    profile = profiles.DREAM_MOTION
    fixed = _census(profile) | {
        codec.SHORT_RELEASE.hex(), codec.AUTOMATIC_LIGHT_TOGGLE.hex(), profiles.MOTION_LIGHT_TOGGLE[1].hex(),
        profiles.preset_command("standard_2", "yoga").hex(),
    }
    fixed.discard(codec.light_toggle().hex())  # The census toggle is another app's.
    assert fixed == {frame for name, frame in DREAM_MOTION.items() if name not in DREAM_MOTION_HIDDEN}

    layouts: dict[str, profiles.Layout] = {
        "2": "standard_2", "3-neck": "standard_3_neck", "3-lumber": "standard_3_lumbar",
        "3-hilow": "standard_3_hi_low", "3-topsplit": "standard_3_split_upper", "4": "standard_4_legacy",
        "legacy-series2": "standard_3_split_upper",
    }
    parts: dict[str, codec.Axis] = {
        "HEAD": "back", "LEFT HEAD": "back", "RIGHT HEAD": "right_back", "HEAD (both sides)": "both_backs",
        "FOOT": "legs", "NECK": "head", "HI-LOW": "bed_height", "LUMBER": "lumbar",
    }
    zones: dict[str, codec.MassageZone] = {"back": "back", "leg": "legs", "right": "right"}
    wakes: dict[str, codec.Wake] = {
        "zero_gravity": "zero_g", "memory1": "memory_1", "memory2": "memory_2",
        "flat": "flat", "anti_snore": "anti_snore", "yoga": "yoga",
    }
    days = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    offered: dict[str, list[codec.Axis]] = {}
    assert len(DREAM_MOTION_VECTORS) == 114
    for action, inputs, expected in DREAM_MOTION_VECTORS:
        i = cast("dict[str, Any]", inputs)
        if not i:
            continue
        if action == "light_set":
            frame = codec.rgb(
                *bytes.fromhex(i["rgb"]), i["brightness"], profiles.MOTION_LIGHT_TIMERS[i["timer_slider"]], i["on"] == 1,
            )
            assert frame.hex() == expected
        elif action == "time_set":
            when = datetime(*(i[key] for key in ("year", "month", "day", "hour", "minute", "second")))
            assert codec.clock(when).hex() == expected
        elif action == "alarm_set":
            assert codec.alarm(
                i["enabled"] == 1, tuple(day in i["days"] for day in days), i["hour"], i["minute"],
                wakes[i["position"]], i["back"], i["leg"],
            ).hex() == expected
        elif action.startswith("rename"):
            assert profile.name_rule is not None
            raw = profile.name_rule.encode(i["name"])
            if expected.startswith("no valid value"):
                assert 10 <= len(raw) <= 15  # The controller refuses these on FE60.
            else:
                assert (raw if action.endswith("A") else codec.g3_name(raw)).hex() == expected
        elif action.startswith("layout"):
            layout, _, control = action.removeprefix("layout ").partition(" / ")
            key = layouts[layout]
            if (zone := zones.get(control.removeprefix("massage "))) is not None:
                assert " ".join(
                    profiles.massage_command(profile, key, zone, level).hex() for level in (1, 2, 3, 2, 1, 0)
                ) == expected
            else:
                offered.setdefault(layout, []).append(parts[control])
                assert " | ".join(
                    profiles.motion_command(profile, key, parts[control], up).hex() for up in (True, False)
                ) == expected
        elif action.startswith("parse"):
            seen = codec.parse_notification(
                bytes.fromhex(i["notification"]), massage_levels=profile.massage_levels, wake_codes=profile.wake_codes,
            )
            assert seen is not None
            facts: dict[str, object] = {}
            if (rgb := seen.rgb) is not None:
                assert snap_timer(rgb) == rgb
                facts = {
                    "rgb": f"{rgb.red:02X}{rgb.green:02X}{rgb.blue:02X}", "brightness": rgb.brightness,
                    "timer_s": rgb.seconds, "timer_slider": profiles.MOTION_LIGHT_TIMERS.index(rgb.seconds),
                    "light_on": rgb.on,
                }
            if seen.clock_requested:
                facts["request"] = "send time"
            if (can := seen.capabilities) is not None:
                facts = {"yoga": can.yoga, "color_and_human_buttons": can.light_config}
            if seen.reapply_layout:
                facts["main_screen"] = True
            if (alarm := seen.alarm) is not None:
                facts = {
                    "alarm_tab": seen.alarm_visible, "alarm_enabled": alarm.enabled,
                    "days": [day for day, on in zip(days, alarm.weekdays, strict=True) if on],
                    "time": f"{alarm.hour:02}:{alarm.minute:02}",
                    "position": next(name for name, wake in wakes.items() if wake == alarm.wake),
                    "massage_back": alarm.back_level, "massage_leg": alarm.leg_level,
                }
            if seen.automatic_light is not None:
                facts["human_sensor_icon_lit"] = seen.automatic_light == 0
            if seen.legacy_light is not None:
                facts["light_on"] = seen.legacy_light
            if seen.massage_back is not None:
                facts |= {"massage_back_or_left": seen.massage_back, "massage_leg_or_right": seen.massage_legs}
            assert facts == json.loads(expected)
        elif action.startswith("session"):
            assert " ".join(f"{at}:{frame.hex()}" for at, frame in profile.bootstrap) == expected
        else:
            # The hold itself runs in test_dream_motion.py and the wire snapshot.
            assert "hold" in action or "tap" in action
            steps = [(int(at), frame) for at, _, frame in (step.partition(":") for step in expected.split())]
            hold = profile.hold
            if "flat" not in action:
                (delay, release), = hold.releases
                assert steps.pop() == (i["held_ms"] + delay, release.hex())
            assert steps[-1][0] == i["held_ms"]  # The last frame goes out as the finger lifts.
            repeats = [at for at, _ in steps[:-1]]
            assert repeats == list(range(i["longpress_ms"], i["held_ms"], hold.repeat_ms))
    assert offered.pop("legacy-series2") == offered["3-topsplit"]
    assert {layouts[layout]: tuple(axes) for layout, axes in offered.items()} == profile.layouts


def test_dream_relax_vectors():
    """All 82 vectors of the Dream Relax 1.0.1 report, rebuilt from the codec and the profiles."""
    import json
    from datetime import datetime
    from typing import Any, cast

    from tests.jiecang_vectors import DREAM_RELAX, DREAM_RELAX_VECTORS

    layout: profiles.Layout = "standard_2"
    assert [model.profile for model in profiles.DREAM_RELAX_MODELS.values()] == [
        profiles.DREAM_RELAX, profiles.DREAM_RELAX, profiles.DREAM_RELAX_MIDDLE_RAIL,
    ]
    for profile, prefix in ((profiles.DREAM_RELAX, "P1"), (profiles.DREAM_RELAX_MIDDLE_RAIL, "P2")):
        assert profile.layouts == {layout: ("back", "legs")}
        sent = {
            *(profiles.motion_command(profile, layout, axis, up) for axis in profile.layouts[layout] for up in (True, False)),
            *(profiles.memory_command(profile, slot, save=save) for slot in (1, 2) for save in (True, False)),
            codec.preset("flat", profile.memory_payload), *(frame for _, frame in profile.bootstrap),
        }
        if prefix == "P1":
            sent |= {
                codec.light_toggle(), codec.LONG_RELEASE, codec.massage_stop(), codec.massage_mode(),
                *(codec.massage(zone, level) for zone in ("back", "legs") for level in profile.massage_levels),
                codec.SHORT_RELEASE, codec.FACTORY_RESET,
            }
        else:
            sent -= {frame for _, frame in profiles.DREAM_RELAX.bootstrap}
        assert {frame.hex() for frame in sent} == {
            frame for key, frame in DREAM_RELAX.items() if key.startswith(prefix)
        }

    positions: dict[str, codec.Wake] = {"zero_gravity": "zero_g", "memory2": "memory_2"}
    days = {"Mon-Fri": range(5), "Sat,Sun": range(5, 7)}
    profile, release = profiles.DREAM_RELAX, codec.SHORT_RELEASE
    hold, recall = profile.hold, profiles.DREAM_RELAX_RECALL
    recalls = {"SEQ.memory_hold", "SEQ.flat_hold_middle"}
    scheduled = {
        "SEQ.light": ((0, codec.light_toggle()), *profiles.DREAM_RELAX_LIGHT_RELEASES),
        "SEQ.massage_mode": ((0, codec.massage_mode()), *profiles.DREAM_RELAX_MODE_RELEASES),
        "SEQ.memory_save": tuple(
            (index * profile.memory_save.repeat_ms, codec.memory(2, save=True, payload=codec.BILATERAL))
            for index in range(profile.memory_save.repeats)
        ),
    }
    assert len(DREAM_RELAX_VECTORS) == 82
    for key, inputs, expected in DREAM_RELAX_VECTORS:
        i = cast("dict[str, Any]", inputs)
        if not i:
            data = bytes.fromhex(expected)
            assert codec.frame(data[2], data[4:-2]) == data
        elif key.startswith("P1.clock"):
            assert codec.clock(datetime.fromisoformat(i["local"].split()[0])).hex() == expected
        elif key.startswith("P1.alarm"):
            hour, minute = map(int, i["time"].split(":"))
            assert codec.alarm(
                i["enabled"] == 1, tuple(day in days[i["days"]] for day in range(7)), hour, minute,
                positions[i["position"]], i["back"], i["leg"],
            ).hex() == expected
        elif key.startswith("P1.rename"):
            assert profile.name_rule is not None
            raw = profile.name_rule.encode(i["name"])
            assert (raw if key.endswith("ff12") else codec.g3_name(raw)).hex() == expected
        elif key.startswith("SEQ.init"):
            bed = profiles.DREAM_RELAX_MIDDLE_RAIL if i["bed_type"] == 1 else profile
            steps = [f"{at}:{frame.hex()}" for at, frame in bed.bootstrap]
            steps += [f"{at}:clock" for at in profiles.DREAM_RELAX_CLOCK_MS]
            if i["layout"] == "fe60":
                steps.insert(-1, f"{profiles.MOTION_NAME_NOTIFY_MS}:cccd fe63 = 0100")
            assert " ".join(steps) == expected
        elif key.startswith("SEQ"):
            steps = [(int(at), bytes.fromhex(frame)) for at, _, frame in (step.partition(":") for step in expected.split())]
            if key in scheduled:
                assert tuple(steps) == scheduled[key]
            elif key == "SEQ.wake_flat":  # The hidden alarm page.
                assert {frame for _, frame in steps} == {codec.preset("flat"), codec.LONG_RELEASE}
            else:
                # The hold itself runs in test_dream_relax.py and the wire snapshot.
                timing, held = recall if key in recalls else hold, i.get("held_ms", 0)
                (delay, frame), = timing.releases
                assert steps.pop() == (held + delay, frame) == (held + 100, release)
                if timing.final_frame:
                    assert steps.pop()[0] == held
                assert [at for at, _ in steps] == list(range(0, held, timing.repeat_ms))
        elif key.startswith("STEP"):
            zone: codec.MassageZone = "back" if "back" in key else "legs"
            step = 1 if key.endswith("plus") else -1
            frames = []
            for level in i["levels"]:
                index = profile.massage_levels.index(level) + step if level in profile.massage_levels else -1
                frames.append(
                    profiles.massage_command(profile, layout, zone, index).hex()
                    if 0 <= index < len(profile.massage_levels) else "none"
                )
            assert " ".join(frames) == expected
        else:
            assert key.startswith("PARSE")
            payload, facts = bytes.fromhex(i["bytes"]), json.loads(expected)
            # What a mismatch does is tested in test_dream_relax.py.
            assert codec.parse_middle_rail(payload) is facts.get("middle_flag")
            seen = codec.parse_notification(payload, massage_levels=profile.massage_levels)
            if seen is None:
                assert "middle_flag" in facts
                continue
            assert seen.reapply_layout is (facts.get("action") in ("show_controls", "select_fail"))
            assert seen.clock_requested is (facts.get("action") == "send_clock")
            assert (seen.legacy_light, seen.massage_back, seen.massage_legs) == (
                facts.get("light"), facts.get("back_level"), facts.get("leg_level"),
            )
            assert seen.alarm_visible is ("alarm" in facts)
