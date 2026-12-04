"""SIALIY setup and per-connection GATT selection."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.const import CONF_ADDRESS

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.keeson.sialiy import SialiyController
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.setup_operation import OperationOutcome
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _fresh_gate
from tests.test_ore_comfort_bed import ADDRESS, _char, _controller

APP = const.KEESON_VARIANT_SIALIY


def _split_services(*, last_properties: list[str]) -> list[SimpleNamespace]:
    return [
        SimpleNamespace(uuid="0000ffe5-0000-1000-8000-00805f9b34fb", characteristics=[
            _char(const.KEESON_BASE_WRITE_CHAR_UUID, ["write-without-response"]),
            _char(const.KEESON_BASE_NOTIFY_CHAR_UUID, ["notify"]),
        ]),
        SimpleNamespace(uuid="0000abcd-0000-1000-8000-00805f9b34fb", characteristics=[
            _char(const.KEESON_BASE_NOTIFY_CHAR_UUID, ["read"]),
        ]),
        SimpleNamespace(uuid="0000abce-0000-1000-8000-00805f9b34fb", characteristics=[
            _char(const.KEESON_BASE_WRITE_CHAR_UUID, last_properties),
        ]),
    ]


@pytest.mark.parametrize(("peer", "properties", "receive_role", "admitted"), [
    (ADDRESS, ["write"], True, True),
    (ADDRESS, ["read"], True, False),
    (ADDRESS, ["write"], False, False),
    ("AA:BB:CC:DD:EE:01", ["write"], True, False),
])
async def test_manual_setup_checks_the_selected_app_endpoint_without_control_writes(
    hass, monkeypatch, enable_custom_integrations, mock_bleak_client,
    peer, properties, receive_role, admitted,
):
    assert {row["value"]: row["label"] for row in get_bed_type_options()}["keeson:sialiy"] == "SIALIY app"
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    progress = AsyncMock(return_value={"type": "progress"})
    monkeypatch.setattr(flow, "async_step_setup_progress", progress)
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "keeson:sialiy"})
    form = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert form["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions({const.CONF_MOTOR_COUNT: "4"})
    await finish_new_bed(flow, result)
    progress.assert_awaited_once()
    assert flow._pending_entry[const.CONF_MOTOR_COUNT] == 4
    assert flow._pending_entry[const.CONF_PROTOCOL_VARIANT] == APP

    freshness, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    mock_bleak_client.address = peer
    mock_bleak_client.services = _split_services(last_properties=properties)
    if not receive_role:
        mock_bleak_client.services[0].characteristics.pop()
        mock_bleak_client.services[1].characteristics.clear()
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(freshness, device)),
    )
    establish = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)

    async def disconnect() -> None:
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    flow._async_start_probe_operation()
    probe_result = await flow._async_probe_worker()
    assert probe_result.outcome == (
        OperationOutcome.SUCCESS if admitted else OperationOutcome.CONNECTION_FAILED
    )
    assert establish.await_args.kwargs["use_services_cache"] is False
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.disconnect.assert_awaited_once()
    create = AsyncMock(return_value={"type": "create_entry"})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    flow.operation.result = probe_result
    assert (await flow.async_step_verify_connection())["step_id"] == "verify_connection"
    if admitted:
        assert (await flow.async_step_verify_connection({}))["type"] == "create_entry"
        create.assert_awaited_once()
    else:
        result = await flow.async_step_verify_connection({"action": "finish"})
        assert result["type"] == "form"
        create.assert_not_awaited()


@pytest.mark.parametrize(("properties", "response"), [
    (["write"], True),
    (["write-without-response"], False),
    (["write", "write-without-response"], False),
])
async def test_last_writer_across_services_uses_android_default(
    hass, mock_coordinator_connected, mock_bleak_client, properties, response,
):
    controller = await _controller(hass, mock_bleak_client, APP, motor_count=4)
    assert isinstance(controller, SialiyController)
    services = _split_services(last_properties=properties)
    mock_bleak_client.services = services
    await controller.async_on_connect(SimpleNamespace(
        client=mock_bleak_client, address=ADDRESS, is_current=lambda: True,
    ))
    with virtual_clock():
        await controller.preset_memory(1)
        await controller.stop_all()
    writer = services[-1].characteristics[0]
    assert mock_bleak_client.write_gatt_char.await_args_list == [
        call(writer, bytes.fromhex("e5fe1601000008fd"), response=response),
        call(writer, bytes.fromhex("e5fe160000000006"), response=response),
    ]
    mock_bleak_client.start_notify.assert_not_awaited()


async def test_delayed_release_cannot_write_to_a_replacement_link(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch,
):
    controller = await _controller(hass, mock_bleak_client, APP)
    assert isinstance(controller, SialiyController)
    session = SimpleNamespace(client=mock_bleak_client, address=ADDRESS, is_current=lambda: True)

    async def replace_link(_delay: float) -> None:
        controller.on_disconnect()
        mock_bleak_client.services = _split_services(last_properties=["write"])
        await controller.async_on_connect(session)

    monkeypatch.setattr(asyncio, "sleep", replace_link)
    with pytest.raises(BedNotConnectedError) as exc_info:
        await controller.stop_all()
    assert exc_info.value.translation_key == "bed_stop_unconfirmed"
    mock_bleak_client.write_gatt_char.assert_not_awaited()

    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_cancelled_hold_still_delivers_release_stop(
    hass, mock_coordinator_connected, mock_bleak_client,
):
    controller = await _controller(hass, mock_bleak_client, APP, motor_count=4)
    assert isinstance(controller, SialiyController)
    services = _split_services(last_properties=["write"])
    mock_bleak_client.services = services
    await controller.async_on_connect(SimpleNamespace(
        client=mock_bleak_client, address=ADDRESS, is_current=lambda: True,
    ))
    gate = asyncio.Event()
    writes: list[bytes] = []

    async def write(_char, data: bytes, *, response: bool) -> None:
        writes.append(bytes(data))
        if len(writes) == 1:
            await gate.wait()

    mock_bleak_client.write_gatt_char.side_effect = write
    task = asyncio.create_task(controller.move_back_up())
    for _ in range(5):
        await asyncio.sleep(0)
    task.cancel()
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert writes[-1] == bytes.fromhex("e5fe160000000006")
