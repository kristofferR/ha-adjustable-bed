"""Frozen artifact vector tests for the SUTA (Intretech) codec."""

from __future__ import annotations

import pytest

from custom_components.adjustable_bed.codec import suta_intretech as wire
from tests import suta_intretech_vectors as vec


def _int_param(params: dict[str, object], key: str) -> int:
    value = params[key]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _str_param(params: dict[str, object], key: str) -> str:
    value = params[key]
    assert isinstance(value, str)
    return value


@pytest.mark.parametrize(("name", "params", "expected_hex"), vec.TX_INTRETECH_VECTORS)
def test_intretech_tx_vectors(name: str, params: dict[str, object], expected_hex: str) -> None:
    kind = params["kind"]
    pkg_idx = _int_param(params, "pkg_idx")
    if kind == "pin":
        frame = wire.pin_frame(_int_param(params, "subcmd"), _str_param(params, "pin"), package_index=pkg_idx)
    elif kind == "query":
        frame = wire.query_frame(_int_param(params, "subcmd"), bed=_int_param(params, "bed"), package_index=pkg_idx)
    elif kind == "sync_time":
        frame = wire.sync_time_frame(
            year=_int_param(params, "year"),
            month=_int_param(params, "month"),
            day=_int_param(params, "day"),
            weekday_mon1_sun7=_int_param(params, "week"),
            hour=_int_param(params, "hour"),
            minute=_int_param(params, "minute"),
            second=_int_param(params, "second"),
            package_index=pkg_idx,
        )
    elif kind == "key":
        frame = wire.key_frame(
            _int_param(params, "key"),
            bed=_int_param(params, "bed"),
            is_action=bool(params["is_action"]),
            package_index=pkg_idx,
        )
    elif kind == "sensor":
        frame = wire.set_sensor_frame(bool(params["enabled"]), package_index=pkg_idx)
    elif kind == "alarm":
        frame = wire.alarm_frame(
            bed=_int_param(params, "bed"),
            clock_id=_int_param(params, "clock_id"),
            minute=_int_param(params, "minute"),
            hour=_int_param(params, "hour"),
            week_mask=_int_param(params, "week_mask"),
            position_id=_int_param(params, "position_id"),
            shake_mask=_int_param(params, "shake_mask"),
            clock_type=_int_param(params, "clock_type"),
            package_index=pkg_idx,
        )
    elif kind == "reset_ack":
        frame = wire.reset_ble_ack_frame(package_index=pkg_idx)
    elif kind == "rename":
        frame = wire.rename_frame(_str_param(params, "name"), package_index=pkg_idx)
    else:
        pytest.fail(f"Unknown vector kind: {kind}")

    assert frame.hex().upper() == expected_hex, name


@pytest.mark.parametrize(("name", "bed", "key_code", "expected_hex"), vec.TX_LEGACY_VECTORS)
def test_legacy_tx_vectors(name: str, bed: int, key_code: int, expected_hex: str) -> None:
    assert wire.legacy_frame(key_code, bed=bed).hex().upper() == expected_hex, name


def test_package_index_rollover_and_mtu_chunking() -> None:
    idx = 254
    emitted: list[int] = []
    for _ in range(5):
        emitted.append(wire.key_frame(wire.KEY_HEAD_UP, package_index=idx)[2])
        idx = wire.next_package_index(idx)
    assert emitted == [254, 255, 0, 0, 1]

    long_frame = bytes(range(25))
    assert wire.chunk_mtu20(long_frame) == (long_frame[:20], long_frame[20:])


def test_rx_notification_vectors() -> None:
    pos = wire.parse_intretech_notification(bytes.fromhex(vec.RX_INTRETECH_POSITION_HEX))
    assert isinstance(pos, wire.PositionReport)
    assert pos.bed == wire.BED_LEFT
    assert pos.head_angle == 28.0
    assert pos.foot_angle == -10.0
    assert pos.waist_length_cm == 9.0
    assert pos.back_angle == 32.5
    assert (pos.head_max_time, pos.foot_max_time, pos.waist_max_time, pos.back_max_time) == (10, 15, 8, 20)
    assert (pos.head_shake_state, pos.foot_shake_state, pos.light_on) == (2, 2, True)

    ver = wire.parse_intretech_notification(bytes.fromhex(vec.RX_INTRETECH_VERSION_HEX))
    assert isinstance(ver, wire.VersionReport)
    assert ver.version_string == "V1.22"
    assert ver.supports_light_sensor is True

    pin = wire.parse_intretech_notification(bytes.fromhex(vec.RX_INTRETECH_PIN_OK_HEX))
    assert pin == wire.VerifyPinResult(True)

    status = wire.parse_intretech_notification(bytes.fromhex(vec.RX_INTRETECH_STATUS_HEX))
    assert isinstance(status, wire.ElectronicStatusReport)
    assert status.left.lumbar_actuator_ok is False
    assert status.right.head_actuator_ok is False
    assert status.left.control_box_ok is True

    alarm = wire.parse_intretech_notification(bytes.fromhex(vec.RX_INTRETECH_ALARM_HEX))
    assert isinstance(alarm, wire.AlarmRecord)
    assert (alarm.bed, alarm.clock_id, alarm.hour, alarm.minute, alarm.week_mask, alarm.clock_type) == (
        wire.BED_LEFT, 0, 7, 30, 0x1F, 2
    )
    assert wire.encode_alarm_shake_mask(1, 0) == 0x12
    assert wire.decode_alarm_shake_mask(0x12) == (1, 0)

    assert wire.parse_intretech_notification(bytes.fromhex(vec.RX_INTRETECH_TIMER_HEX)) == wire.TimerReport(1, 20)
    assert wire.parse_intretech_notification(bytes.fromhex(vec.RX_INTRETECH_BED_COUNT_HEX)) == wire.BedCountReport(2)
    assert wire.parse_intretech_notification(bytes.fromhex(vec.RX_INTRETECH_SENSOR_HEX)) == wire.LightSensorReport(True)

    legacy = wire.parse_legacy_notification(bytes.fromhex(vec.RX_LEGACY_900I_TIMER_30_HEX))
    assert legacy == wire.LegacyTimerReport("900i", 30)


def test_rx_position_rejects_short_frame_with_trailing_bytes() -> None:
    """RX_BED_POSITION must check frame_len >= 20, not len(raw) >= 20."""
    body = bytes((wire.RX_HEAD, 10, wire.RX_BED_POSITION, 15, wire.BED_LEFT, 50, 25, 100, 50, 0, 10, 0))
    short_frame = body + bytes((wire.ones_complement_checksum(body),))
    assert len(short_frame) == 13
    padded = short_frame + bytes(10)
    assert len(padded) >= 20
    assert wire.parse_intretech_notification(padded) is None
