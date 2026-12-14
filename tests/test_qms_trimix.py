"""Adjustable bed 8.0 artifact vectors, setup and original-link command delivery."""

from __future__ import annotations

import asyncio
import json
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.qms_trimix import (
    QmsTrimixController,
    select_roles,
)
from custom_components.adjustable_bed.binary_sensor import AdjustableBedControllerStateBinarySensor
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.button import (
    BUTTON_DESCRIPTIONS,
    ControllerActionButton,
    _combined_button_entities_for,
    _should_add_button,
)
from custom_components.adjustable_bed.card import CARD_PRESETS
from custom_components.adjustable_bed.codec import ff_frame as codec
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
)
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.paired_topology import PairedSideError
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profile_migration import async_control_changes
from custom_components.adjustable_bed.profiles.qms_trimix import (
    BACKGROUND_TAP,
    DEFAULT_Q3_MARKER,
    LAYOUTS,
    QMS_TRIMIX,
)
from custom_components.adjustable_bed.services import async_register_services
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import virtual_clock
from tests.test_okin_family_flow import ADDRESS, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

BED = const.BED_TYPE_QMS_TRIMIX
APP_LABEL = "Adjustable bed app (QMS / Tri-mix)"
OTHER = "11:22:33:44:55:67"
FFE1 = codec.CHARACTERISTIC_UUID
SERVICE1 = "10000001-2222-3333-4444-555555555555"
SERVICE2 = "10000002-2222-3333-4444-555555555555"
OTHER_CHAR = "10000003-2222-3333-4444-555555555555"
VECTORS = json.loads((Path(__file__).parent / "fixtures/qms_trimix_vectors.json").read_text())
ACTIONS = QMS_TRIMIX.actions
SIGNED_ACTIONS = {**ACTIONS, "background_tap": BACKGROUND_TAP}


