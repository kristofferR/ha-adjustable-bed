"""ErgoSportive alarm and My Bed settings on the original UART session."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

import pytest
import yaml
from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.keeson import ergosportive as bed
from custom_components.adjustable_bed.beds.keeson import ergosportive_services
from custom_components.adjustable_bed.codec import ergosportive_settings as settings
from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.profiles.ergosportive import FLAT_DELAYS
from tests.hold_lease_wire import virtual_clock
from tests.test_ergosportive import ADDRESS, connected, native


def _received(client, frame):
    sender, callback = client.start_notify.await_args.args
    callback(sender, bytearray(frame))


def _written(client):
    return [bytes(call.args[1]) for call in client.write_gatt_char.await_args_list]


def test_settings_form_supplies_the_supported_levels_and_flat_delays():
    path = Path(__file__).parents[1] / "custom_components/adjustable_bed/services.yaml"
    fields = yaml.safe_load(path.read_text(encoding="utf-8"))["ergosportive_settings"]["fields"]
    assert fields["level"]["selector"]["select"]["options"] == ["off", "low", "medium", "high"]
    assert fields["minutes"]["selector"]["select"]["options"] == list(map(str, FLAT_DELAYS))


@pytest.mark.parametrize(("label", "write_code", "report_code"), [
    ("off", b"00", 0),
    ("low", b"01", 3),
    ("medium", b"02", 2),
    ("high", b"03", 1),
])
async def test_anti_snore_level_uses_app_write_and_report_codes(
    hass, mock_bleak_client, label, write_code, report_code,
):
    client = mock_bleak_client
    coordinator, controller = await connected(hass, client)
    await ergosportive_services._command({
        "operation": "anti_snore", "level": label,
        "intensity": 0, "samples": 0, "period": 0, "movement": 0,
    })(controller)
    (write,) = _written(client)
    assert write[:6] == b"7815" + write_code

    controller._receive_remote(bytes((0x84, 0, report_code)) + bytes(15))
    assert coordinator.controller_state[bed.SNORE_LEVEL] == label


@pytest.mark.parametrize(("fields", "expected"), [
    ({"operation": "anti_snore", "level": "off"}, b"781500000000000000000000000000000072"),
    ({"operation": "anti_snore_schedule"}, b"7A0606000015000064"),
    ({
        "operation": "calibrate_motion", "confirmed": True, "lift_time": 30, "lift_speed": 50,
        "down_time": 1800, "down_speed": 50,
    }, bytes.fromhex("aa050109001e00320807325f55")),
    ({"operation": "calibrate_magnitude", "confirmed": True, "magnitude": "10"}, b"75041000100066"),
    ({
        "operation": "calibrate_leave_bed", "confirmed": True,
        "queen_parameters": "0" * 16, "king_parameters": "0" * 16,
    }, b"74130000000000000000000000000000000078"),
])
async def test_settings_use_the_direct_app_calibration_frames(hass, mock_bleak_client, fields, expected):
    client = mock_bleak_client
    _, controller = await connected(hass, client)
    await ergosportive_services._command(fields)(controller)
    assert _written(client) == [expected]


def test_anti_snore_writes_parameter_offsets_and_app_checksum():
    frame = settings.sensitivity(3, 10, 20, 30, 40)
    assert [frame[i : i + 2] for i in (4, 10, 16, 22, 30, 34)] == [
        b"03", b"0A", b"14", b"28", b"1E", b"B\0",
    ]


@pytest.mark.parametrize(("versions", "params", "write", "clear"), [
    ("8b00000216000001050200", {"wake_action": "zero_g"},
     b"7B0701071E0010020144", b"7B07010000000000007C"),
    ("8b00000217000001050204", {"wake_action": "backrest", "light_effect": "turn_on"},
     b"7B0901071E009002116430001E", b"7B09010000000000000000007A"),
    ("8b00000218000001050205", {"wake_action": "none", "light_effect": "fade_on", "light_duration": 20},
     b"7B0901071E00A002110000148E", b"7B09010000000000000000007A"),
])
async def test_public_alarm_gates_and_writes_selected_slot(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    versions, params, write, clear,
):
    client = mock_bleak_client
    entry, _ = await native(hass, client)
    target = dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, ADDRESS), entry.entry_id)
    assert target is not None
    client.write_gatt_char.reset_mock()

    async def respond(_char, frame, **_kwargs):
        if frame == codec.ANTI_SNORE_QUERY:
            _received(client, bytes.fromhex(versions))

    client.write_gatt_char.side_effect = respond
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {
                "device_id": target.id, "enabled": True, "time": "07:30:00",
                "slot": 1, "weekdays": ["monday"], **params,
            }, blocking=True,
        )
        await hass.services.async_call(
            const.DOMAIN, "set_alarm",
            {"device_id": target.id, "enabled": False, "slot": 1}, blocking=True,
        )
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                const.DOMAIN, "set_alarm", {
                    "device_id": target.id, "enabled": True, "time": "07:30:00",
                    "slot": 1, "wake_action": "none",
                }, blocking=True,
            )
    assert _written(client) == [b"79031602016A", write, clear]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("versions", "write"), [
    ("8b00000216000001050200", b"7B0706071E00800001D1"),
    ("8b00000218000001050205", b"7B0906071E00800001000000CF"),
])
async def test_timed_flat_accepts_selector_value_and_uses_the_sixth_slot(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    monkeypatch, versions, write,
):
    client = mock_bleak_client
    entry, _ = await native(hass, client)
    target = dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, ADDRESS), entry.entry_id)
    assert target is not None
    _received(client, bytes.fromhex(versions))
    client.write_gatt_char.reset_mock()
    monkeypatch.setattr(bed.dt_util, "now", lambda: datetime.fromisoformat("2026-12-05T07:10:00+01:00"))
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, "ergosportive_settings",
            {"device_id": target.id, "operation": "timed_flat", "minutes": "20"},
            blocking=True,
        )
    assert _written(client) == [write]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("layout", "angle_frame"), [
    ("single", "aa050109002500320807325855"),
    ("double", "aa050109002400320807325955"),
])
async def test_public_anti_snore_sends_sensitivity_then_angle_and_fences_clock(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, monkeypatch,
    layout, angle_frame,
):
    client = mock_bleak_client
    entry, coordinator = await native(hass, client)
    target = dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, ADDRESS), entry.entry_id)
    assert target is not None
    monkeypatch.setattr(bed.dt_util, "now", lambda: datetime.fromisoformat("2026-12-05T12:34:56+01:00"))
    client.write_gatt_char.reset_mock()
    timestamps = []

    async def respond(_char, frame, **_kwargs):
        timestamps.append(asyncio.get_running_loop().time())
        if frame.startswith(b"7815"):
            _received(client, bytes.fromhex("8800000000000000000000"))

    client.write_gatt_char.side_effect = respond
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, "ergosportive_settings", {
                "device_id": target.id, "operation": "anti_snore", "level": "low",
                "intensity": 0, "samples": 0, "period": 0, "movement": 0,
                "bed_layout": layout, "head_angle": 10,
            }, blocking=True,
        )
        await hass.async_block_till_done()
    assert _written(client) == [
        b"781501000000000000000000000000000071",
        bytes.fromhex(angle_frame),
        b"7308141A0C05060C2238D9",
    ]
    assert timestamps[1] - timestamps[0] == pytest.approx(2.5)
    _received(client, bytes.fromhex("000006872005" if layout == "single" else "000006872004"))
    assert coordinator.controller_state[bed.SNORE_ANGLE] == 10
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_delayed_calibration_is_not_replayed_after_disconnect(hass, mock_bleak_client):
    client = mock_bleak_client
    _, controller = await connected(hass, client)
    command = b"781501000000000000000000000000000071"
    angle = bytes.fromhex("aa050109002500320807325855")

    async def disconnect(_char, frame, **_kwargs):
        if frame == command:
            controller.on_disconnect()

    client.write_gatt_char.side_effect = disconnect
    with virtual_clock(), pytest.raises(ConnectionError):
        await controller.write_bed_settings((command, angle), delay=2.5)
    assert _written(client) == [command]


async def test_failed_subscription_prevents_settings_write(hass, mock_bleak_client):
    client = mock_bleak_client
    _, controller = await connected(hass, client)
    await controller.stop_notify()
    client.start_notify.side_effect = BleakError("CCCD write failed")
    with pytest.raises(BleakError, match="CCCD"):
        await controller.start_notify()
    with pytest.raises(ConnectionError):
        await controller.write_bed_settings((b"600473653D0185",))
    assert _written(client) == []


async def test_storage_uses_split_state_table(hass, mock_bleak_client):
    client = mock_bleak_client
    _, controller = await connected(hass, client)
    _received(client, bytes.fromhex("8b00000216000001050117"))
    _received(client, bytes.fromhex("90000000000000"))
    await controller.set_storage(True, "left")
    _received(client, bytes.fromhex("90000000000100"))
    await controller.set_storage(False, "right")
    _received(client, bytes.fromhex("90000000000200"))
    await controller.set_storage(True, "left")
    assert _written(client) == [b"600473653D0284", b"600473653D0284"]


@pytest.mark.parametrize(("length", "tag"), [(20, 0x0D), (21, 0x0E)])
async def test_self_diagnosis_publishes_only_completed_connection_flags(
    hass, mock_bleak_client, length, tag,
):
    client = mock_bleak_client
    coordinator, controller = await connected(hass, client)
    incomplete = bytes((0, 0, tag, 0x91, 0x8C)) + bytes(length - 5)
    _received(client, incomplete)
    assert all(coordinator.controller_state[key] is None for key in bed.DIAGNOSIS_KEYS.values())
    _received(client, incomplete[:4] + b"\xDC" + incomplete[5:])
    assert {name: coordinator.controller_state[key] for name, key in bed.DIAGNOSIS_KEYS.items()} == {
        "head_motor": False, "foot_motor": True, "head_massage": False, "foot_massage": True,
    }
    with virtual_clock():
        await controller.run_diagnosis()
    assert _written(client) == [settings.DIAGNOSIS, codec.instruction(0), codec.instruction(0), codec.instruction(0)]
