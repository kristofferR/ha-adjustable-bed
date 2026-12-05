"""Frozen unitA22 builder rows, independent of the integration controller."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.adjustable_bed.beds.motionflex.receive import RepeatAlarmReply, Stream, parse
from custom_components.adjustable_bed.codec import richmat as codec

ROWS = json.loads(
    Path(__file__).with_name("fixtures").joinpath("motionflex_vectors.json").read_text()
)


@pytest.mark.parametrize(
    "row",
    [
        r
        for r in ROWS
        if r["reproducer"] in ("control", "query")
        or r.get("kind") in ("light_seconds", "clock", "rgb_wire", "sync_time")
    ],
    ids=lambda r: r["id"],
)
def test_codec_reproduces_frozen_motionflex_frames(row):
    inputs = row["inputs"]
    if row["reproducer"] == "control":
        code = (
            (inputs.get("long_opcode") or 0)
            if inputs.get("long_press")
            else inputs.get("override", inputs["opcode"])
        )
        actual = codec.function(
            code,
            inputs.get("side", 0),
            single=inputs.get("route_is_nordic", not inputs.get("framed", True)),
        )
    elif row["reproducer"] == "query":
        action, code = {
            "exit_limit": ("deviceFunctionItemExitLimit", 0),
            "check_clock": ("deviceFunctionItemCheckClock", 1),
            "check_light": ("deviceFunctionItemCheckLight", 1),
        }[inputs["name"]]
        actual = codec.function(code, action=action, single=inputs.get("route_is_nordic", False))
    elif row["kind"] == "light_seconds":
        seconds = inputs["seconds"] or 65535
        actual = codec.light_timer(seconds >> 8, seconds & 255)
    elif row["kind"] == "clock":
        actual = codec.countdown(inputs["minutes"], inputs["opcode"])
    elif row["kind"] == "rgb_wire":
        actual = codec.rgb(inputs["red"], inputs["green"], inputs["blue"])
    else:
        now = datetime.fromtimestamp(
            inputs["epoch_seconds"], timezone(timedelta(hours=inputs["zone_hours"]))
        )
        parts = inputs["local_parts"]
        # The two samples are independent in the artifact fixtures.
        actual = (
            codec.time_sync(now, build=codec.record_20_len, first_hex=True)[0],
            codec.calendar(datetime(*parts), build=codec.record_20_len),
        )
    rendered = [p.hex() for p in actual] if isinstance(actual, tuple) else actual.hex()
    assert rendered == row.get("expected", row.get("expected_bytes"))


@pytest.mark.parametrize(
    "row", [r for r in ROWS if r.get("kind") == "receive"], ids=lambda r: r["id"]
)
def test_frozen_selected_receive_rows(row):
    assert parse(bytes.fromhex(row["inputs"]["frame"])) == row["expected"]


@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        ("6e1a000189", {"event": "aromatherapy_capability"}),
        ("6e90c101c0", {"event": "detection_capability"}),
        ("6e2100008f", {"event": "snore_capability"}),
        ("6e90000500", {"protocol_version": 5}),
        ("6e90130000", {"bed_mode_v1": 3}),
        ("6e903a2900", {"motor_v1": {"number": 2, "status": 2, "angle": 41}}),
        ("6e90a29c00", {"massage_v1": {"mode": 1, "massage1": 2, "massage2": 3, "massage3": 4}}),
        ("6e90c23000", {"detection_status": "pause"}),
        ("6e90c33200", {"detection_motor": {"channel": 3, "status": "control_box_malfunction"}}),
        ("6e20090b02020002a8", {"box_mode": "standard"}),
        ("6e20090b02030000a7", {"box_mode": "head_split"}),
        ("6e20090b01030001a7", {"press_mode": 1}),
        ("6e20090b04020003ab", {"same_split_mode": 3}),
        ("6e200d0501020300071e81014d", RepeatAlarmReply(True, 3, 0, 7, 30, 0x81, 1)),
        ("6e200d0501030300071e81014e", RepeatAlarmReply(False, 3, 0, 7, 30, 0x81, 1)),
        ("6e20090a01001234e8", {"check_motor": "6e20090a01001234e8"}),
        ("6e20090601020001a1", {"anti_snore": True}),
        ("6e20090602030000a2", {"get_off_bed": False}),
        ("6e20090d01020001a8", {"blanket_power": 1}),
        ("6e200b0d02020002005a06", {"blanket_delay": {"setting": 2, "minutes": 2}}),
        ("6e200b0d050200030405b9", {"blanket_mode": [3, 4, 5]}),
        ("6e20090d06020001ad", {"blanket_mite_removal": 1}),
        ("6e20160d07030102030405060708090a0b0c0d0e0f33", {"blanket_schedule": list(range(1, 16))}),
        ("6e20090d08020003b1", {"blanket_setting": 3}),
        ("6e200d0d0902000102030405c2", {"blanket_live": [1, 2, 3, 4, 5]}),
        ("6e20080b020200a5", None),  # A checksum cannot supply the box mode.
        ("6e200c0501020300071e814b", None),  # Nor the alarm's preset.
        ("6e200d0501020300071e81014e", None),  # Incorrect checksum.
        ("6e20090a06001234ed", None),  # Audio.
        ("6e20090603020041e3", None),  # Independent sleep peripheral name.
    ],
)
def test_addendum_receive_fields(frame, expected):
    assert parse(bytes.fromhex(frame)) == expected


@pytest.mark.parametrize(
    "row", [r for r in ROWS if r["reproducer"] == "extract"], ids=lambda r: r["id"]
)
def test_frozen_chunk_rows(row):
    stream = Stream()
    packets = [
        p.hex() for chunk in row["inputs"]["chunks"] for p in stream.feed(bytes.fromhex(chunk))
    ]
    assert {"frames": packets, "remaining": stream.buffer.hex()} == row["expected"]