def receiver(*, address=ADDRESS, properties=("read", "notify", "write"), split=False):
    services = FakeServices({
        "services": {SERVICE1: [FFE1, OTHER_CHAR], **({SERVICE2: [FFE1]} if split else {})},
        "properties": {FFE1: properties},
    })
    client = SimpleNamespace(
        address=address, is_connected=True, services=services,
        read_gatt_char=AsyncMock(return_value=bytearray()),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def selection(layout=1, *, address=ADDRESS):
    return {
        CONF_ADDRESS: address,
        const.CONF_BED_TYPE: BED,
        const.CONF_QMS_TRIMIX_RECEIVER: address,
        const.CONF_PROTOCOL_VARIANT: f"qms_trimix_{layout}",
    }


def make_controller(layout=1, client=None):
    coordinator = MagicMock()
    coordinator.hass.data = {}
    coordinator.entry.data = selection(layout)
    coordinator.address = ADDRESS
    coordinator.cancel_command = asyncio.Event()
    coordinator.motor_pulse_count = 1
    coordinator.motor_pulse_delay_ms = 50
    coordinator.client = client if client is not None else receiver()
    controller = QmsTrimixController(coordinator, variant=f"qms_trimix_{layout}")
    coordinator.controller = controller
    return controller


@pytest.mark.parametrize("layout", [4, 5])
def test_music_position_is_an_enabled_preset(layout):
    controller = make_controller(layout)
    spec = next(
        spec for spec in controller.controller_button_specs if spec.key == f"{BED}_music"
    )
    assert spec.name == "Music position"
    assert spec.card == CARD_PRESETS
    assert spec.entity_registry_enabled_default


async def connect(controller):
    client = controller.client
    session = SimpleNamespace(
        client=client, address=client.address,
        is_current=lambda: controller.client is client and client.is_connected,
        async_start_notify=controller.start_notify,
    )
    with virtual_clock():
        await controller.async_on_connect(session)
    return client


def written(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("row", VECTORS["writes"], ids=[str(row[0]) for row in VECTORS["writes"]])
def test_all_signed_wrapper_writes(row):
    _, _, raw, types, keys = row
    frame = bytes.fromhex(raw)
    actions = [SIGNED_ACTIONS[key] for key in keys]
    assert all(action.frame == frame for action in actions)
    assert set.union(*(set(action.variants) for action in actions)) >= set(types)
    if keys == ["background_tap"]:
        assert frame == codec.STOP[:-2] + b"\xd8\x14"
    else:
        assert frame == codec.with_crc(frame[:-2])


def test_exact_signed_variants_and_wire_set():
    all_rows = VECTORS["writes"]
    assert len(all_rows) == 81 and len({row[2] for row in all_rows}) == 65
    from_rows = {
        (key, layout)
        for _, _, _, types, keys in all_rows
        for key in keys
        for layout in types
        if layout in SIGNED_ACTIONS[key].variants
    }
    assert from_rows == {(key, layout) for key, action in SIGNED_ACTIONS.items() for layout in action.variants}
    assert set(QMS_TRIMIX.layouts) == {1, 2, 4, 5, 6, 7, 8}
    assert "background_tap" not in ACTIONS
    assert "recall_m1" not in ACTIONS
    assert "circulation_default" not in ACTIONS


@pytest.mark.parametrize("row", VECTORS["report_callbacks"], ids=[row[0] for row in VECTORS["report_callbacks"]])
def test_primary_observer_vectors(row):
    name, frame, initial, expected = row
    controller = make_controller()
    key = QMS_TRIMIX.key
    controller._n = initial
    controller._state.update({f"{key}_head_bar": 40, f"{key}_wave_bar": 60})
    controller._parse(bytes.fromhex(frame), "local_write")
    if name == "massage-timer-off-echo":
        assert controller._state[f"{key}_head_bar"] == controller._state[f"{key}_wave_bar"] == 0
    elif name == "circulation-whole-echo":
        assert controller._state[f"{key}_circulation"] == "whole_body"
    else:
        next_n, slot, color = expected
        assert controller._n == next_n
        if slot is not None:
            assert controller.persisted_app_state[slot.lower()] is (color == "red")


@pytest.mark.parametrize("row", VECTORS["audit_callbacks"], ids=[row[0] for row in VECTORS["audit_callbacks"]])
def test_independent_observer_vectors(row):
    name, frame, initial, expected = row
    controller = make_controller()
    controller._n = initial
    source = (
        "read" if name == "Synthetic massage bar data"
        else "notification" if name == "Synthetic byte-token slot update"
        else "local_write"
    )
    controller._parse(bytes.fromhex(frame), source)
    key = QMS_TRIMIX.key
    assert controller.protocol_diagnostics[f"{key}_state_source"] == source
    if expected.startswith(("M1", "n=1")) and "M4" not in expected:
        assert controller.persisted_app_state["m1"] is expected.endswith("red")
        assert controller._n == (1 if "n=1;" in expected else initial)
    elif "M4 red" in expected:
        assert controller._n == 14 and controller.persisted_app_state["m4"] is True
    elif "bar" in expected:
        assert controller.protocol_diagnostics[f"{key}_head_bar"] == 40
    else:
        assert controller.protocol_diagnostics[f"{key}_circulation"] == "head"


async def test_massage_callbacks_keep_the_foot_bar_separate_until_timer_off():
    controller = make_controller()
    client = await connect(controller)
    characteristic, notify = client.start_notify.await_args.args
    notify(characteristic, bytearray.fromhex("01 1f"))
    notify(characteristic, bytearray.fromhex("03 26"))

    for token, width in (("02 21", 20), ("02 22", 40), ("02 00", 0), ("02 23", 60)):
        notify(characteristic, bytearray.fromhex(token))
        state = controller.protocol_diagnostics
        assert state["qms_trimix_foot_bar"] == width
        assert state["qms_trimix_head_bar"] == 40
        assert state["qms_trimix_wave_bar"] == 45

    notify(characteristic, bytearray.fromhex("00 1c"))
    for zone in ("head", "foot", "wave"):
        assert controller.protocol_diagnostics[f"qms_trimix_{zone}_bar"] == 0


def test_distinct_default_q3_observer_marker():
    controller = make_controller()
    controller._saved[1] = True
    controller._parse(bytes.fromhex(DEFAULT_Q3_MARKER), "read")
    assert controller._n == 12 and controller._saved[1] is False
    controller._parse(bytes.fromhex("000a"), "notification")
    assert controller._n == 12 and controller._saved[1] is True


@pytest.mark.parametrize(("layout", "registers"), [
    (1, "16 1f 28 31 3a"), (2, "16 1f 28 31 3a"), (4, "16 1f 28 31 3a"),
    (5, "16 1f 28 31 3a"), (6, "14 1c 24 2c 3a"), (7, "18 20 28 30 38"),
    (8, "14 1c 24 2c 3a"),
])
async def test_startup_and_motion_on_each_signed_layout(layout, registers):
    controller = make_controller(layout)
    with virtual_clock() as clock:
        startup = []
        client = controller.client
        client.read_gatt_char.side_effect = lambda *_: (
            startup.append(("read", clock.time())) or bytearray()
        )
        client.write_gatt_char.side_effect = lambda *_, **__: startup.append(("write", clock.time()))
        await controller.async_on_connect(SimpleNamespace(
            client=client, address=ADDRESS, is_current=lambda: True,
            async_start_notify=controller.start_notify,
        ))
    assert [frame[6] for frame in written(client)] == list(bytes.fromhex(registers))
    assert [(kind, round(time - startup[0][1], 1)) for kind, time in startup] == [
        ("read", 0), ("write", 1.8), ("write", 2.0), ("write", 2.2),
        ("write", 2.4), ("write", 2.6),
    ]
    client.write_gatt_char.reset_mock(side_effect=True)
    for spec in controller.motor_control_specs:
        with virtual_clock():
            await spec.open_fn(controller)
        assert written(client)[-2:] == [ACTIONS[f"{spec.key}_up"].frame, codec.STOP]
    assert controller.protocol_diagnostics["app_version"] == "8.0 (8)"
    assert controller.protocol_diagnostics["app_package"] == "com.wnhz.shidaodianqi"


async def test_m1_can_be_saved_and_cleared_without_recall():
    controller = make_controller()
    client = await connect(controller)
    client.write_gatt_char.reset_mock()
    assert not controller.is_memory_slot_recallable(1)
    assert controller.is_memory_slot_programmable(1)
    assert [
        desc.is_program_button
        for desc in BUTTON_DESCRIPTIONS
        if desc.memory_slot == 1 and _should_add_button(desc, controller, False)
    ] == [True]
    await controller.program_memory(1)
    assert controller.persisted_app_state["m1"]
    with pytest.raises(ServiceValidationError, match="does not send a recall"):
        await controller.preset_memory(1)
    clear = next(spec for spec in controller.controller_button_specs if spec.key.endswith("_clear_m1"))
    assert clear.requires_confirmation
    await clear.press_fn(controller)
    assert written(client) == [ACTIONS[key].frame for key in ("save_m1", "clear_m1")]
    assert not controller.persisted_app_state["m1"]


def test_roles_use_live_handles_and_no_arbitrary_write_fallback():
    client = receiver(split=True)
    first = client.services.get_service(SERVICE1).get_characteristic(FFE1)
    last = client.services.get_service(SERVICE2).get_characteristic(FFE1)
    first.properties = ["read", "notify", "write"]
    last.properties = ["write"]
    roles = select_roles(client, ADDRESS)
    assert roles.read == roles.notify == (first,)
    assert roles.write is last and roles.response
    last.properties = ["read"]
    with pytest.raises(BedNotConnectedError):
        select_roles(client, ADDRESS)
    with pytest.raises(BedNotConnectedError):
        select_roles(receiver(address=OTHER), ADDRESS)


@pytest.mark.parametrize("backend", ["unqualified", "management", "esphome", "bluez"])
def test_no_response_admitted_only_on_known_backends(backend):
    client = receiver(properties=("read", "notify", "write-without-response"))
    if backend == "management":
        # Management can queue even a write with response.
        client.services.get_characteristic(FFE1).properties.append("write")
    with (
        patch("custom_components.adjustable_bed.beds.qms_trimix.client_uses_hci_management",
              return_value=backend == "management"),
        patch("custom_components.adjustable_bed.beds.qms_trimix.client_uses_esphome_proxy",
              return_value=backend == "esphome"),
        patch("custom_components.adjustable_bed.beds.qms_trimix.native_bluez_backend",
              return_value=object() if backend == "bluez" else None),
    ):
        if backend in {"esphome", "bluez"}:
            assert not select_roles(client, ADDRESS).response
        else:
            with pytest.raises(BedNotConnectedError, match="command's lifetime"):
                select_roles(client, ADDRESS)


@pytest.mark.parametrize("end", ["before_dispatch", "cancel_started", "disconnect_started"])
async def test_hold_release_cannot_cross_link_or_precede_a_start(end):
    controller = make_controller()
    client = await connect(controller)
    client.write_gatt_char.reset_mock()
    replacement = receiver()
    began = asyncio.Event()
    unstall = asyncio.Event()

    async def backend_write(_char, frame, **_kwargs):
        if frame != codec.STOP:
            began.set()
            await unstall.wait()

    client.write_gatt_char.side_effect = backend_write
    lock = controller._ble_lock
    if end == "before_dispatch":
        await lock.acquire()
    task = asyncio.create_task(controller.move_back_up())
    if end == "before_dispatch":
        await asyncio.sleep(0)
        controller._coordinator.cancel_command.set()
        lock.release()
    else:
        await began.wait()
        if end == "disconnect_started":
            client.is_connected = False
            controller.on_disconnect()
            controller._coordinator.client = replacement
        task.cancel()
        unstall.set()
    outcome = (await asyncio.gather(task, return_exceptions=True))[0]
    assert isinstance(outcome, asyncio.CancelledError)
    expected = [] if end == "before_dispatch" else [ACTIONS["back_up"].frame]
    if end == "cancel_started":
        expected.append(codec.STOP)
    assert written(client) == expected
    assert not written(replacement)


@pytest.mark.parametrize("end", ["stop", "lease_expiry", "replacement"])
async def test_bluez_rejected_start_cannot_retry_after_admission_ends(end):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus

    controller = make_controller()
    client = await connect(controller)
    char = select_roles(client, ADDRESS).write
    char.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002",)
    replacement = receiver()
    attempts = []
    cancel = controller._coordinator.cancel_command

    async def bus_call(message):
        attempts.append(bytes(message.body[0]))
        await asyncio.sleep(0.03)
        return SimpleNamespace(error_name="org.bluez.Error.InProgress")

    client._backend = MagicMock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=bus_call))

    with virtual_clock():
        loop = asyncio.get_running_loop()
        context = CommandContext(
            scheduler_token=object(), cancel_event=cancel, admitted_stop_epoch=0,
            intent_id="qms-trimix-native", kind=CommandKind.HOLD, group_id=None,
            resources=frozenset({"*"}),
            hold_deadline=loop.time() + (0.035 if end == "lease_expiry" else 1),
        )
        token = _CURRENT_COMMAND_CONTEXT.set(context)
        try:
            if end == "replacement":
                loop.call_later(0.035, setattr, controller._coordinator, "client", replacement)
            elif end == "stop":
                loop.call_later(0.035, cancel.set)
            error = BedNotConnectedError if end == "replacement" else asyncio.CancelledError
            with pytest.raises(error):
                await controller.move_back_up()
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)

    # BlueZ rejected the first start, so no physical start was admitted and no
    # cleanup was submitted. The retry didn't escape to either client's link.
    assert attempts == [ACTIONS["back_up"].frame]
    assert not written(replacement)


