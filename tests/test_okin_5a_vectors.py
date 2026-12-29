"""Every Okin 5A profile's frozen frames pass through the shared codec byte for byte."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.starcode.m1x12_protocol import clock_packet
from custom_components.adjustable_bed.codec import okin_5a as codec
from custom_components.adjustable_bed.codec import okin_nframe
from custom_components.adjustable_bed.const import VARIANT_AUTO
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.profiles.okin_5a import PROFILES
from tests.okin_5a_vectors import FROZEN_FRAMES, STARCODE_FRAMES
from tests.test_controller_contract import _FactoryCoordinator, _make_connected_client


@pytest.mark.parametrize(
    ("profile", "literal"),
    [(profile, literal) for profile, frames in FROZEN_FRAMES.items() for literal in sorted(frames)],
)
def test_frozen_frame_round_trips_through_codec(profile, literal):
    data = bytes.fromhex(literal)
    if data in codec.CONNECTION_FRAMES:
        return
    assert codec.command(data[5], data[4]) == data


@pytest.mark.parametrize("key", sorted(PROFILES))
def test_profile_sends_only_frozen_frames(key):
    profile = PROFILES[key]
    census = {frame.hex() for frame in (*profile.frames.values(), *profile.wake)}
    # Without a report, the pre-v5 controller's frames are the complete vector set.
    assert census == FROZEN_FRAMES[key]


def test_profiles_cover_the_vectors():
    assert set(PROFILES) == set(FROZEN_FRAMES)


ROUTES = [
    (const.BED_TYPE_OKIN_7BYTE, VARIANT_AUTO, "okin_7byte"),
    (const.BED_TYPE_OKIN_NORDIC, VARIANT_AUTO, "okin_nordic"),
    (const.BED_TYPE_OKIN_CB35, VARIANT_AUTO, "okin_cb35"),
    (const.BED_TYPE_STAR_ELEVATE, VARIANT_AUTO, "star_elevate"),
    (const.BED_TYPE_STAR_ELEVATE, const.STAR_ELEVATE_VARIANT_M1X12, "star_elevate"),
]


@pytest.mark.parametrize(("bed_type", "variant", "key"), ROUTES)
async def test_every_route_drives_its_profile(bed_type, variant, key):
    controller = await create_controller(
        _FactoryCoordinator(), bed_type, variant, _make_connected_client()
    )
    assert getattr(controller, "profile", None) is PROFILES[key]


# Each StarCode encoder, rebuilding a frame from its own fields.
_STARCODE_ENCODERS = {
    "normal": lambda data: codec.normal(int.from_bytes(data[2:6], "big")),
    "extended": lambda data: codec.extended(*data[3:7]),
    "position_target": lambda data: codec.position_target(data[3], data[4]),
    "request": lambda data: codec.request(data[1]),
    "clock": lambda data: codec.clock(data[3:10]),
}


@pytest.mark.parametrize(
    ("encoder", "literal"),
    [
        (encoder, literal)
        for encoder, frames in STARCODE_FRAMES.items()
        for literal in sorted(frames)
    ],
)
def test_starcode_frame_round_trips_through_codec(encoder, literal):
    data = bytes.fromhex(literal)
    assert _STARCODE_ENCODERS[encoder](data) == data


def test_key_frames_are_normal_frames():
    assert codec.command(0x0F) == codec.normal(0x0310300F) == codec.STOP
    assert codec.command(0x60, codec.ALTERNATE) == codec.normal(0x03104060)
    assert codec.request(0x0B) == codec.WAKE


@pytest.mark.parametrize(
    "build",
    [
        lambda: codec.normal(-1),
        lambda: codec.normal(1 << 32),
        lambda: codec.extended(0x100, 0),
        lambda: codec.position_target(0, -1),
        lambda: codec.request(0x100),
        lambda: codec.clock(bytes(6)),
    ],
)
def test_starcode_encoders_reject_values_outside_their_fields(build):
    with pytest.raises(ValueError):
        build()


def _sleep_spa_framed(
    operation: str, values: list[int], star: bool, repeats: int, releases: bool,
) -> bytes:
    commands = (
        {"key": codec.normal, "extended": codec.extended, "query": codec.request,
         "progress": codec.position_target}
        if star else
        {"key": okin_nframe.frame40, "extended": okin_nframe.extended,
         "query": okin_nframe.request, "progress": okin_nframe.position_target}
    )
    args = values[:2] if operation == "extended" and not star else values
    frame = commands[operation](*args)
    stop = codec.STOP if star else okin_nframe.frame40(0)
    return frame * repeats + (stop if releases else b"")


_SLEEP_SPA_BUILDERS = {
    "bitmap": okin_nframe.frame40,
    "star": codec.normal,
    "framed": _sleep_spa_framed,
    "star_sequence": lambda keys: b"".join(map(codec.normal, keys)),
    "star_extended": lambda key, a, b, c, release: codec.extended(key, a, b, c)
    + (codec.STOP if release else b""),
    "star_keep": lambda: codec.WAKE,
    "j47_clock": lambda *fields: clock_packet(datetime(*fields)),
    "j47_alarm": lambda slot, fields, enabled: codec.alarm_setting(0x15 + slot, fields, enabled=enabled),
}
_SLEEP_SPA_VECTORS = json.loads(
    (Path(__file__).parent / "fixtures" / "sleep_spa_vectors.json").read_text()
)


@pytest.mark.parametrize(
    ("identifier", "packet", "fields", "literal"), _SLEEP_SPA_VECTORS,
    ids=[row[0] for row in _SLEEP_SPA_VECTORS],
)
def test_sleep_spa_frozen_codec_frames(identifier, packet, fields, literal):
    assert _SLEEP_SPA_BUILDERS[packet](*fields) == bytes.fromhex(literal), identifier
