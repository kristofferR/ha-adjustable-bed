"""Wire-snapshot contract tests for Stagehands Ceily and Wally P1/P2 BLE."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from custom_components.adjustable_bed.codec import stagehands as wire
from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.stagehands import StagehandsBed, build

_CEILY_P2 = "stagehands"
_CEILY_P1 = "stagehands:ceily_p1"
_WALLY_P2 = "stagehands:wally_p2"
_WALLY_P1 = "stagehands:wally_p1"
type Writes = dict[str, list[tuple[str, bytes]]]


@pytest.mark.parametrize("sid", [_CEILY_P2, _CEILY_P1, _WALLY_P2, _WALLY_P1])
def test_stagehands_wire_bed_validation(sid: str) -> None:
    scenario, layout = wire_inputs.case(sid)
    route = Route(
        "stagehands",
        scenario.protocol_variant,
        sid,
        layout,
        scenario.entry_data,
        scenario.receiver_options,
    )
    recipe = build(route)
    assert recipe is not None and isinstance(recipe.bed, StagehandsBed)
    assert build(replace(route, bed_type="lenart_wall_bed")) is None
    assert build(replace(route, variant=None)) is None

    bed, notify = recipe.bed, Mock()
    if bed.v2:
        # Reject control writes before essential subscriptions or auth.
        with pytest.raises(ValueError, match="essential notifications"):
            bed.respond("write", wire.UNIFIED_V2_WRITE, wire.mux_motor(wire.MotorCommand.OPEN, v2=True), 0, notify)
        bed.respond("subscribe", wire.EVENT_LOG_NOTIFY, b"", 0, notify)
        bed.respond("subscribe", wire.LED_STATUS, b"", 0, notify)
        with pytest.raises(ValueError, match="V2 authentication"):
            bed.respond("write", wire.UNIFIED_V2_WRITE, wire.mux_motor(wire.MotorCommand.OPEN, v2=True), 0, notify)
        # Wrong HMAC rejected.
        with pytest.raises(ValueError, match="HMAC-SHA256 mismatch"):
            bed.respond("write", wire.AUTH_HMAC_WRITE, b"\x00" * 32, 0, notify)
        # Correct HMAC succeeds.
        serial = bed.respond("read", wire.DIS_SERIAL, b"", 0, notify).decode("utf-8")
        nonce = bed.respond("read", wire.AUTH_NONCE_READ, b"", 0, notify)
        bed.respond("write", wire.AUTH_HMAC_WRITE, wire.auth_hmac(serial, nonce), 0, notify)
        assert bed.respond("read", wire.AUTH_STATUS_READ, b"", 0, notify) == b"\x01"
        # Invalid mux header rejected.
        with pytest.raises(ValueError, match="mux header"):
            bed.respond("write", wire.UNIFIED_V2_WRITE, bytes.fromhex("0300000001"), 0, notify)
    else:
        with pytest.raises(ValueError, match="essential notifications"):
            bed.respond("write", wire.MOTOR_V1_WRITE, b"\x01", 0, notify)
        bed.respond("subscribe", wire.EVENT_LOG_NOTIFY, b"", 0, notify)
        bed.respond("subscribe", wire.LED_STATUS, b"", 0, notify)
        with pytest.raises(ValueError, match="Invalid motor payload"):
            bed.respond("write", wire.MOTOR_V1_WRITE, b"\x09", 0, notify)
        with pytest.raises(ValueError, match="Invalid user name length"):
            bed.respond("write", wire.USER_NAME_WRITE, b"x" * 33, 0, notify)


def _trace(sid: str, instant: int) -> tuple[dict, Writes]:
    snapshot = wire_store.load(family="stagehands")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    overlay = info["second"] if instant else {}
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["receiver"] == "model"
    assert not overlay.get("gaps", info.get("gaps"))
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    writes: Writes = defaultdict(list)
    for op in trace.operations:
        if isinstance(op.kind, bool):
            writes[op.command].append((op.characteristic, op.payload))
    return case, writes


@pytest.mark.parametrize("instant", [0, 1])
def test_ceily_p2_full_wire_transcript(instant: int) -> None:
    _case, writes = _trace(_CEILY_P2, instant)
    # Connect writes the 32-byte HMAC-SHA256 digest to 0404.
    assert len(writes["connect"]) == 1
    assert writes["connect"][0][0] == wire.AUTH_HMAC_WRITE
    assert len(writes["connect"][0][1]) == 32

    # Single-shot Open/Close/Stop on unified P2 write characteristic (no release frame).
    assert writes["cover:lift_open"] == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("0100000001"))]
    assert writes["cover:lift_close"] == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("0100000002"))]
    assert writes["cover:lift_stop"] == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("0100000000"))]

    # Explicit FW all-lights power, RGB-from-off turn-on, custom RGB, mood presets, head zone, user registration.
    assert writes["lights:off_then_on"] == [
        (wire.UNIFIED_V2_WRITE, bytes.fromhex("0200000001ff00")),
        (wire.UNIFIED_V2_WRITE, bytes.fromhex("0200000001ff01")),
    ]
    assert writes["lights:off_then_rgb"] == [
        (wire.UNIFIED_V2_WRITE, bytes.fromhex("0200000001ff00")),
        (wire.UNIFIED_V2_WRITE, bytes.fromhex("0200000001ff01")),
        (wire.UNIFIED_V2_WRITE, bytes.fromhex("020000000402112233")),
    ]
    assert writes["lights:custom_rgb"] == [
        (wire.UNIFIED_V2_WRITE, bytes.fromhex("020000000402112233")),
    ]
    assert writes["mood:warm"] == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("020000000301"))]
    assert writes["mood:white"] == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("020000000300"))]
    assert writes["mood:custom"] == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("020000000402112233"))]
    assert writes["zone:head_off"] == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("02000000010300"))]
    assert writes["register_user"] == [(wire.USER_NAME_WRITE, b"Alice")]


@pytest.mark.parametrize("instant", [0, 1])
def test_ceily_p1_none_fw_restore_and_ceiling_coupling(instant: int) -> None:
    _case, writes = _trace(_CEILY_P1, instant)
    assert "connect" not in writes or not writes["connect"]

    # P1 direct motor opcodes.
    assert writes["cover:lift_open"] == [(wire.MOTOR_V1_WRITE, b"\x01")]
    assert writes["cover:lift_close"] == [(wire.MOTOR_V1_WRITE, b"\x02")]
    assert writes["cover:lift_stop"] == [(wire.MOTOR_V1_WRITE, b"\x00")]

    # NONE firmware: all-lights off sends 02 ff 00; on restores unequal levels then 01 ff 01.
    assert writes["lights:off_then_on"][0] == (wire.LED_WRITE, bytes.fromhex("02ff00"))
    assert writes["lights:off_then_on"][-1] == (wire.LED_WRITE, bytes.fromhex("01ff01"))
    assert len(writes["lights:off_then_on"]) >= 3
    assert writes["lights:off_then_rgb"][0] == (wire.LED_WRITE, bytes.fromhex("02ff00"))
    assert writes["lights:off_then_rgb"][-2:] == [
        (wire.LED_WRITE, bytes.fromhex("01ff01")),
        (wire.LED_WRITE, bytes.fromhex("0402112233")),
    ]

    # NONE firmware: set_light_level(0) sends 02 ff 00.
    assert writes["lights:level_zero"] == [(wire.LED_WRITE, bytes.fromhex("02ff00"))]
    assert writes["register_user"] == [(wire.USER_NAME_WRITE, b"Alice")]


@pytest.mark.parametrize("instant", [0, 1])
def test_wally_p2_and_p1_transcripts(instant: int) -> None:
    _case_p2, writes_p2 = _trace(_WALLY_P2, instant)
    assert writes_p2["connect"][0][0] == wire.AUTH_HMAC_WRITE
    assert writes_p2["cover:wall_bed_open"] == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("0100000001"))]
    assert writes_p2["zone:main_off"] == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("02000000010100"))]
    assert "zone:head_off" not in writes_p2

    _case_p1, writes_p1 = _trace(_WALLY_P1, instant)
    assert writes_p1["cover:wall_bed_open"] == [(wire.MOTOR_V1_WRITE, b"\x01")]
    assert writes_p1["zone:main_off"] == [(wire.LED_WRITE, bytes.fromhex("010100"))]
    assert writes_p1["mood:warm"] == [(wire.LED_WRITE, bytes.fromhex("0301"))]
    assert "zone:head_off" not in writes_p1