async def test_timeout_still_releases_a_submitted_start_once_on_its_link():
    controller = make_controller()
    client = await connect(controller)
    client.write_gatt_char.reset_mock()
    started = asyncio.Event()

    async def write(_char, frame, **_kwargs):
        if frame != codec.STOP:
            await started.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(TimeoutError):
        await controller.move_back_up()
    assert written(client) == [ACTIONS["back_up"].frame, codec.STOP]


async def test_failed_startup_does_not_admit_motion():
    controller = make_controller()
    client = controller.client
    client.read_gatt_char.side_effect = BleakError("read refused")
    with pytest.raises(BleakError, match="read refused"):
        await connect(controller)
    client.stop_notify.assert_awaited_once()
    with pytest.raises(BedNotConnectedError):
        await controller.move_back_up()
    assert not written(client)


def advertisement(name):
    raw = name.encode()
    return SimpleNamespace(
        address=ADDRESS, name=name, advertisement=SimpleNamespace(local_name=name),
        service_uuids=[codec.SERVICE_UUID], service_data={}, manufacturer_data={},
        rssi=-50, source="hci0", time=advertisement_time_marker(),
        raw=bytes((len(raw) + 1, 9)) + raw,
    )


@pytest.mark.parametrize("name", ["JQ-D", "JQ", "NQ", "IQ", "LQ", "KQ", "UPS", "KQH", "Other"])
def test_signed_name_branches_are_not_discovery_matches(name):
    result = detect_bed_type_detailed(advertisement(name))
    assert result.bed_type != BED and BED not in (result.ambiguous_types or ())


