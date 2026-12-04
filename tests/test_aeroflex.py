"""Exercise Aeroflex setup and motion at the Home Assistant and wire boundaries."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from bleak.backends.device import BLEDevice
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import config_flow, const, coordinator_connection
from custom_components.adjustable_bed.beds.richmat.aeroflex_app import (
    AeroflexController,
    resolve_writer,
)
from custom_components.adjustable_bed.codec.richmat import encode
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.discovery_hints import manifest_matchers
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import get_child
from custom_components.adjustable_bed.pairing_candidates import (
    CONF_PAIR_SELECTION,
    encode_pair_selection,
)
from custom_components.adjustable_bed.profiles.aeroflex import AEROFLEX
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from tests.aeroflex_vectors import MOTION
from tests.form_helpers import form_answers, form_fields, options_of
from tests.hold_lease_wire import leased_hold, virtual_clock
from tests.test_config_flow import _advance_only_progress, _fresh_gate

ADDRESS = "AA:BB:CC:DD:EE:FF"
RIGHT = "AA:BB:CC:DD:EE:01"
NAME = "Base 6BR-1"
RECEIVER = const.CONF_AEROFLEX_CONFIRMED_ADDRESS
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
BED_TYPE = const.BED_TYPE_AEROFLEX
DOMAIN = const.DOMAIN


@pytest.mark.parametrize(("motor", "direction", "button", "hex_frame"), MOTION)
def test_frozen_vectors(motor, direction, button, hex_frame):
    assert encode("nordic", int(hex_frame, 16)) == AEROFLEX.button(button) == bytes.fromhex(hex_frame)


@pytest.mark.parametrize(
    ("name", "uuids", "candidate"),
    [
        ("Base 6BR-1", [SERVICE], True),
        ("6BRM-1", [SERVICE], True),
        ("6BR-device", [], False),
        ("Base 6BR-1", ["0000fee9-0000-1000-8000-00805f9b34fb"], False),
        ("Base 6br-1", [SERVICE], False),
        ("Other", [SERVICE], False),
    ],
)
def test_discovery_suggests_app_without_identifying_receiver(
    mock_bluetooth_service_info, name, uuids, candidate,
):
    info = mock_bluetooth_service_info
    info.name, info.service_uuids = name, uuids
    result = detect_bed_type_detailed(info)
    assert (BED_TYPE in {result.bed_type, *(result.ambiguous_types or ())}) is candidate
    if result.bed_type == BED_TYPE:
        assert result.confidence < 0.5


def test_no_broad_aeroflex_name_matcher():
    assert all(matcher.get("local_name") != "6BR*" for matcher in manifest_matchers())


async def test_shared_6brm_receiver_asks_which_app(
    hass, enable_custom_integrations, mock_bluetooth_service_info,
):
    info = mock_bluetooth_service_info
    info.name, info.service_uuids = "6BRM-1", [SERVICE]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info,
    )

    assert result["step_id"] == "bluetooth_disambiguate"
    choices = options_of(form_fields(result["data_schema"])["bed_type_choice"])
    assert {const.BED_TYPE_RICHMAT, BED_TYPE} <= set(choices)
    hass.config_entries.flow.async_abort(result["flow_id"])


def _receiver(address=ADDRESS, *, name=NAME, service_uuid=SERVICE, properties=("write-without-response",)):
    writer = SimpleNamespace(uuid=WRITE, handle=4, properties=properties, descriptors=[])
    service = SimpleNamespace(uuid=service_uuid, characteristics=[writer])
    client = MagicMock()
    client.address, client.is_connected, client.services = address, True, [service]
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.read_gatt_char = AsyncMock()
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    device = BLEDevice(address, name, details={})
    return client, device, writer


@pytest.mark.parametrize("defect", ["peer", "service", "properties", "duplicate"])
def test_exact_writer_must_be_on_selected_peer_and_under_its_parent_service(defect):
    client, _, writer = _receiver()
    if defect == "peer":
        client.address = RIGHT
    elif defect == "service":
        client.services[0].uuid = "0000ffe0-0000-1000-8000-00805f9b34fb"
    elif defect == "properties":
        writer.properties = ("write",)
    else:
        client.services[0].characteristics.append(writer)
    with pytest.raises(BedNotConnectedError, match="Aeroflex"):
        resolve_writer(client, ADDRESS)


@pytest.fixture
def receivers(monkeypatch, mock_coordinator_connected, mock_async_ble_device_from_address):
    beds = {address: _receiver(address) for address in (ADDRESS, RIGHT)}
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **_: beds[address][1]

    async def sighting(_hass, address, **_kwargs):
        return _fresh_gate("hci0", -55)[0], beds[address][1]

    async def connect(_class, device, _name, **kwargs):
        assert kwargs["use_services_cache"] is False
        client = beds[device.address][0]
        client.is_connected = True
        return client

    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", sighting)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(side_effect=connect))
    monkeypatch.setattr(coordinator_connection, "establish_connection", AsyncMock(side_effect=connect))
    return beds


async def _add_bed(hass, address, layout):
    flows = hass.config_entries.flow
    result = await flows.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow_id = result["flow_id"]
    result = await flows.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
    assert result["step_id"] == "select_app"
    result = await flows.async_configure(flow_id, {const.CONF_BED_TYPE: BED_TYPE})
    if result["step_id"] == "pick_device":
        result = await flows.async_configure(flow_id, {CONF_ADDRESS: "manual"})
    assert result["step_id"] == "manual_entry", result
    result = await flows.async_configure(flow_id, {CONF_ADDRESS: address})
    assert result["step_id"] == "finish_settings", result
    settings = {**form_answers(result), const.CONF_PRODUCT_TYPE: layout}
    result = await flows.async_configure(
        flow_id, {**settings, RECEIVER: "AA:BB:00:00:00:00"},
    )
    assert result["errors"] == {RECEIVER: "aeroflex_address_confirmation"}
    result = await flows.async_configure(flow_id, {**settings, RECEIVER: address.lower()})
    return await _advance_only_progress(hass, result)


async def _finish_setup(hass, result):
    assert result["step_id"] == "verify_connection", result
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    return entry


def _device(hass, entry):
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.unique_id), entry.entry_id)
    assert device is not None
    return device.id


async def _move(hass, device_id, motor, direction, duration=220, **kwargs):
    await hass.services.async_call(
        DOMAIN, "timed_move",
        {"device_id": device_id, "motor": motor, "direction": direction, "duration_ms": duration, **kwargs},
        blocking=True,
    )


async def test_single_setup_qualifies_without_traffic_and_runs_real_cover_and_timed_action(
    hass, enable_custom_integrations, receivers,
):
    client, _, writer = receivers[ADDRESS]
    entry = await _finish_setup(hass, await _add_bed(hass, ADDRESS, "single"))
    assert entry.data[const.CONF_PRODUCT_TYPE] == "single"
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()

    registry = er.async_get(hass)
    cover = registry.async_get_entity_id("cover", DOMAIN, f"{ADDRESS}_head_feet")
    assert cover is not None
    await hass.services.async_call("cover", "close_cover", {"entity_id": cover}, blocking=True)
    client.write_gatt_char.assert_awaited_once_with(writer, b"\x39", response=False)
    client.write_gatt_char.reset_mock()

    with virtual_clock():
        await _move(hass, _device(hass, entry), "back", "up")
    assert client.write_gatt_char.await_args_list == [call(writer, b"\x34", response=False)] * 3
    await hass.services.async_call(
        DOMAIN, "stop_all", {"device_id": _device(hass, entry)}, blocking=True,
    )
    assert client.write_gatt_char.await_count == 3


async def test_wrong_write_role_cannot_finish_setup(hass, enable_custom_integrations, receivers):
    client, _, writer = receivers[ADDRESS]
    writer.properties = ("write",)
    result = await _add_bed(hass, ADDRESS, "single")
    assert result["step_id"] == "verify_connection", result
    assert "retry" in form_answers(result).values()
    assert not hass.config_entries.async_entries(DOMAIN)
    client.write_gatt_char.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


async def _add_double(hass):
    left = await _finish_setup(hass, await _add_bed(hass, ADDRESS, "left"))
    right = await _finish_setup(hass, await _add_bed(hass, RIGHT, "right"))
    flows = hass.config_entries.flow
    result = await flows.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow_id = result["flow_id"]
    result = await flows.async_configure(flow_id, {CONF_ADDRESS: "pair_beds"})
    assert result["step_id"] == "pair_beds"
    result = await flows.async_configure(
        flow_id, {CONF_PAIR_SELECTION: encode_pair_selection(right.entry_id, left.entry_id)},
    )
    assert result["errors"] == {"base": "aeroflex_pair"}
    result = await flows.async_configure(
        flow_id, {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    pair = result["result"]
    runtime = loaded_runtime(hass, pair.entry_id)
    assert runtime is not None
    assert runtime.connection_mode == "sequential"
    return pair


@pytest.mark.parametrize(("side", "partner"), [("left", "right"), ("right", "left")])
async def test_paired_receiver_settings_keep_the_assigned_layout(
    hass, enable_custom_integrations, receivers, side, partner,
):
    pair = await _add_double(hass)
    options = hass.config_entries.options
    menu = await options.async_init(pair.entry_id)
    flow_id = menu["flow_id"]
    form = await options.async_configure(flow_id, {"next_step_id": f"{side}_settings"})
    assert options_of(form_fields(form["data_schema"])[const.CONF_PRODUCT_TYPE]) == [side]

    answers = form_answers(form)
    for layout in ("single", partner):
        with pytest.raises(InvalidData):
            await options.async_configure(flow_id, {**answers, const.CONF_PRODUCT_TYPE: layout})
    result = await options.async_configure(flow_id, answers)
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    await hass.async_block_till_done()
    for paired_side in (side, partner):
        assert get_child(pair.data, paired_side)[const.CONF_PRODUCT_TYPE] == paired_side
    assert pair.state is ConfigEntryState.LOADED


async def test_double_native_pair_moves_only_explicit_side_on_its_sequential_link(
    hass, enable_custom_integrations, receivers,
):
    pair = await _add_double(hass)
    pair_device_id = _device(hass, pair)
    with pytest.raises(ServiceValidationError) as error:
        await _move(hass, pair_device_id, "legs", "down")
    assert error.value.translation_key == "single_command_target_required"

    with virtual_clock():
        await _move(hass, pair_device_id, "legs", "down", side="right")
    left_client, _, left_writer = receivers[ADDRESS]
    right_client, _, writer = receivers[RIGHT]
    left_client.write_gatt_char.assert_not_awaited()
    assert right_client.write_gatt_char.await_args_list == [call(writer, b"\x41", response=False)] * 3
    assert not left_client.is_connected

    right_client.write_gatt_char.reset_mock()
    left_device = dr.async_get(hass).async_get_child_device_by_identifier((DOMAIN, ADDRESS), pair.entry_id)
    assert left_device is not None
    with virtual_clock():
        await _move(hass, left_device.id, "head_feet", "up")
    assert left_client.write_gatt_char.await_args_list == [
        call(left_writer, b"\x38", response=False),
    ] * 3
    right_client.write_gatt_char.assert_not_awaited()
    assert not right_client.is_connected


@pytest.mark.parametrize("end", ["expire", "renew_then_expire", "release", "cancel", "finite"])
async def test_stalled_double_motion_releases_the_selected_link(
    hass, enable_custom_integrations, receivers, end,
):
    pair = await _add_double(hass)
    device_id = _device(hass, pair)
    left, _, _ = receivers[ADDRESS]
    right, _, writer = receivers[RIGHT]
    started = asyncio.Event()
    ended = asyncio.Event()
    unblock = asyncio.Event()

    async def stall(_writer, _frame, *, response):
        started.set()
        try:
            await unblock.wait()
        finally:
            ended.set()

    right.write_gatt_char.side_effect = stall
    lease = {} if end == "finite" else {"hold_owner": "card", "hold_generation": 1}
    with virtual_clock():
        moving = asyncio.create_task(_move(
            hass, device_id, "legs", "down", duration=250, side="right", **lease,
        ))
        try:
            await asyncio.wait_for(started.wait(), 0.15)
            assert right.is_connected
            if end == "renew_then_expire":
                await _move(hass, device_id, "legs", "down", duration=300, side="right", **lease)
                await asyncio.sleep(0.2)
                assert not moving.done()
                assert right.is_connected
                right.write_gatt_char.assert_awaited_once()
            if end in {"release", "cancel"}:
                await asyncio.wait_for(
                    hass.services.async_call(
                        DOMAIN, "stop_all", {
                            "device_id": device_id, "side": "right", **lease,
                            "hold_cancelled": end == "cancel",
                        }, blocking=True,
                    ),
                    0.1,
                )
            await asyncio.sleep(0.2)
            assert moving.done(), "The motion still owned the lane after its deadline or release"
            await moving
            assert ended.is_set(), "The write coroutine must finish before the link is released"
            assert not right.is_connected
            right.write_gatt_char.assert_awaited_once_with(writer, b"\x41", response=False)
            left.write_gatt_char.assert_not_awaited()

            if lease:
                with pytest.raises(ServiceValidationError) as err:
                    await _move(hass, device_id, "legs", "down", duration=250, side="right", **lease)
                assert err.value.translation_key == "hold_ended"

            replacement, device, new_writer = _receiver(RIGHT)
            receivers[RIGHT] = replacement, device, new_writer
            await _move(hass, device_id, "legs", "up", duration=100, side="right")
            await asyncio.sleep(0.15)
            replacement.write_gatt_char.assert_awaited_once_with(new_writer, b"\x36", response=False)
            right.write_gatt_char.assert_awaited_once()
            left.write_gatt_char.assert_not_awaited()
            assert not replacement.is_connected
        finally:
            unblock.set()
            await asyncio.gather(moving, return_exceptions=True)


@pytest.mark.parametrize("end", ["stop", "expire"])
async def test_hold_has_70ms_cadence_and_timer_only_release(end):
    wire = await leased_hold(
        "aeroflex", lambda controller: controller.move_head_up(), end_after_s=0.3, end=end,
    )
    assert [(write.at_ms, write.data.hex()) for write in wire.held] == [
        (70, "34"), (140, "34"), (210, "34"), (280, "34"),
    ]
    assert not wire.after


@pytest.mark.parametrize(
    ("leased", "renew", "expected_ms"),
    [(False, False, [70]), (True, False, [70]), (True, True, [70, 281])],
    ids=["finite", "lease", "renewed-lease"],
)
async def test_double_refresh_checks_the_deadline_before_the_timer_callback(
    hass, enable_custom_integrations, receivers, leased, renew, expected_ms,
):
    pair = await _add_double(hass)
    device_id = _device(hass, pair)
    left, _, _ = receivers[ADDRESS]
    right, _, writer = receivers[RIGHT]
    submitted = asyncio.Event()
    writes_ms: list[int] = []
    lease = {"hold_owner": "card", "hold_generation": 1} if leased else {}

    with virtual_clock() as clock:
        clock.begin_phase()

        async def write(_writer, _frame, *, response):
            writes_ms.append(round(clock.elapsed * 1000))
            if not submitted.is_set():
                submitted.set()
                await asyncio.sleep(0.171)
                # Finish the backend await after the deadline, with the
                # expiry callback still waiting for its turn on the loop.
                clock.advance_to(clock.now + 0.04)

        right.write_gatt_char.side_effect = write
        moving = asyncio.create_task(_move(
            hass, device_id, "legs", "down", duration=250, side="right", **lease,
        ))
        try:
            await asyncio.wait_for(submitted.wait(), 0.15)
            if renew:
                await _move(hass, device_id, "legs", "down", duration=250, side="right", **lease)
            await moving
        finally:
            if not moving.done():
                moving.cancel()
                await asyncio.gather(moving, return_exceptions=True)

    assert writes_ms == expected_ms
    assert right.write_gatt_char.await_args_list == [
        call(writer, b"\x41", response=False),
    ] * len(expected_ms)
    left.write_gatt_char.assert_not_awaited()
    assert not right.is_connected


async def test_release_before_first_tick_has_no_traffic():
    wire = await leased_hold(
        "aeroflex", lambda controller: controller.move_head_up(), end_after_s=0.03, end="stop",
    )
    assert not wire.held
    assert not wire.after


async def test_hold_runs_at_most_the_258_periodic_dispatches_in_the_app():
    wire = await leased_hold(
        "aeroflex", lambda controller: controller.move_head_up(), end_after_s=30, end="expire",
    )
    assert len(wire.held) == 258
    assert wire.held[-1].at_ms == 18_060
    assert not wire.after


async def test_motion_refresh_cannot_move_to_a_replacement_client():
    client, _, writer = _receiver()
    replacement, _, _ = _receiver(RIGHT)
    coordinator = MagicMock(
        address=ADDRESS, client=client, entry=SimpleNamespace(data={RECEIVER: ADDRESS}),
    )
    coordinator.cancel_command.is_set.return_value = False
    controller = AeroflexController(coordinator)
    client.write_gatt_char.side_effect = lambda *_args, **_kwargs: setattr(
        coordinator, "client", replacement,
    )
    with virtual_clock(), pytest.raises(ConnectionError, match="previous BLE connection"):
        await controller.write_command(b"\x34", repeat_count=3)
    client.write_gatt_char.assert_awaited_once_with(writer, b"\x34", response=False)
    replacement.write_gatt_char.assert_not_awaited()
