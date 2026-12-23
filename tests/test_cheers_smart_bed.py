"""Frozen CHEERS storage lift vectors, setup and same-link release."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.cheers_smart_bed import CheersSmartBedController
from custom_components.adjustable_bed.codec import ascii_io as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_CHEERS_SMART_BED,
    CONF_BED_TYPE,
    CONF_MOTOR_COUNT,
    CONF_PAIR_ID,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import bed_type_choice, detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles import cheers_smart_bed as app
from custom_components.adjustable_bed.services import async_register_services
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import form_fields, options_of, start_new_bed, suggested
from tests.hold_lease_wire import Write, leased_hold, virtual_clock
from tests.test_config_flow import _fresh_gate, _patch_gate
from tests.test_detection import _make_service_info

VECTORS = json.loads((Path(__file__).parent / "fixtures/cheers_smart_bed_vectors.json").read_text())
WIRE = {row["action"]: bytes.fromhex(row["expected_bytes"]) for row in VECTORS}
ADDRESS = "AA:BB:CC:DD:EE:86"


@pytest.mark.parametrize("row", VECTORS, ids=[row["id"] for row in VECTORS])
def test_frozen_edge(row):
    direction = "up" if row["action"].startswith("raise") else "down"
    pressed = row["action"].endswith("_press")
    assert codec.output(direction, active=pressed) == bytes.fromhex(row["expected_bytes"])
    assert app.WRITE_UUID[4:8].upper() == row["characteristic_short"]
    delay = app.PRESS_DELAY_MS[direction] if pressed else app.RELEASE_DELAY_MS
    assert [delay] == row["delays_ms"]


@pytest.mark.parametrize(
    ("name", "candidate"),
    [
        ("MW-ZNC-01", True),
        ("E104-BT01", True),
        ("MANWAH-01", True),
        ("manwah-01", False),
        ("012", True),
        ("0120", False),
        ("mw-znc-01", False),
        ("Unknown", False),
    ],
)
def test_weak_picker_names(name, candidate):
    result = detect_bed_type_detailed(_make_service_info(name=name))
    assert (
        BED_TYPE_CHEERS_SMART_BED in (result.bed_type, *(result.ambiguous_types or ()))
    ) is candidate
    if result.bed_type == BED_TYPE_CHEERS_SMART_BED:
        assert result.confidence == 0.3


async def test_manual_setup_with_no_advertisement(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, "typed", BED_TYPE_CHEERS_SMART_BED, address=ADDRESS)
    assert form["step_id"] == "profile_questions"
    assert options_of(form_fields(form["data_schema"])[CONF_PRODUCT_TYPE]) == list(app.MOVING_PARTS)
    assert suggested(form, CONF_PRODUCT_TYPE) is None
    finish = await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: app.STORAGE_PLATFORM})
    assert finish["step_id"] == "finish_settings"
    with patch.object(flow, "_verification_possible", return_value=False):
        entry = await flow.async_step_finish_settings({})
    assert entry["type"] is FlowResultType.CREATE_ENTRY
    assert entry["data"][CONF_ADDRESS] == ADDRESS
    assert entry["data"][CONF_BED_TYPE] == BED_TYPE_CHEERS_SMART_BED
    assert entry["data"][CONF_PRODUCT_TYPE] == app.STORAGE_PLATFORM
    assert entry["data"][CONF_MOTOR_COUNT] == 1


@pytest.mark.parametrize("writable", [True, False])
async def test_setup_probe_validates_gatt_without_traffic(hass, writable):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    client, _ = make_client(("write",) if writable else ("read",))
    await start_new_bed(flow, "typed", BED_TYPE_CHEERS_SMART_BED, address=ADDRESS)
    await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: app.STORAGE_PLATFORM})
    with (
        patch.object(flow, "_verification_possible", return_value=True),
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
        patch(
            "custom_components.adjustable_bed.config_flow.read_ble_device_info", AsyncMock()
        ) as read_info,
    ):
        progress = await flow.async_step_finish_settings({})
        assert progress["type"] is FlowResultType.SHOW_PROGRESS
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
        result = await flow.async_step_verify_connection()
    assert result["step_id"] == "verify_connection"
    report = flow.operation.result.payload
    assert report.connected is writable
    assert report.cheers_smart_bed_writer_valid is writable
    if writable:
        assert report.writable_count == 1
    read_info.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


def make_client(
    properties=("write-without-response",), *, address=ADDRESS, service=app.SERVICE_UUID
):
    writer = SimpleNamespace(uuid=app.WRITE_UUID, handle=3, properties=properties)
    client = MagicMock(
        address=address,
        is_connected=True,
        services=[SimpleNamespace(uuid=service, characteristics=[writer])],
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        read_gatt_char=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client, writer


async def make_controller(
    hass, client, moving_part=app.STORAGE_PLATFORM, *, address=ADDRESS, variant="auto"
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: address,
            CONF_BED_TYPE: BED_TYPE_CHEERS_SMART_BED,
            CONF_PRODUCT_TYPE: moving_part,
            CONF_PROTOCOL_VARIANT: variant,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    controller = await create_controller(coordinator, BED_TYPE_CHEERS_SMART_BED, variant, None)
    assert isinstance(controller, CheersSmartBedController)
    coordinator._controller = controller
    coordinator._client = client
    session = SimpleNamespace(client=client, address=address, is_current=lambda: True)
    return coordinator, controller, session


async def connect(controller, session):
    """Open the session and set its unlock frame aside; test_every_app_unlocks_the_bed has it."""
    write = session.client.write_gatt_char
    session.client.write_gatt_char = AsyncMock()
    with virtual_clock():
        await controller.async_on_connect(session)
    session.client.write_gatt_char = write


@pytest.mark.parametrize(
    ("variant", "wait"), [("auto", 1.2), (app.STORAGE_101, 1.0), (app.FIVE_STAR, 1.2)]
)
async def test_every_app_unlocks_the_bed_on_every_connection(hass, variant, wait):
    client, writer = make_client()
    coordinator, controller, session = await make_controller(hass, client, variant=variant)
    try:
        for _ in range(2):
            with virtual_clock():
                started = asyncio.get_running_loop().time()
                await controller.async_on_connect(session)
                assert asyncio.get_running_loop().time() - started == pytest.approx(wait)
        assert client.write_gatt_char.await_args_list == [
            call(writer, b"AT+AUTH=123456", response=False)
        ] * 2
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("properties", "response"),
    [
        (("write",), True),
        (("write-without-response",), False),
        (("write", "write-without-response"), False),
    ],
)
async def test_tap_uses_scoped_writer_and_android_default(hass, properties, response):
    client, writer = make_client(properties)
    coordinator, controller, session = await make_controller(hass, client, app.BED_MOVEMENT)
    (motor,) = controller.motor_control_specs
    assert motor.translation_key == app.BED_MOVEMENT
    assert not controller.supports_position_feedback
    try:
        await connect(controller, session)
        client.read_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()
        with virtual_clock():
            await motor.open_fn(controller)
            await motor.close_fn(controller)
        assert client.write_gatt_char.await_args_list == [
            call(writer, WIRE[key], response=response)
            for key in ("raise_press", "raise_release", "lower_press", "lower_release")
        ]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("bad_gatt", ["wrong_service", "read_only", "duplicate", "wrong_address"])
async def test_writer_must_belong_to_selected_receiver_and_service(hass, bad_gatt):
    client, writer = make_client()
    match bad_gatt:
        case "wrong_service":
            client.services[0].uuid = "0000fff1-0000-1000-8000-00805f9b34fb"
        case "read_only":
            writer.properties = ["notify", "read"]
        case "duplicate":
            client.services[0].characteristics.append(writer)
        case "wrong_address":
            client.address = "AA:BB:CC:DD:EE:87"
    coordinator, controller, session = await make_controller(hass, client)
    try:
        with pytest.raises(BedNotConnectedError) as err:
            await controller.async_on_connect(session)
        assert err.value.translation_key == "cheers_smart_bed_writer"
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("variant", ["auto", app.FIVE_STAR])
async def test_stop_fences_submitted_press_and_idle_stop_is_write_free(hass, variant):
    client, writer = make_client()
    coordinator, controller, session = await make_controller(hass, client, variant=variant)
    pressed = asyncio.Event()
    settle_press = asyncio.Event()

    async def write(_writer, frame, *, response):
        if frame == WIRE["lower_press"]:
            pressed.set()
            await settle_press.wait()

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            await controller.async_on_connect(session)
        client.write_gatt_char.reset_mock()
        with (
            virtual_clock(),
            patch.object(
                coordinator, "async_ensure_connected", AsyncMock(return_value=True)
            ) as ensure,
        ):
            movement = asyncio.create_task(
                coordinator.async_execute_controller_command(
                    lambda ctrl: ctrl.hold_control("lift_down", 10000)
                )
            )
            await pressed.wait()
            stop = coordinator.admit_stop_command()
            await asyncio.sleep(0)
            assert not stop.done()
            client.write_gatt_char.assert_awaited_once()
            settle_press.set()
            await stop
            await asyncio.gather(movement, return_exceptions=True)
            await coordinator.async_stop_command()
        ensure.assert_awaited_once()
        assert client.write_gatt_char.await_args_list == [
            call(writer, WIRE["lower_press"], response=False),
            call(writer, WIRE["lower_release"], response=False),
        ]
    finally:
        await coordinator.async_shutdown()


async def test_presubmit_cancel_sends_neither_edge(hass):
    client, _ = make_client()
    coordinator, controller, session = await make_controller(hass, client)
    try:
        await connect(controller, session)
        with virtual_clock():
            async with controller.ble_lock:
                movement = asyncio.create_task(controller.hold_control("lift_down", 1000))
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                coordinator.cancel_command.set()
            await movement
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


async def test_replacement_link_never_receives_old_release(hass):
    client, writer = make_client()
    coordinator, controller, session = await make_controller(hass, client)
    replacement, _ = make_client()

    async def write(_writer, frame, *, response):
        assert frame == WIRE["raise_press"]
        coordinator._client = replacement
        coordinator.cancel_command.set()

    client.write_gatt_char.side_effect = write
    try:
        await connect(controller, session)
        with virtual_clock(), pytest.raises(ConnectionError):
            await controller.hold_control("lift_up", 5000)
        replacement.write_gatt_char.assert_not_awaited()
        client.write_gatt_char.assert_awaited_once_with(writer, WIRE["raise_press"], response=False)
    finally:
        await coordinator.async_shutdown()


async def test_ambiguous_press_still_releases_and_failed_release_fences_motion(hass):
    client, writer = make_client()
    coordinator, controller, session = await make_controller(hass, client)
    client.write_gatt_char.side_effect = [BleakError("press failed"), BleakError("release failed")]
    try:
        await connect(controller, session)
        with virtual_clock():
            with pytest.raises(BleakError, match="press failed"):
                await controller.hold_control("lift_up", 1000)
            with pytest.raises(HomeAssistantError) as err:
                await controller.hold_control("lift_down", 1000)
        assert err.value.translation_key == "bed_stop_unconfirmed"
        assert client.write_gatt_char.await_args_list == [
            call(writer, WIRE["raise_press"], response=False),
            call(writer, WIRE["raise_release"], response=False),
        ]
    finally:
        await coordinator.async_shutdown()


async def test_lease_expiry_releases_once_without_refresh():
    wire = await leased_hold(
        BED_TYPE_CHEERS_SMART_BED,
        lambda ctrl: ctrl.hold_control("lift_up", 250),
        end_after_s=0.6,
        end="expire",
    )
    assert wire.held == (Write(100, WIRE["raise_press"]),)
    assert wire.after == (Write(700, WIRE["raise_release"]),)


def register_target(hass, coordinator, identifier):
    hass.data.setdefault(DOMAIN, {})[coordinator.entry.entry_id] = coordinator
    coordinator.entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=coordinator.entry.entry_id,
        identifiers={(DOMAIN, identifier)},
    )

    async def invoke(action, **fields):
        await hass.services.async_call(
            DOMAIN,
            action,
            {"device_id": [device.id], **fields},
            blocking=True,
        )

    return invoke


def register_sequential_pair(hass, left, right):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=build_pair_entry_data(left.entry.data, right.entry.data, name="A86 pair"),
    )
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass,
        entry,
        {"left": left, "right": right},
        connection_mode=PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    return pair, register_target(hass, pair, entry.data[CONF_PAIR_ID])


@pytest.fixture
async def registered_runtime(hass):
    client, writer = make_client()
    coordinator, controller, session = await make_controller(hass, client)
    await connect(controller, session)
    await async_register_services(hass)
    invoke = register_target(hass, coordinator, ADDRESS)

    try:
        with patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)):
            yield coordinator, client, writer, invoke
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("action", "fields", "hold_seconds"),
    [
        ("hold_control", {"control": "lift_down", "duration": 0.75}, 0.75),
        ("timed_move", {"motor": "lift", "direction": "down", "duration_ms": 750}, 0.75),
        ("hold_control", {"control": "lift_down", "duration": 20}, 10),
    ],
)
async def test_registered_dashboard_hold_expires_and_restores_same_output(
    registered_runtime,
    action,
    fields,
    hold_seconds,
):
    _, client, writer, invoke = registered_runtime
    times = []

    async def timestamp(_writer, _frame, *, response):
        times.append(asyncio.get_running_loop().time())

    client.write_gatt_char.side_effect = timestamp
    with virtual_clock():
        await invoke(action, **fields, hold_owner="card", hold_generation=1)
    assert client.write_gatt_char.await_args_list == [
        call(writer, WIRE["lower_press"], response=False),
        call(writer, WIRE["lower_release"], response=False),
    ]
    assert times[1] - times[0] == pytest.approx(hold_seconds + 0.1)


async def test_registered_finite_hold_still_rejects_out_of_range_duration(registered_runtime):
    _, client, _, invoke = registered_runtime
    with pytest.raises(ServiceValidationError) as err:
        await invoke("hold_control", control="lift_down", duration=10.001)
    assert err.value.translation_key == "cheers_smart_bed_hold_duration"
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("retry_fails", [False, True])
async def test_registered_stop_retries_failed_release_on_original_link(
    registered_runtime,
    retry_fails,
):
    _, client, writer, invoke = registered_runtime
    client.write_gatt_char.side_effect = [
        None,
        BleakError("release failed"),
        *([BleakError("retry failed")] if retry_fails else []),
        None,
    ]
    with virtual_clock():
        with pytest.raises(HomeAssistantError):
            await invoke("hold_control", control="lift_down", duration=0.25)
        if retry_fails:
            with pytest.raises(HomeAssistantError) as err:
                await invoke("stop_all")
            assert err.value.translation_key == "bed_stop_unconfirmed"
        await invoke("stop_all")
        await invoke("stop_all")
        client.write_gatt_char.side_effect = None
        await invoke("hold_control", control="lift_up", duration=0.25)
    assert client.write_gatt_char.await_args_list == [
        call(writer, WIRE["lower_press"], response=False),
        *[call(writer, WIRE["lower_release"], response=False)] * (3 if retry_fails else 2),
        call(writer, WIRE["raise_press"], response=False),
        call(writer, WIRE["raise_release"], response=False),
    ]


async def test_registered_stop_reports_unconfirmed_after_original_link_is_lost(registered_runtime):
    coordinator, client, writer, invoke = registered_runtime
    client.write_gatt_char.side_effect = [None, BleakError("release failed")]
    with virtual_clock():
        with pytest.raises(HomeAssistantError):
            await invoke("hold_control", control="lift_down", duration=0.25)

        original = coordinator.controller
        original.on_disconnect()
        client.is_connected = False
        coordinator._client = coordinator._controller = None
        coordinator._position_connection_generation += 1
        with pytest.raises(HomeAssistantError) as offline_err:
            await invoke("stop_all")
        assert offline_err.value.translation_key == "bed_stop_unconfirmed"

        replacement, _ = make_client()
        controller = await create_controller(coordinator, BED_TYPE_CHEERS_SMART_BED, "auto", None)
        coordinator._client = replacement
        coordinator._controller = controller
        await connect(
    controller,
            SimpleNamespace(client=replacement, address=ADDRESS, is_current=lambda: True)
        )
        with pytest.raises(HomeAssistantError) as replacement_err:
            await invoke("stop_all")
        assert replacement_err.value.translation_key == "bed_stop_unconfirmed"
        replacement.write_gatt_char.assert_not_awaited()

    assert client.write_gatt_char.await_args_list == [
        call(writer, WIRE["lower_press"], response=False),
        call(writer, WIRE["lower_release"], response=False),
    ]


async def test_registered_replacement_motion_cannot_supersede_original_unconfirmed_release(
    registered_runtime,
):
    coordinator, client, writer, invoke = registered_runtime
    client.write_gatt_char.side_effect = [None, BleakError("original release failed")]
    with virtual_clock():
        with pytest.raises(HomeAssistantError):
            await invoke("hold_control", control="lift_down", duration=0.25)
        await coordinator.async_disconnect()
        with (
            patch.object(coordinator, "async_ensure_connected", AsyncMock()) as ensure,
            pytest.raises(HomeAssistantError) as offline_err,
        ):
            await invoke("hold_control", control="lift_up", duration=0.25)
        assert offline_err.value.translation_key == "bed_stop_unconfirmed"
        ensure.assert_not_awaited()

        replacement, _ = make_client()
        replacement.write_gatt_char.side_effect = [
            None,
            BleakError("replacement release failed"),
            None,
        ]
        controller = await create_controller(coordinator, BED_TYPE_CHEERS_SMART_BED, "auto", None)
        coordinator._client = replacement
        coordinator._controller = controller
        await connect(
    controller,
            SimpleNamespace(client=replacement, address=ADDRESS, is_current=lambda: True)
        )

        with pytest.raises(HomeAssistantError) as movement_err:
            await invoke("hold_control", control="lift_up", duration=0.25)
        with pytest.raises(HomeAssistantError) as stop_err:
            await invoke("stop_all")
        assert stop_err.value.translation_key == "bed_stop_unconfirmed"
        assert movement_err.value.translation_key == "bed_stop_unconfirmed"

    replacement.write_gatt_char.assert_not_awaited()
    assert client.write_gatt_char.await_args_list == [
        call(writer, WIRE["lower_press"], response=False),
        call(writer, WIRE["lower_release"], response=False),
    ]


async def test_registered_sequential_pair_stop_reports_lost_side_and_retries_live_peer(
    hass,
    registered_runtime,
):
    left, client, writer, invoke_left = registered_runtime
    client.write_gatt_char.side_effect = [None, BleakError("left release failed")]
    with virtual_clock():
        with pytest.raises(HomeAssistantError):
            await invoke_left("hold_control", control="lift_down", duration=0.25)
        await left.async_disconnect()

        address = "AA:BB:CC:DD:EE:87"
        peer, peer_writer = make_client(address=address)
        right, ctrl, session = await make_controller(hass, peer, address=address)
        try:
            await connect(ctrl, session)
            invoke_right = register_target(hass, right, address)
            peer.write_gatt_char.side_effect = [None, BleakError("right release failed"), None]
            with (
                patch.object(right, "async_ensure_connected", AsyncMock(return_value=True)),
                pytest.raises(HomeAssistantError),
            ):
                await invoke_right("hold_control", control="lift_up", duration=0.25)

            _, invoke_pair = register_sequential_pair(hass, left, right)
            with (
                patch.object(left, "async_connect", AsyncMock()) as left_connect,
                patch.object(right, "async_connect", AsyncMock()) as right_connect,
                pytest.raises(PairedSideError) as stop_err,
            ):
                await invoke_pair("stop_all")
            assert set(stop_err.value.side_errors) == {"left"}
            assert stop_err.value.side_errors["left"].translation_key == "bed_stop_unconfirmed"
            left_connect.assert_not_awaited()
            right_connect.assert_not_awaited()
            assert peer.write_gatt_char.await_args_list == [
                call(peer_writer, WIRE["raise_press"], response=False),
                call(peer_writer, WIRE["raise_release"], response=False),
                call(peer_writer, WIRE["raise_release"], response=False),
            ]
        finally:
            await right.async_shutdown()

    assert client.write_gatt_char.await_args_list == [
        call(writer, WIRE["lower_press"], response=False),
        call(writer, WIRE["lower_release"], response=False),
    ]


@pytest.mark.parametrize("link_lost", [True, False])
async def test_registered_sequential_stop_settles_submitted_directional_press(
    hass,
    registered_runtime,
    link_lost,
):
    left, client, writer, _ = registered_runtime
    address = "AA:BB:CC:DD:EE:87"
    peer, _ = make_client(address=address)
    right, right_controller, session = await make_controller(hass, peer, address=address)
    await connect(right_controller, session)
    peer.is_connected = False
    pair, invoke = register_sequential_pair(hass, left, right)

    submitted, finish_press = asyncio.Event(), asyncio.Event()
    tasks = []

    async def write(_writer, frame, *, response):
        if frame == WIRE["lower_press"]:
            submitted.set()
            await finish_press.wait()

    client.write_gatt_char.side_effect = write
    try:
        with (
            virtual_clock(),
            patch.object(left, "_auto_reconnect_enabled", return_value=False),
            patch.object(left, "async_connect", AsyncMock(return_value=True)) as left_connect,
            patch.object(right, "async_connect", AsyncMock()) as right_connect,
            patch.object(
                right_controller, "stop_all", wraps=right_controller.stop_all
            ) as peer_stop,
        ):
            moving = asyncio.create_task(
                invoke(
                    "hold_control",
                    side="left",
                    control="lift_down",
                    duration=0.75,
                    hold_owner="card",
                    hold_generation=1,
                )
            )
            tasks.append(moving)
            await asyncio.wait_for(submitted.wait(), 1)
            if link_lost:
                client.is_connected = False
                left._on_disconnect(client)
                peer.is_connected = True
            assert not left.has_failed_hold_release
            left_connect.reset_mock()
            prepare_calls = left.async_ensure_connected.await_count

            stop = asyncio.create_task(invoke("stop_all"))
            tasks.append(stop)
            await asyncio.wait((stop,), timeout=0.05)
            completed_before_cleanup = stop.done()
            finish_press.set()
            result, _ = await asyncio.gather(stop, moving, return_exceptions=True)

            if link_lost:
                assert isinstance(result, PairedSideError)
                assert set(result.side_errors) == {"left"}
                assert result.side_errors["left"].translation_key == "bed_stop_unconfirmed"
                peer_stop.assert_awaited_once()
                assert left.has_failed_hold_release
            else:
                assert result is None
                peer_stop.assert_not_awaited()
                assert not left.has_failed_hold_release
            assert not completed_before_cleanup
            left_connect.assert_not_awaited()
            right_connect.assert_not_awaited()
            assert left.async_ensure_connected.await_count == prepare_calls

            if link_lost:
                with pytest.raises(PairedSideError) as repeated:
                    await invoke("stop_all", side="left")
                assert repeated.value.side_errors["left"].translation_key == "bed_stop_unconfirmed"
                left_connect.assert_not_awaited()
            else:
                new_client, new_writer = make_client()
                controller = await create_controller(
                    left,
                    BED_TYPE_CHEERS_SMART_BED,
                    "auto",
                    None,
                )
                left._client = new_client
                left._controller = controller
                await connect(
    controller,
                    SimpleNamespace(client=new_client, address=ADDRESS, is_current=lambda: True)
                )
                await invoke("hold_control", side="left", control="lift_up", duration=0.25)
                assert new_client.write_gatt_char.await_args_list == [
                    call(new_writer, WIRE["raise_press"], response=False),
                    call(new_writer, WIRE["raise_release"], response=False),
                ]

        expected = [call(writer, WIRE["lower_press"], response=False)]
        if not link_lost:
            expected.append(call(writer, WIRE["lower_release"], response=False))
        assert client.write_gatt_char.await_args_list == expected
        peer.write_gatt_char.assert_not_awaited()
    finally:
        finish_press.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pair.async_shutdown()


@pytest.mark.parametrize(
    "row",
    json.loads((Path(__file__).parent / "fixtures/cheers_storage_101_vectors.json").read_text()),
    ids=lambda row: row["id"],
)
def test_frozen_101_write(row):
    action = row["id"].removeprefix("P1-")
    if action == "AUTH":
        frame = codec.initialize()
    else:
        name, _, suffix = action.partition("-")
        frame = codec.output(name.lower(), active=suffix != "RELEASE")
    assert frame == bytes.fromhex(row["expected_bytes"])


async def test_101_setup_selects_storage_platform(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    choice = bed_type_choice(BED_TYPE_CHEERS_SMART_BED, app.STORAGE_101)
    form = await start_new_bed(flow, "typed", choice, address=ADDRESS)
    assert form["step_id"] == "finish_settings"
    with patch.object(flow, "_verification_possible", return_value=False):
        entry = await flow.async_step_finish_settings({})
    assert entry["type"] is FlowResultType.CREATE_ENTRY, entry
    assert entry["data"][CONF_PROTOCOL_VARIANT] == app.STORAGE_101
    assert entry["data"][CONF_PRODUCT_TYPE] == app.STORAGE_PLATFORM


async def test_101_initializes_before_immediate_press_and_releases_on_the_same_link(hass):
    client, writer = make_client(("write", "write-without-response"))
    coordinator, controller, session = await make_controller(hass, client, variant=app.STORAGE_101)
    times = []

    async def timestamp(_writer, _frame, *, response):
        times.append(asyncio.get_running_loop().time())

    client.write_gatt_char.side_effect = timestamp
    try:
        with virtual_clock():
            start = asyncio.get_running_loop().time()
            await controller.async_on_connect(session)
            await controller.hold_control("lift_up", 250)
        assert [t - start for t in times] == pytest.approx([1, 1, 1.35])
        assert client.write_gatt_char.await_args_list == [
            call(writer, codec.initialize(), response=False),
            call(writer, WIRE["raise_press"], response=False),
            call(writer, WIRE["raise_release"], response=False),
        ]
        assert controller.loggable_hex(codec.initialize()) == "**REDACTED**"
        client.start_notify.assert_not_called()
        client.read_gatt_char.assert_not_called()
    finally:
        await coordinator.async_shutdown()


async def test_101_initializer_failure_or_lost_link_cannot_admit_movement(hass):
    client, writer = make_client(("write",))
    coordinator, controller, session = await make_controller(hass, client, variant=app.STORAGE_101)
    try:
        client.write_gatt_char.side_effect = BleakError("initialization failed")
        with virtual_clock(), pytest.raises(BleakError):
            await controller.async_on_connect(session)
        with pytest.raises(BedNotConnectedError):
            await controller.hold_control("lift_down", 250)
        client.write_gatt_char.assert_awaited_once_with(writer, codec.initialize(), response=True)

        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = None
        old_session = asyncio.Event()

        async def replace_link():
            await asyncio.sleep(0.5)
            coordinator._client, _writer = make_client()
            old_session.set()

        with virtual_clock():
            task = asyncio.create_task(replace_link())
            with pytest.raises(ConnectionError):
                await controller.async_on_connect(session)
            await task
        assert old_session.is_set()
        client.write_gatt_char.assert_not_awaited()
        coordinator.client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


FIVE_STAR_VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/cheers_five_star_vectors.json").read_text()
)


@pytest.mark.parametrize("row", FIVE_STAR_VECTORS, ids=lambda row: row["id"])
def test_frozen_five_star_write(row):
    """com.manwah.wxcd 1.3.0 has three setup sites and four touch edges."""
    if row["action"].startswith("Authorize from "):
        frame = codec.initialize()
    else:
        direction, edge = row["action"].split()
        frame = codec.output(direction.lower(), active=edge == "press")
    assert frame == bytes.fromhex(row["expected_bytes"])


async def five_star_probe(flow, name, client, start_step):
    evidence, device = _fresh_gate("hci0", -55)
    device.address, device.name = client.address, name
    times = []

    async def connect(*args, **kwargs):
        times.append(asyncio.get_running_loop().time() - start)
        return client

    async def write(*args, **kwargs):
        times.append(asyncio.get_running_loop().time() - start)

    if client.write_gatt_char.side_effect is None:
        client.write_gatt_char.side_effect = write
    with (
        patch(
            "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
            AsyncMock(return_value=(evidence, device)),
        ),
        patch("bleak_retry_connector.establish_connection", connect),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=True),
        ),
        virtual_clock(),
    ):
        start = asyncio.get_running_loop().time()
        progress = await start_step()
        assert progress["type"] is FlowResultType.SHOW_PROGRESS
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
    return await flow.async_step_verify_connection(), times


async def five_star_setup(hass, name, client):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    flow._discovery_info = _make_service_info(name="Other local name", address=ADDRESS)
    flow._discovery_info.device.name = name
    flow._app_after_device = "device"
    flow._new_bed_origin = "picked"
    picker = await flow.async_step_select_app()
    labels = form_fields(picker["data_schema"])[CONF_BED_TYPE].rows()
    label = next(label for label in labels if "CHEERS 5-Star Mattress" in label)
    assert "芝华仕5星床垫" in label
    settings = await flow.async_step_select_app({CONF_BED_TYPE: label})
    assert settings["step_id"] == "finish_settings"
    assert CONF_PRODUCT_TYPE not in form_fields(settings["data_schema"])
    result, times = await five_star_probe(flow, name, client, lambda: flow.async_step_finish_settings({}))
    assert result["step_id"] == "verify_connection"
    return flow, result, times


async def test_five_star_switch_back_uses_saved_address_without_name(hass):
    from custom_components.adjustable_bed.previous_setup import async_remember_previous_setup
    from custom_components.adjustable_bed.profile_migration import reconfigure_context

    entry = MockConfigEntry(
        domain=DOMAIN, title="Bed", unique_id=ADDRESS, version=5,
        data={CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_CHEERS_SMART_BED},
    )
    entry.add_to_hass(hass)
    previous = {
        **entry.data,
        CONF_PROTOCOL_VARIANT: app.FIVE_STAR,
        CONF_PRODUCT_TYPE: app.STORAGE_PLATFORM,
        CONF_MOTOR_COUNT: 1,
    }
    await async_remember_previous_setup(hass, entry.entry_id, previous, {})
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, reconfigure_context(entry)
    await flow.async_step_reconfigure()
    client, writer = make_client()
    result, times = await five_star_probe(flow, None, client, flow.async_step_reconfigure_switch_back)
    assert result["step_id"] == "migration_confirm"
    assert times == pytest.approx([0, 1.2])
    client.write_gatt_char.assert_awaited_once_with(writer, codec.initialize(), response=False)
    client.disconnect.assert_awaited_once()


@pytest.mark.parametrize(
    ("name", "history"), [("MW-ZNC-1", False), ("E104-BT01", True), ("012", False)]
)
async def test_five_star_add_then_saved_address_and_lift_entities(hass, name, history):
    if history:
        MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_BED_TYPE: BED_TYPE_CHEERS_SMART_BED,
                CONF_PROTOCOL_VARIANT: app.FIVE_STAR,
                CONF_ADDRESS: "AA:BB:CC:DD:EE:42",
            },
        ).add_to_hass(hass)
    client, writer = make_client(("write",) if history else ("write", "write-without-response"))
    flow, _, times = await five_star_setup(hass, name, client)
    detection = detect_bed_type_detailed(flow._discovery_info)
    assert detection.bed_type == BED_TYPE_CHEERS_SMART_BED
    assert detection.confidence == 0.3
    frames = {row["id"]: bytes.fromhex(row["expected_bytes"]) for row in FIVE_STAR_VECTORS}
    assert times == pytest.approx([0.5, 1.8 if history else 1.9])
    client.write_gatt_char.assert_awaited_once_with(writer, frames["V1"], response=history)
    client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_called()
    client.read_gatt_char.assert_not_called()
    entry = await flow.async_step_verify_connection({})
    assert entry["type"] is FlowResultType.CREATE_ENTRY
    data = entry["data"]
    assert data[CONF_ADDRESS] == ADDRESS
    assert data[CONF_PROTOCOL_VARIANT] == app.FIVE_STAR
    assert data[CONF_PRODUCT_TYPE] == app.STORAGE_PLATFORM
    assert data[CONF_MOTOR_COUNT] == 1

    # The stored address works without repeating the Add name predicate.
    drive = await entity_sends(
        scenario(f"{data[CONF_BED_TYPE]}:{data[CONF_PROTOCOL_VARIANT]}", entry_data=data)
    )
    assert not drive.failures
    (motor,) = drive.controller.motor_control_specs
    assert motor.translation_key == app.STORAGE_PLATFORM
    assert drive.controller.held_control_options == ("lift_up", "lift_down")
    assert not drive.controller.supports_position_feedback
    for direction, press, release in (("up", "V4", "V5"), ("down", "V6", "V7")):
        assert [
            send.payload for send in drive.sends
            if send.source == f"action:hold_control=lift_{direction}:1000ms"
        ] == [frames[press], frames[release]]
    assert [
        (send.source, send.payload) for send in drive.sends if not send.source.startswith("action:")
    ] == [
        ("connect", frames["V2"]),
        ("cover:lift:open", frames["V4"]),
        ("cover:lift:open", frames["V5"]),
        ("cover:lift:close", frames["V6"]),
        ("cover:lift:close", frames["V7"]),
    ]


@pytest.mark.parametrize("name", ["MANWAH", "0120", "mw-znc", " E104-B", "MW-ZNC"])
async def test_five_star_setup_requires_picker_match_and_successful_initialization(hass, name):
    client, writer = make_client()
    client.write_gatt_char.side_effect = BleakError("failed")
    flow, result, times = await five_star_setup(hass, name, client)
    assert options_of(form_fields(result["data_schema"])["action"]) == ["retry", "change_app"]
    assert not flow.operation.result.succeeded
    if name == "MW-ZNC":
        client.write_gatt_char.assert_awaited_once_with(writer, codec.initialize(), response=False)
        client.disconnect.assert_awaited_once()
    else:
        assert not times
        client.write_gatt_char.assert_not_awaited()