@pytest.mark.parametrize("valid", [True, False])
async def test_setup_asks_for_model_and_address_before_read_only_probe(
    hass, enable_custom_integrations, valid,
):
    client = receiver(properties=("read", "notify", "write") if valid else ("read", "notify"))
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=advertisement("IQ")))
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[],
        ))
        stack.enter_context(patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False))
        stack.enter_context(patch(
            "custom_components.adjustable_bed.async_setup_entry", new=AsyncMock(return_value=True),
        ))
        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        flow_id = result["flow_id"]
        await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: APP_LABEL})
        assert result["step_id"] == "manual_entry"
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
        if result["step_id"] == "finish_settings":
            result = await manager.async_configure(flow_id, {CONF_NAME: "Bed"})
        assert result["step_id"] == "profile_questions"
        assert set(result["data_schema"].schema) == {const.CONF_PROTOCOL_VARIANT, const.CONF_QMS_TRIMIX_RECEIVER}
        for answers in ({const.CONF_QMS_TRIMIX_RECEIVER: ADDRESS}, {
            const.CONF_PROTOCOL_VARIANT: "qms_trimix_4", const.CONF_QMS_TRIMIX_RECEIVER: OTHER,
        }):
            with pytest.raises(InvalidData):
                await manager.async_configure(flow_id, answers)
        establish.assert_not_called()
        result = await manager.async_configure(flow_id, {
            const.CONF_PROTOCOL_VARIANT: "qms_trimix_4", const.CONF_QMS_TRIMIX_RECEIVER: ADDRESS,
        })
        if result["step_id"] == "finish_settings":
            result = await manager.async_configure(flow_id, {CONF_NAME: "Bed"})
        result = await finish_check(hass, result)
        establish.assert_awaited_once()
        assert establish.await_args.kwargs["use_services_cache"] is False
        assert not written(client)
        client.start_notify.assert_not_called()
        client.read_gatt_char.assert_not_called()
        if valid:
            assert result["step_id"] == "verify_connection"
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_QMS_TRIMIX_RECEIVER] == ADDRESS
            assert result["data"][const.CONF_PROTOCOL_VARIANT] in LAYOUTS
        else:
            assert result["step_id"] == "retry_qms_trimix_receiver"


