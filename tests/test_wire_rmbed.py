"""RMBed and RMSmart Bed: recorded traffic, replies and command boundaries."""

from __future__ import annotations

from dataclasses import replace

import pytest

from scripts import wire_store
from scripts.wire_beds.richmat_mh import build
from tests.rmbed_vectors import KEYS, RM_SMART_BED, RMBED
from tests.test_wire_richmat_mh import _feedback, _route, _run, _writes

_NAMED = "rm_smart_bed:named"
_SIDES = "rmbed:model_6hrm"
_IDS = (
    "rmbed",
    "rmbed:model_2i",
    "rmbed:model_j2rm",
    _SIDES,
    "rm_smart_bed",
    "rm_smart_bed:model_2i",
    "rm_smart_bed:model_m6rm",
    "rm_smart_bed:aroma",
    "rm_smart_bed:late_version",
    _NAMED,
    "rm_smart_bed:version_1",
    "rm_smart_bed:version_2",
    "rm_smart_bed:weekly",
)
_END = "6e01006edd"


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="richmat_mh")


@pytest.fixture(params=(0, 1))
def instant(request: pytest.FixtureRequest) -> int:
    return request.param


def test_the_box_answers_only_its_own_layout_version_and_service() -> None:
    for sid in _IDS:
        route = _route(sid)
        assert build(route) is not None
        assert build(replace(route, variant="model_a0rm")) is None
        assert build(replace(route, layout=_route("rmbed" if sid == _NAMED else _NAMED).layout)) is None
    versioned = _route("rm_smart_bed:version_1")
    assert build(replace(versioned, receiver_options={"version": 2})) is None
    assert build(replace(versioned, receiver_options={})) is None
    assert build(replace(_route(_NAMED), entry_data={"ble_device_name": "A5RM0001"})) is None


@pytest.mark.parametrize("sid", _IDS)
def test_startup_presses_and_leased_holds(snapshot: dict, instant: int, sid: str) -> None:
    rows, trace = _run(snapshot, sid, instant)
    named, right = sid == _NAMED, sid == _SIDES
    tx = "0000fff2-0000-1000-8000-00805f9b34fb" if named else "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
    writes = [op for op in trace.operations if op.kind != "notify"]
    # The FFF0 receiver also takes writes without a reply, which Android then prefers.
    assert {(op.characteristic, op.kind) for op in writes} == {(tx, not named)}
    assert _writes(trace, "connect")[1][0] == 100  # After the subscription.
    up, end = ("6e01012494", "6e01016ede") if right else (KEYS[0x24], _END)
    assert _writes(trace, "head_up") == [(80 * n, up) for n in range(12)] + [(1080, end)]
    for name, count, release in (("expire", 26, 2127), ("stop", 18, 1495)):
        row = rows[f"lease:{name}"]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        expected = [(80 * n, up) for n in range(count)] + [(release, end)]
        if name == "stop":
            expected.append((release + 7, end))  # The explicit STOP after the hold's own release.
        assert _writes(trace, f"lease:{name}") == expected
    if sid == "rmbed":
        assert _writes(trace, "preset_flat") == [(0, KEYS[0x31]), (107, _END)]


def test_two_way_state(snapshot: dict, instant: int) -> None:
    _, air = _run(snapshot, "rmbed", instant)
    frame = "5e01050569"
    assert _feedback(air, "select:ruf_richmat_mattress_left_mode=lumbar", frame, frame)[
        "ruf_richmat_mattress_left_mode"
    ] == "lumbar"

    _, first = _run(snapshot, "rm_smart_bed:version_1", instant)
    assert _feedback(first, "angle:back", "6e8830143a", "6e90301442")["richmat_mh_back_angle"] == 20
    # Raising the back moved the reported angle once the hold ended.
    published = [v for _, _, _, key, v in first.published if key == "richmat_mh_back_angle"]
    assert published[0] == 12 and published[1] == 24

    _, second = _run(snapshot, "rm_smart_bed:version_2", instant)
    assert _feedback(second, "angle:back", "6e200a010301010014b2", "6e200a010302010014b3")[
        "richmat_mh_back_angle"
    ] == 20
    assert _feedback(
        second, "button:doctor_sleep_foot_increase", "6e20090201010203a0", "6e20090201020203a1"
    )["richmat_mh_foot_massage_intensity"] == 3

    _, music = _run(snapshot, "rm_smart_bed:weekly", instant)
    assert _feedback(music, "switch:bedtech_usb_music=on", KEYS[0xC4], "6e90b100af")[
        "bedtech_usb_music"
    ] is True


