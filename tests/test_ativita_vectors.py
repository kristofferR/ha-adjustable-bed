"""Independent literals for each Ativitá family app."""

import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from custom_components.adjustable_bed.codec import ativita as wire
from custom_components.adjustable_bed.profiles import ativita as app

# Send cases and notification cases per build, including builder-only vectors.
COUNTS = {
    "ativita": (264, 47),
    "sono_quality": (230, 86),
    "kenko_light": (253, 75),
    "nippon_brasil": (217, 85),
    "probel_controle": (229, 82),
    "kenko_patto_relax": (202, 57),
    "fisiosonno": (145, 77),
    "bell_arte": (219, 83),
    "takeda_colchoes": (184, 98),
    "relaxmag_infinity": (263, 92),
}
VECTORS = {
    name: json.loads((Path(__file__).parent / "fixtures" / f"{name}_vectors.json").read_text())
    for name in COUNTS
}


def encode(profile: str, args: list) -> tuple[bytes, ...]:
    match args:
        case ["config"]:
            return (wire.CONFIG,)
        case ["move", bank, direction]:
            return (wire.motion(bank, direction),)
        case ["points", layout, selected]:
            return (wire.points(layout, set(selected)),)
        case ["rename", name]:
            return (wire.rename(name),)
        case ["day", day, days]:
            return wire.setting("R" + day, day in days), wire.setting("RRE", bool(days))
        case ["clock", day, h, m, s]:
            return (wire.clock(datetime(2026, 1, 4 + day, h, m, s)),)
        case ["alarm", time, enabled, *clock]:
            frames = (wire.alarm(time, enable=enabled),)
            return frames + encode(profile, ["clock", *clock]) if clock else frames
        case ["free"]:
            return app.STOP_ROUTINE
        case ["overlay", heat, channel, intensity, minutes]:
            return app.routine_frames(
                app.Routine(heat=heat, audio=(channel, intensity, minutes)), set()
            )
        case ["scene_overlay", key, heat, channel, intensity, minutes]:
            # A synthetic cache input to the builder, never a selectable routine.
            card = replace(app.ROUTINES[key], heat=heat, audio=(channel, intensity, minutes))
            return app.routine_frames(card, set())
        case ["synthetic_stop"]:
            # The isolated builder can append audio off. The live stop resets audio first.
            return (*app.STOP_ROUTINE, wire.setting("WV", 0))
        case ["scene", key, hidden]:
            if key == "custom":
                card = (
                    app.Routine(heat=30, audio=(2, 8, 15))
                    if profile == "sono_quality"
                    else app.Routine(heat=90, audio=(4, 8, 99))
                )
            else:
                card = app.ROUTINES[key]
            return app.routine_frames(
                card, set(hidden), independent_mode=app.PROFILES[profile].independent_routine_mode
            )
        case [key, n]:
            return (wire.setting(key, n),)
        case _:
            raise AssertionError(args)


@pytest.mark.parametrize("profile", COUNTS)
def test_all_writes(profile: str) -> None:
    rows = VECTORS[profile]["send"]
    assert len(rows) == COUNTS[profile][0]
    for inputs, expected in rows:
        assert [frame.hex() for frame in encode(profile, inputs)] == expected, inputs


def observed(status: wire.Status) -> dict[str, object]:
    return {
        **{
            key if key != "@U" else "@": value if value is not None else "NaN"
            for key, value in status.values.items()
        },
        **{"enabled" + key: value for key, value in status.enabled.items()},
        **{"tile" + key: key not in status.hidden for key in "MVIHTJFBDCLOPUKGNQ"},
        "tile@": "@U" not in status.hidden,
        "tileLTime": "LField" not in status.hidden,
        "MAvailable": list(status.directions.get("M", ())),
        "MEAvailable": list(status.directions.get("ME", ())),
        "MActive": status.active.get("M"),
        "MEActive": status.active.get("ME"),
        "dual": "ME" in status.directions,
        "limit": status.limit,
        "unit": status.unit,
        "layout": status.layout,
        "points": [int(i in status.selected) for i in range(4)],
        "message": status.message,
        "packages": status.packages,
        "rename": status.rename,
        "automatic": bool(status.values["N"]),
        "label": "infinito" if status.infinite else "",
        "sendPower": status.send_power,
        "G": status.alarm_time,
        "days": [wire.DAYS[i] for i in (6, 0, 1, 2, 3, 4, 5) if i in status.days],
    }


@pytest.mark.parametrize("profile", COUNTS)
def test_notifications(profile: str) -> None:
    rows = VECTORS[profile]["receive"]
    assert len(rows) == COUNTS[profile][1]
    for messages, expected in rows:
        status = app.PROFILES[profile].new_status()
        for message in messages:
            status.receive(message.encode("latin1"))
        if not expected:
            assert status == app.PROFILES[profile].new_status(), messages
            continue
        actual = observed(status)
        assert {k: actual[k] for k in expected} == expected, messages


@pytest.mark.parametrize(
    ("value", "channel"),
    [
        (b"0", 1),
        (b"\t-0Xf!", -15),
        (b"\xa0+0x10", 16),
        (b"\t0x", None),
        (b"\xa0-0Xz", None),
        (b"\x1c1", None),
        (b"\x1f1", None),
    ],
)
def test_numeric_prefix_obeys_one_byte_whitespace_and_radix(value, channel):
    status = wire.Status()
    status.receive(b"I" + value)
    assert status.values["I"] == channel