@pytest.fixture
def qms_trimix_runtime(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address,
):
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_args, **_kw: advertisement("IQ"))
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    client = receiver()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        **selection(4), const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    return coordinator, client, mock_establish_connection


async def test_coordinator_runs_latched_motion_and_cold_stop_stays_offline(qms_trimix_runtime):
    coordinator, client, establish = qms_trimix_runtime
    with virtual_clock():
        try:
            assert await coordinator.async_connect()
            client.write_gatt_char.reset_mock()
            await coordinator.async_execute_controller_command(lambda c: c.move_back_up())
            assert written(client) == [ACTIONS["back_up"].frame, codec.STOP]

            client.write_gatt_char.reset_mock()
            started = asyncio.Event()

            async def record_start(_char, frame, **_kwargs):
                if frame == ACTIONS["back_up"].frame:
                    started.set()

            client.write_gatt_char.side_effect = record_start
            movement = asyncio.create_task(
                coordinator.async_execute_controller_command(lambda c: c.move_back_up())
            )
            await started.wait()
            await coordinator.async_stop_command()
            await asyncio.gather(movement, return_exceptions=True)
            assert written(client) == [ACTIONS["back_up"].frame, codec.STOP]

            await coordinator.async_disconnect()
            client.write_gatt_char.reset_mock()
            await coordinator.async_stop_command()
            establish.assert_awaited_once()
            assert not written(client)
        finally:
            await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("layout", "preset"), [(4, "flat"), (4, "leg_relax"), (4, "music"), (6, "lumbar")],
)
async def test_linked_preset_aborts_on_original_receivers(hass, monkeypatch, layout, preset):
    children = {}
    clients = {}
    for side, address in (("left", ADDRESS), ("right", OTHER)):
        entry = MockConfigEntry(domain=const.DOMAIN, data=selection(layout, address=address))
        entry.add_to_hass(hass)
        child = children[side] = AdjustableBedCoordinator(hass, entry)
        client = clients[side] = receiver(address=address)
        child._client = client
        child._controller = await create_controller(child, BED, f"qms_trimix_{layout}", client)
        child._link_ready = True
        await connect(child.controller)
        client.write_gatt_char.reset_mock()
        monkeypatch.setattr(child, "async_ensure_connected", AsyncMock(return_value=True))

    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data=build_pair_entry_data(children["left"].entry.data, children["right"].entry.data, name="Bed"),
    )
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(hass, entry, children, connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT)
    preset_frame = ACTIONS[preset].frame
    left_done = asyncio.Event()

    async def confirm_left(_char, frame, **_kwargs):
        if frame == preset_frame:
            left_done.set()

    async def reject_right(_char, frame, **_kwargs):
        if frame == preset_frame:
            await left_done.wait()
            raise BleakError("right preset failed")

    clients["left"].write_gatt_char.side_effect = confirm_left
    clients["right"].write_gatt_char.side_effect = reject_right
    try:
        with pytest.raises(PairedSideError) as exc:
            if preset == "flat":
                await pair.async_execute_controller_command(lambda c: c.preset_flat())
            else:
                buttons = _combined_button_entities_for(pair, list(children.values()))
                button = next(
                    button for button in buttons
                    if button.unique_id == pair.entity_unique_id(f"{BED}_{preset}_both")
                )
                await button.async_press()
        assert set(exc.value.side_errors) == {"right"}
        assert written(clients["left"]) == [preset_frame, codec.STOP]
        assert written(clients["right"]) == [preset_frame, codec.STOP]
    finally:
        await pair.async_shutdown()