def test_alarms_and_clocks_at_both_instants(snapshot: dict, instant: int) -> None:
    _, one_shot = _run(snapshot, "rmbed", instant)
    minutes = ("6e050a007d", "6e053600a9")[instant]
    assert _writes(one_shot, "alarm:enable") == [(0, minutes), (307, "6e060145ba")]
    assert _writes(one_shot, "alarm:disable") == [(0, "6e05000073"), (307, "6e06000074")]
    air = _writes(one_shot, "mattress_alarm:enable")
    assert [f[:16] for _, f in air] == ["5e020b0102071e" + ("03", "02")[instant]]
    assert _writes(one_shot, "mattress_alarm:disable") == [(0, "5e020b107b")]

    _, weekly = _run(snapshot, "rm_smart_bed:weekly", instant)
    clock = _writes(weekly, "sync_clock")
    assert [at for at, _ in clock] == [0, 207]
    # Whole hours from UTC in one byte, then the local calendar.
    zone = bytes.fromhex(clock[0][1])[10]
    assert (len(clock[0][1]), zone == 0) == (24, instant == 0)
    listing = "6e2008050100009c"
    assert _writes(weekly, "alarm:enable") == [(0, "6e200d0501010201071e458392"), (307, listing)]
    assert _writes(weekly, "alarm:disable") == [(0, "6e200d0501010201071e458291")]
    assert _writes(weekly, "alarm:delete") == [(0, "6e200805020102a0"), (307, listing)]

    _, slots = _run(snapshot, "rm_smart_bed:version_1", instant)
    assert [f[4:8] for _, f in _writes(slots, "alarm:enable")] == [("0902", "3502")[instant], "012f"]
    assert _writes(slots, "alarm:disable") == [(0, "6e05000275"), (157, "6e06000074")]


def test_a_late_version_answer_gets_its_own_list(snapshot: dict, instant: int) -> None:
    _, late = _run(snapshot, "rm_smart_bed:late_version", instant)
    _, prompt = _run(snapshot, "rm_smart_bed:version_1", instant)
    frames = [f for _, f in _writes(late, "connect")]
    asked = [f for _, f in _writes(prompt, "connect")]
    # The list for no answer first, then the whole list of version 1.
    split = frames.index("6e02010071", frames.index("6e02010071") + 1)
    assert frames[split - 2 : split] == ["6e9ac000c8", "6e15010185"]
    assert frames[split:-2] == asked[2:-2]
    assert _writes(late, "angle:back") == _writes(prompt, "angle:back")


def test_recorded_frames_are_the_reports_frames(snapshot: dict, instant: int) -> None:
    """Everything without a chosen time or level is one of the frozen literals."""
    for sid in _IDS:
        _, trace = _run(snapshot, sid, instant)
        frozen = (RMBED if sid.startswith("rmbed") else RM_SMART_BED) | set(KEYS.values())
        for op in trace.operations:
            frame = op.payload.hex()
            if op.kind == "notify" or frame[:4] != "6e01":
                continue
            mode = op.payload[2]
            assert "6e0100" + frame[6:8] in {f[:8] for f in frozen} | {_END[:8]}, (sid, frame)
            assert mode == int(sid == _SIDES)
