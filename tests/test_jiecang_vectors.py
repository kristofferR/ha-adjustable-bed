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