async def test_migration_preview_requires_real_address_confirmation(hass, enable_custom_integrations):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_VIBRADORM,
    })
    entry.add_to_hass(hass)
    staged = selection(4)
    changes = await async_control_changes(hass, entry, staged)
    assert changes.known
    assert changes.added or changes.removed
    assert staged[const.CONF_QMS_TRIMIX_RECEIVER] == ADDRESS
    stale = await async_control_changes(hass, entry, {**staged, const.CONF_QMS_TRIMIX_RECEIVER: OTHER})
    assert not stale.known


async def test_m1_services_and_indicators_follow_the_confirmed_app_session(hass, qms_trimix_runtime):
    coordinator, client, establish = qms_trimix_runtime
    entry = coordinator.entry
    domain = const.DOMAIN
    hass.data.setdefault(domain, {})[entry.entry_id] = coordinator
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(domain, ADDRESS)},
    )
    await async_register_services(hass)
    await coordinator.async_prime_offline_controller()
    offline = coordinator.capability_controller
    saved = AdjustableBedControllerStateBinarySensor(
        coordinator, offline.controller_state_binary_sensor_specs[0],
    )
    clear = ControllerActionButton(coordinator, next(
        spec for spec in offline.controller_button_specs if spec.key.endswith("_clear_m1")
    ))
    clear.hass = hass
    state_source = f"{QMS_TRIMIX.key}_state_source"
    payload = {"device_id": device.id, "preset": 1}

    with virtual_clock():
        try:
            assert clear.available and saved.available and saved.is_on is False
            with pytest.raises(ServiceValidationError) as refused:
                await hass.services.async_call(domain, "goto_preset", payload, blocking=True)
            assert refused.value.translation_key == "qms_trimix_m1_recall"
            establish.assert_not_awaited()
            assert not written(client)

            await hass.services.async_call(domain, "save_preset", payload, blocking=True)
            assert written(client)[-1] == ACTIONS["save_m1"].frame
            assert saved.is_on is True
            assert saved.extra_state_attributes[state_source] == "local_write"
            assert offline.persisted_app_state["m1"] is True
            bed_sense = await create_controller(coordinator, const.BED_TYPE_BEDSENSE, "bedsense_3", None)
            assert bed_sense.persisted_app_state["m1"] is False

            client.write_gatt_char.reset_mock()
            with pytest.raises(ServiceValidationError):
                await clear.async_press_confirmed(False)
            await clear.async_press_confirmed(True)
            assert written(client) == [ACTIONS["clear_m1"].frame]
            assert saved.is_on is False

            await coordinator.async_disconnect()
            characteristic, stale_callback = client.start_notify.await_args.args
            stale_callback(characteristic, bytearray(ACTIONS["save_m1"].frame))
            assert clear.available and saved.available and saved.is_on is False
            assert offline.persisted_app_state["m1"] is False
        finally:
            await coordinator.async_shutdown()


async def test_factory_rejects_a_confirmation_from_another_address():
    controller = make_controller()
    coordinator = controller._coordinator
    coordinator.hass.async_add_import_executor_job = AsyncMock(side_effect=lambda fn, *args: fn(*args))
    coordinator.entry.data[const.CONF_QMS_TRIMIX_RECEIVER] = OTHER
    with pytest.raises(BedNotConnectedError, match="confirm the receiver address"):
        await create_controller(coordinator, BED, "qms_trimix_1", None, "IQ")
