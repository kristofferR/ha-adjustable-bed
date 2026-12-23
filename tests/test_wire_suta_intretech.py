"""Wire-snapshot contract tests for SUTA (Intretech) framed and legacy direct BLE."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from custom_components.adjustable_bed.codec import suta_intretech as wire
from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.suta_intretech import SutaIntretechBed, build

_INTRETECH_900I = "suta_intretech:900i"
_INTRETECH_500I = "suta_intretech:500i"
_LEGACY_900I = "suta_intretech:legacy_900i"
_LEGACY_500I = "suta_intretech:legacy_500i"
_TX = wire.WRITE_CHAR_UUID
_RX = wire.NOTIFY_CHAR_UUID
type Writes = dict[str, list[tuple[int, bytes]]]


@pytest.mark.parametrize(
    "sid", [_INTRETECH_900I, _INTRETECH_500I, _LEGACY_900I, _LEGACY_500I]
)
def test_wire_bed_model_validation(sid: str) -> None:
    scenario, layout = wire_inputs.case(sid)
    route = Route(
        "suta_intretech",
        scenario.protocol_variant,
        sid,
        layout,
        scenario.entry_data,
        scenario.receiver_options,
    )
    recipe = build(route)
    assert recipe is not None and isinstance(recipe.bed, SutaIntretechBed)
    assert build(replace(route, bed_type="suta")) is None
    assert build(replace(route, variant=None)) is None

    bed, notify = recipe.bed, Mock()
    with pytest.raises(ValueError, match="Unexpected"):
        bed.respond("write", _TX, bytes.fromhex("0100000040"), 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)

    if bed.intretech:
        # Must authenticate PIN before app commands.
        with pytest.raises(ValueError, match="PIN verification"):
            bed.respond("write", _TX, wire.key_frame(wire.KEY_FLAT, package_index=0), 0, notify)
        # Wrong checksum rejected.
        bad = bytearray(wire.pin_frame(wire.SUBCMD_TEST_PIN, "123456", package_index=0))
        bad[-1] ^= 0xFF
        with pytest.raises(ValueError, match="checksum"):
            bed.respond("write", _TX, bytes(bad), 0, notify)
        # Valid PIN succeeds (index 0).
        bed.respond("write", _TX, wire.pin_frame(wire.SUBCMD_TEST_PIN, "123456", package_index=0), 0, notify)
        # Motor press without release rejects subsequent command.
        bed.respond("write", _TX, wire.key_frame(wire.KEY_BACK_UP, is_action=True, package_index=1), 0, notify)
        with pytest.raises(ValueError, match="without release"):
            bed.respond("before", "-", b"", 0, notify)
        # Matching release clears active motor.
        bed.respond("write", _TX, wire.key_frame(wire.KEY_BACK_UP, is_action=False, package_index=2), 0, notify)
        bed.respond("before", "-", b"", 0, notify)
    else:
        bed.respond("write", _TX, wire.legacy_frame(wire.LEGACY_KEY_BACK_UP), 0, notify)
        with pytest.raises(ValueError, match="mandatory 000000 release"):
            bed.respond("write", _TX, wire.legacy_frame(wire.LEGACY_KEY_FLAT), 0, notify)
        bed.respond("write", _TX, wire.legacy_frame(wire.LEGACY_KEY_STOP), 0, notify)
        bed.respond("before", "-", b"", 0, notify)


def _trace(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline, Writes]:
    snapshot = wire_store.load(family="suta_intretech")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["receiver"] == "model"
    assert not overlay.get("gaps", info.get("gaps"))
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    writes: Writes = defaultdict(list)
    for op in trace.operations:
        delay = op.at_ms - rows[op.command]["at_ms"]
        if op.kind != "notify":
            assert op.characteristic == _TX
            writes[op.command].append((delay, op.payload))
    return rows, trace, writes


@pytest.mark.parametrize("instant", [0, 1])
def test_intretech_900i_full_wire_transcript(instant: int) -> None:
    rows, _trace_obj, writes = _trace(_INTRETECH_900I, instant)
    # Startup sequence: verify PIN -> bed count -> position -> sync clock -> version -> lamp sensor.
    connect_cmds = [(frame[3], frame[4]) for _, frame in writes["connect"]]
    assert connect_cmds == [
        (wire.CMD_MODIFY, wire.SUBCMD_TEST_PIN),
        (wire.CMD_APP, wire.SUBCMD_GET_BED_COUNT),
        (wire.CMD_APP, wire.SUBCMD_GET_BED_POSITION),
        (wire.CMD_APP, wire.SUBCMD_SYNC_TIME),
        (wire.CMD_APP, wire.SUBCMD_GET_BED_VERSION),
        (wire.CMD_APP, wire.SUBCMD_GET_SENSOR_STATUS),
    ]
    # Motor holds press with is_action=1 and release with is_action=0 using the same key.
    for axis, key in (("back", wire.KEY_BACK_UP), ("head", wire.KEY_HEAD_UP), ("lumbar", wire.KEY_WAIST_UP), ("legs", wire.KEY_FOOT_UP)):
        frames = [f for _, f in writes[f"hold_{axis}_up"]]
        assert len(frames) == 2
        assert frames[0][4] == key and frames[0][7] == 1
        assert frames[1][4] == key and frames[1][7] == 0
    # Clock, alarms, rename, automatic light, side select and PIN change all reach the wire.
    assert writes["clock:sync"][0][1][4] == wire.SUBCMD_SYNC_TIME
    assert writes["alarm:weekly"][0][1][4] == wire.SUBCMD_SET_ALARM
    assert writes["alarm:once"][0][1][4] == wire.SUBCMD_SET_ALARM
    assert writes["alarm:disable"][0][1][4] == wire.SUBCMD_SET_ALARM
    assert writes["alarm:delete"][0][1][13] == 0xFF
    assert writes["rename"][0][1][3:6] == bytes((wire.CMD_MODIFY, wire.SUBCMD_MODIFY_NAME, 0x06))
    assert writes["sensor:off"][0][1][4:8] == bytes((wire.SUBCMD_SET_SENSOR_STATUS, 0x02, wire.BED_BOTH, 0x00))
    assert writes["sensor:on"][0][1][4:8] == bytes((wire.SUBCMD_SET_SENSOR_STATUS, 0x02, wire.BED_BOTH, 0x01))
    assert writes["side:right"][0][1][4:8] == bytes((wire.SUBCMD_GET_BED_POSITION, 0x02, wire.BED_RIGHT, 0x01))
    assert writes["side:both"][0][1][4:8] == bytes((wire.SUBCMD_GET_BED_POSITION, 0x02, wire.BED_LEFT, 0x01))
    # Change PIN writes 0x44/0x30 followed by 0x66/0x44 reset BLE ACK.
    pin_writes = [f for _, f in writes["after_reconnect:change_pin"]]
    assert len(pin_writes) == 2
    assert pin_writes[0][3:5] == bytes((wire.CMD_MODIFY, wire.SUBCMD_MODIFY_PIN))
    assert pin_writes[1][3:5] == bytes((wire.CMD_RESET_ACK, wire.SUBCMD_RESET_BLE))
    assert rows["fault:link_loss"]["intended"]


@pytest.mark.parametrize("instant", [0, 1])
def test_intretech_500i_and_legacy_transcripts(instant: int) -> None:
    _rows500, _trace500, writes500 = _trace(_INTRETECH_500I, instant)
    assert writes500["memory_recall_1"][0][1][4] == wire.KEY_MEMORY
    assert writes500["memory_program_1"][0][1][4] == wire.KEY_SAVE_MEMORY
    assert writes500["button:suta_intretech_massage_intensity_low"][0][1][4] == wire.KEY_INTENSITY_LOW
    assert writes500["button:suta_intretech_massage_intensity_medium"][0][1][4] == wire.KEY_INTENSITY_MEDIUM
    assert writes500["button:suta_intretech_massage_intensity_high"][0][1][4] == wire.KEY_INTENSITY_HIGH

    _rows_l900, _trace_l900, writes_l900 = _trace(_LEGACY_900I, instant)
    assert "connect" not in writes_l900 or writes_l900["connect"] == []
    assert [f for _, f in writes_l900["preset_flat"]] == [
        bytes.fromhex("0100001000"),
        bytes.fromhex("0100000000"),
    ]
    assert [f for _, f in writes_l900["stop_all"]] == [bytes.fromhex("0100000000")]

    _rows_l500, _trace_l500, writes_l500 = _trace(_LEGACY_500I, instant)
    assert [f for _, f in writes_l500["button:suta_intretech_massage_intensity_low"]] == [
        bytes.fromhex("0100100000"),
        bytes.fromhex("0100000000"),
    ]
    assert [f for _, f in writes_l500["button:suta_intretech_massage_intensity_high"]] == [
        bytes.fromhex("0100400000"),
        bytes.fromhex("0100000000"),
    ]


async def test_replay_full_for_all_suta_intretech_scenarios() -> None:
    data = wire_store.load(family="suta_intretech")
    assert await wire_snapshot.replay(
        data,
        [_INTRETECH_900I, _INTRETECH_500I, _LEGACY_900I, _LEGACY_500I],
        require_full=True,
    ) == {}
