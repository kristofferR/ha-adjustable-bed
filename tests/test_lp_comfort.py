"""Sealed LP Comfort product selection and Gen2 wire behavior through Home Assistant."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_DEVICE_ID, CONF_ENTITY_ID
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import config_flow, services
from custom_components.adjustable_bed.const import (
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LP_COMFORT,
    CONF_CONNECTION_MODE,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import lp_comfort as profile
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress
from tests.test_leggett_family_flow import entry_for, reconfigure
from tests.test_okin_family_flow import finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

ADDRESS = "11:22:33:44:55:66"
NAME = "Prodigy Smart Bed HF"
PRODUCT = {0x1234: bytes.fromhex("43501027")}
OTHER_PRODUCT = {0x1234: bytes.fromhex("43501227")}
# Corrected nibble-4 state with a nonblack RGB value and a 25% brightness byte.
OFF_STATE = bytes.fromhex("000080820000a411223340000000")
ON_STATE = bytes.fromhex("000080820000a311223380000000")
LOCKED_STATE = OFF_STATE[:12] + b"\x80" + OFF_STATE[13:]


class Receiver:
    def __init__(self, acknowledgement: bytes | None = None) -> None:
        self.client = SimpleNamespace(
            is_connected=True,
            address=ADDRESS,
            disconnect=AsyncMock(side_effect=self.disconnect),
            stop_notify=AsyncMock(),
            start_notify=AsyncMock(side_effect=self.subscribe),
            write_gatt_char=AsyncMock(side_effect=self.write),
        )
        self.acknowledgement = acknowledgement
        self.write_times: list[float] = []
        self.receivers = {}
        self.state_report: bytes | None = OFF_STATE
        self.ack = SimpleNamespace(
            uuid=profile.ACK, handle=5, properties=["notify"], descriptors=[]
        )
        self.state = SimpleNamespace(
            uuid=profile.STATE, handle=6, properties=["indicate"], descriptors=[]
        )
        self.writer = SimpleNamespace(
            uuid=profile.WRITE,
            handle=3,
            properties=["write", "write-without-response"],
            descriptors=[],
        )
        # The APK selects characteristics across enclosing services.
        self.client.services = [
            SimpleNamespace(
                uuid="45e25100-3171-4cfc-ae89-1d83cf8d8071", characteristics=[self.writer]
            ),
            SimpleNamespace(
                uuid="45e25200-3171-4cfc-ae89-1d83cf8d8071", characteristics=[self.ack, self.state]
            ),
        ]

    def disconnect(self) -> None:
        self.client.is_connected = False

    async def subscribe(self, endpoint, receive) -> None:
        self.receivers[endpoint.uuid] = (endpoint, receive)

    def notify(self, characteristic: str, frame: bytes) -> None:
        sender, receive = self.receivers[characteristic]
        receive(sender, bytearray(frame))

    async def write(self, endpoint, data: bytes, *, response: bool) -> None:
        assert endpoint is self.writer
        self.write_times.append(asyncio.get_running_loop().time())
        if data == b"HBEAT":
            assert set(self.receivers) == {profile.ACK, profile.STATE}
            self.notify(profile.ACK, b"hbeat ack")
        elif data == b"GET STATE" and self.state_report is not None:
            self.notify(profile.STATE, self.state_report)
        elif data.startswith(b"LOCK "):
            self.notify(profile.ACK, b"LOCK ACK")
        elif data.startswith(b"M ") and data != b"M ::0123" and self.acknowledgement is not None:
            self.notify(profile.ACK, self.acknowledgement)

    def frames(self):
        return [
            (call.args[1], call.kwargs["response"])
            for call in self.client.write_gatt_char.await_args_list
        ]


async def build(hass, receiver, *, name=NAME, product=PRODUCT):
    coordinator = Mock(spec=AdjustableBedCoordinator)
    coordinator.hass = hass
    coordinator.address = ADDRESS
    coordinator.name = "Prodigy HF"
    coordinator.entry = SimpleNamespace(data={})
    coordinator.controller_side = None
    coordinator.connection_generation = 1
    coordinator.client = receiver.client
    coordinator.cancel_command = asyncio.Event()
    coordinator.controller_state = ControllerState()
    coordinator.handle_controller_state_updates.side_effect = lambda *updates: (
        coordinator.controller_state.update((update.key, update.value) for update in updates)
    )
    controller = await create_controller(
        coordinator,
        BED_TYPE_LP_COMFORT,
        None,
        receiver.client,
        device_name=name,
        manufacturer_data=product,
    )
    coordinator.capability_controller = controller
    return coordinator, controller


async def connected(hass, receiver):
    coordinator, controller = await build(hass, receiver)
    await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))
    return coordinator, controller


@pytest.mark.parametrize(
    ("name", "manufacturer", "matches"),
    [
        (NAME, PRODUCT, True),
        ("Smart Bed", {0: b"XP\x10\x27\x00\x00"}, True),
        ("Prodigy smart bed HF", PRODUCT, False),
        (NAME, OTHER_PRODUCT, False),
        (NAME, {0: b"1234CP\x10\x27"}, False),
        (NAME, {0: b"CP\x00\x00", 1: b"XP\x10\x27"}, False),
        (NAME, {0: b"CP\x10\x27", 1: b"XP\x12\x27"}, False),
    ],
)
def test_selected_app_requires_the_case_sensitive_name_and_exact_product(
    name, manufacturer, matches
):
    assert profile.matches_receiver(name, manufacturer) is matches


@pytest.mark.parametrize("mismatch", ["address", "name", "product", "duplicate", "wrong_property"])
async def test_live_mismatches_never_subscribe_or_write(hass, mismatch):
    receiver = Receiver()
    name, product = NAME, PRODUCT
    if mismatch == "address":
        receiver.client.address = "11:22:33:44:55:67"
    elif mismatch == "name":
        name = "smart bed"
    elif mismatch == "product":
        product = OTHER_PRODUCT
    elif mismatch == "duplicate":
        receiver.client.services[-1].characteristics.append(receiver.writer)
    else:
        receiver.state.properties = ["read"]
    with pytest.raises(BedNotConnectedError):
        await build(hass, receiver, name=name, product=product)
    receiver.client.start_notify.assert_not_awaited()
    assert receiver.frames() == []


@pytest.mark.parametrize(("ack", "refreshes"), [(None, 1), (b"mvi ack", 1), (b"m ack", 4)])
async def test_hold_needs_protocol_ack_and_releases_once(hass, ack, refreshes):
    receiver = Receiver(ack)
    _, controller = await connected(hass, receiver)
    assert receiver.frames() == [(b"HBEAT", True), (b"GET STATE", True)]
    with virtual_clock() as clock:
        start = clock.now
        task = asyncio.create_task(controller.move_back_up())
        await asyncio.sleep(0.249)
        assert len(receiver.frames()) == 2
        await task
        assert clock.now - start == pytest.approx(1.0)
    assert receiver.frames()[2:] == [(b"M :0:", True)] * refreshes + [(b"M ::0123", True)]


async def test_cancel_releases_only_the_original_link(hass):
    receiver = Receiver(b"M ACK")
    coordinator, controller = await connected(hass, receiver)
    with virtual_clock():
        task = asyncio.create_task(controller.move_legs_down())
        await asyncio.sleep(0.3)
        coordinator.cancel_command.set()
        await task
        await controller.stop_all()
    assert receiver.frames()[2:] == [(b"M 1::", True), (b"M ::0123", True), (b"STOP", True)]

    coordinator.cancel_command.clear()
    new = Receiver()
    with virtual_clock():
        task = asyncio.create_task(controller.move_legs_down())
        await asyncio.sleep(0.3)
        coordinator.client = new.client
        receiver.disconnect()
        controller.on_disconnect()
        with pytest.raises(BedNotConnectedError):
            await task
    assert receiver.frames()[-1] == (b"M 1::", True)
    assert new.frames() == []


async def test_notification_access_denial_prevents_all_writes(hass):
    receiver = Receiver()
    _, controller = await build(hass, receiver)
    receiver.client.start_notify.side_effect = BleakError("Insufficient authentication")
    with pytest.raises(BleakError, match="authentication"):
        await controller.async_on_connect(
            SimpleNamespace(async_start_notify=controller.start_notify)
        )
    assert receiver.frames() == []


async def test_startup_does_not_treat_transport_success_as_heartbeat_ack(hass):
    receiver = Receiver()
    _, controller = await build(hass, receiver)
    receiver.client.write_gatt_char.side_effect = None
    with virtual_clock(), raises_key("lp_comfort_heartbeat"):
        await controller.async_on_connect(
            SimpleNamespace(async_start_notify=controller.start_notify)
        )
    with raises_key("lp_comfort_heartbeat"):
        await controller.preset_flat()
    with raises_key("lp_comfort_heartbeat"):
        await controller.move_back_up()
    assert receiver.frames() == [(b"HBEAT", True)]


async def test_initial_state_wait_is_bounded_and_ignores_short_reports(hass):
    receiver = Receiver()
    receiver.state_report = None
    _, controller = await connected(hass, receiver)

    with virtual_clock() as clock:
        asyncio.get_running_loop().call_later(0.025, receiver.notify, profile.STATE, b"\x00")
        with raises_key("lp_comfort_lock_unknown"):
            await controller.preset_flat()
        assert clock.now == pytest.approx(2)
    assert receiver.frames()[2:] == []


@pytest.mark.parametrize("change", ["lock", "generation"])
async def test_waiting_flat_checks_lock_and_session_at_submission(hass, change):
    receiver = Receiver()
    coordinator, controller = await connected(hass, receiver)

    async with controller._ble_lock:
        queued = asyncio.create_task(controller.preset_flat())
        await asyncio.sleep(0)
        assert not queued.done()
        if change == "lock":
            receiver.notify(profile.STATE, LOCKED_STATE)
        else:
            # Even a client object that stays the same cannot stand in for its old link.
            coordinator.connection_generation += 1

    with raises_key("lp_comfort_control_locked" if change == "lock" else "bed_not_connected"):
        await queued
    assert receiver.frames()[2:] == []


async def test_locked_report_still_allows_neutral_and_explicit_stop(hass):
    receiver = Receiver(b"M ACK")
    _, controller = await connected(hass, receiver)

    with virtual_clock():
        moving = asyncio.create_task(controller.move_back_up())
        await asyncio.sleep(0.3)
        receiver.notify(profile.STATE, LOCKED_STATE)
        await moving
        await controller.stop_all()
    assert receiver.frames()[2:] == [(b"M :0:", True), (b"M ::0123", True), (b"STOP", True)]


async def test_basic_palette_uses_the_response_writer_and_the_reported_alpha(hass):
    receiver = Receiver()
    coordinator, controller = await connected(hass, receiver)
    updates = coordinator.handle_controller_state_updates.call_args.args
    assert UNDER_BED_LIGHTS_ON(False) in updates
    assert UNDER_BED_LIGHTS_RGB((17, 34, 51)) in updates
    assert LIGHT_LEVEL(1) in updates
    assert massage_intensity("head")(1) in updates
    assert massage_intensity("foot")(3) in updates

    await controller.set_light_color((255, 0, 0))
    receiver.notify(profile.STATE, ON_STATE)
    await controller.set_light_color((255, 0, 0))
    await controller.set_light_level(3)
    await controller.lights_off()
    assert receiver.frames()[2:] == [
        (b"RGBSET 0:FF000040", True),
        (b"RGBSET 0:FF0000FF", True),
        (b"RGBBRT 0:BF", True),
        (b"RGBENABLE 0:0", True),
    ]


async def test_ha_preset_actions_validate_confirmation_and_slot_count(hass):
    receiver = Receiver()
    coordinator, controller = await connected(hass, receiver)

    async def execute(command, **kwargs):
        await command(controller)

    coordinator.async_execute_controller_command = AsyncMock(side_effect=execute)
    await services.async_register_services(hass)
    with patch.object(
        services, "_resolve_sided_targets", return_value=([(coordinator, "both")], [])
    ):
        data = {CONF_DEVICE_ID: ["bed"], "preset": 4}
        await hass.services.async_call(DOMAIN, "goto_preset", data, blocking=True)
        with raises_key("button_confirmation_required"):
            await hass.services.async_call(DOMAIN, "save_preset", data, blocking=True)
        await hass.services.async_call(
            DOMAIN, "save_preset", {**data, "confirmed": True}, blocking=True
        )
    assert receiver.frames()[2:] == [(b"MEM 4", True), (b"SMEM 4", True)]


@pytest.mark.parametrize("product", [PRODUCT, OTHER_PRODUCT])
async def test_ha_app_selection_checks_the_actual_peer(hass, enable_custom_integrations, product):
    entry = entry_for(hass, bed_type=BED_TYPE_LEGGETT_GEN2)
    receiver = Receiver()
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, receiver.client)
        advertisement_wait = config_flow.async_wait_for_advertisement
        evidence, _ = await advertisement_wait(hass, ADDRESS)
        stack.enter_context(
            patch.object(
                config_flow,
                "async_wait_for_advertisement",
                AsyncMock(return_value=(evidence, BLEDevice(ADDRESS, NAME, {}))),
            )
        )
        stack.enter_context(
            patch.object(
                bluetooth,
                "async_last_service_info",
                return_value=SimpleNamespace(manufacturer_data=product),
            )
        )
        result = await reconfigure(hass, entry)
        assert result["step_id"] == "leggett_family"
        result = await manager.async_configure(result["flow_id"], {"choice": "lp_comfort"})
        result = await finish_check(hass, result)
        if product is PRODUCT:
            assert result["step_id"] == "migration_confirm"
            result = await manager.async_configure(result["flow_id"], {"action": "apply"})
            assert result["type"] is FlowResultType.ABORT
            assert result["reason"] == "migration_applied"
            assert entry.data["bed_type"] == BED_TYPE_LP_COMFORT
        else:
            assert result["step_id"] == "migration_check_failed"
            assert entry.data["bed_type"] == BED_TYPE_LEGGETT_GEN2
    assert receiver.frames() == []


async def test_ha_new_entry_requires_receiver_verification(
    hass,
    enable_custom_integrations,
    mock_bluetooth_service_info_leggett,
):
    advertisement = mock_bluetooth_service_info_leggett
    advertisement.address = ADDRESS
    advertisement.name = NAME
    advertisement.manufacturer_data = PRODUCT
    advertisement.device = BLEDevice(ADDRESS, NAME, {})
    receiver = Receiver()
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, receiver.client)
        evidence, _ = await config_flow.async_wait_for_advertisement(hass, ADDRESS)
        stack.enter_context(
            patch.object(
                config_flow,
                "async_wait_for_advertisement",
                AsyncMock(return_value=(evidence, advertisement.device)),
            )
        )
        stack.enter_context(
            patch.object(
                bluetooth,
                "async_last_service_info",
                return_value=advertisement,
            )
        )
        discovered = await manager.async_init(
            DOMAIN,
            context={"source": SOURCE_BLUETOOTH},
            data=advertisement,
        )
        assert discovered["step_id"] == "leggett_family"
        settings = await manager.async_configure(discovered["flow_id"], {"choice": "lp_comfort"})
        assert settings["step_id"] == "finish_settings"
        checking = await manager.async_configure(settings["flow_id"], settings["data_schema"]({}))
        assert checking["type"] is FlowResultType.SHOW_PROGRESS
        verified = await _advance_progress(hass, checking)
        assert verified["step_id"] == "verify_connection"
        created = await manager.async_configure(verified["flow_id"], {})
        assert created["type"] is FlowResultType.CREATE_ENTRY
        assert created["data"]["bed_type"] == BED_TYPE_LP_COMFORT
        assert created["data"]["motor_count"] == 2
        assert created["data"]["has_massage"] is True
    assert receiver.frames() == []


@pytest.fixture
def lp_initial_report():
    return OFF_STATE


@pytest.fixture
async def lp_comfort_entry(
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_async_ble_device_from_address,
    mock_bleak_client,
    lp_initial_report,
):
    """Load the integration, entity platforms and scheduler with one BLE mock."""
    receiver = Receiver(b"M ACK")
    receiver.state_report = lp_initial_report
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.address = ADDRESS
    services_table = receiver.client.services
    mock_bleak_client.services.__iter__ = lambda self: iter(services_table)
    mock_bleak_client.services.get_service.return_value = None
    mock_bleak_client.start_notify.side_effect = receiver.subscribe
    mock_bleak_client.write_gatt_char.side_effect = receiver.write
    receiver.client = mock_bleak_client

    entry = entry_for(
        hass,
        bed_type=BED_TYPE_LP_COMFORT,
        has_massage=True,
        **{CONF_CONNECTION_MODE: "always"},
    )
    with patch.object(
        bluetooth,
        "async_last_service_info",
        return_value=SimpleNamespace(
            manufacturer_data=PRODUCT,
            name=NAME,
            address=ADDRESS,
            source="local",
            rssi=-55,
            connectable=True,
            time=asyncio.get_running_loop().time(),
            service_uuids=[],
            service_data={},
            device=mock_async_ble_device_from_address.return_value,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert receiver.frames() == [(b"HBEAT", True), (b"GET STATE", True)]
        device = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, ADDRESS), entry.entry_id
        )
        assert device is not None
        yield receiver, device.id


def entity_id(hass, domain, key):
    entity = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
    assert entity is not None, key
    return entity


@pytest.mark.parametrize("lp_initial_report", [None])
async def test_ha_first_flat_waits_for_the_delayed_startup_report(hass, lp_comfort_entry):
    receiver, _ = lp_comfort_entry
    flat = entity_id(hass, "button", "preset_flat")
    with virtual_clock() as clock:
        asyncio.get_running_loop().call_later(0.025, receiver.notify, profile.STATE, OFF_STATE)
        await hass.services.async_call("button", "press", {CONF_ENTITY_ID: flat}, blocking=True)
        assert receiver.write_times[-1] == clock.now == pytest.approx(0.025)
    assert receiver.frames()[2:] == [(b"MEM 0", True)]


@pytest.mark.parametrize("lp_initial_report", [None])
async def test_ha_stop_preempts_flat_waiting_for_startup_state(hass, lp_comfort_entry):
    receiver, device = lp_comfort_entry
    flat = entity_id(hass, "button", "preset_flat")
    with virtual_clock():
        waiting = asyncio.create_task(
            hass.services.async_call("button", "press", {CONF_ENTITY_ID: flat}, blocking=True)
        )
        await asyncio.sleep(0.01)
        assert not waiting.done()
        await hass.services.async_call(
            DOMAIN, "stop_all", {CONF_DEVICE_ID: [device]}, blocking=True
        )
        await waiting
        assert receiver.write_times[-1] == pytest.approx(0.01)
    assert receiver.frames()[2:] == [(b"STOP", True)]


@pytest.mark.parametrize(("duration_ms", "ticks"), [(1450, 5), (600, 2), (251, 1)])
async def test_ha_timed_move_owns_release_for_the_requested_duration(
    hass,
    lp_comfort_entry,
    duration_ms,
    ticks,
):
    receiver, device = lp_comfort_entry
    with virtual_clock() as clock:
        started = clock.now
        await hass.services.async_call(
            DOMAIN,
            "timed_move",
            {
                CONF_DEVICE_ID: [device],
                "motor": "back",
                "direction": "up",
                "duration_ms": duration_ms,
            },
            blocking=True,
        )
        assert [round((time - started) * 1000) for time in receiver.write_times[2:]] == [
            *range(250, 250 * (ticks + 1), 250),
            duration_ms,
        ]
    assert receiver.frames()[2:] == [(b"M :0:", True)] * ticks + [(b"M ::0123", True)]


@pytest.mark.parametrize(
    ("duration_ms", "writer_ready_ms", "leased", "move_times"),
    [
        (251, 700, False, []),
        (600, 700, False, []),
        (1100, 700, False, [700, 950]),
        (400, 30_100, True, []),
    ],
)
async def test_ha_timed_move_checks_deadline_after_waiting_for_gatt(
    hass, lp_comfort_entry, duration_ms, writer_ready_ms, leased, move_times
):
    receiver, device = lp_comfort_entry
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    controller = entry_runtime(hass, entry.entry_id).controller
    assert controller is not None
    lease = {"hold_owner": "dashboard", "hold_generation": 1} if leased else {}

    with (
        patch.object(
            controller, "_write_gatt_with_retry", wraps=controller._write_gatt_with_retry
        ) as writer,
        virtual_clock(),
    ):
        async with controller._ble_lock:
            move = asyncio.create_task(
                hass.services.async_call(
                    DOMAIN,
                    "timed_move",
                    {
                        CONF_DEVICE_ID: [device],
                        "motor": "back",
                        "direction": "up",
                        "duration_ms": duration_ms,
                        **lease,
                    },
                    blocking=True,
                )
            )
            await asyncio.sleep(writer_ready_ms / 1000)
            assert writer.await_args.args[1] == b"M :0:"
            assert receiver.frames()[2:] == []
        if leased or move_times:
            await move
        else:
            with raises_key("lp_comfort_timed_move_expired"):
                await move

    assert receiver.frames()[2:] == [(b"M :0:", True)] * len(move_times) + [(b"M ::0123", True)]
    assert [round(time * 1000) for time in receiver.write_times[2:]] == [
        *move_times,
        max(duration_ms, writer_ready_ms),
    ]


@pytest.mark.parametrize(("duration_ms", "move_times"), [(600, [250]), (1100, [250, 950])])
async def test_ha_timed_move_settles_a_submitted_write_and_skips_missed_ticks(
    hass, lp_comfort_entry, duration_ms, move_times
):
    receiver, device = lp_comfort_entry
    first_direction = True

    async def stall_first_response(endpoint, data, *, response):
        nonlocal first_direction
        await receiver.write(endpoint, data, response=response)
        if data == b"M :0:" and first_direction:
            first_direction = False
            await asyncio.sleep(0.45)

    with (
        patch.object(receiver.client.write_gatt_char, "side_effect", stall_first_response),
        virtual_clock(),
    ):
        await hass.services.async_call(
            DOMAIN,
            "timed_move",
            {
                CONF_DEVICE_ID: [device],
                "motor": "back",
                "direction": "up",
                "duration_ms": duration_ms,
            },
            blocking=True,
        )

    assert receiver.frames()[2:] == [(b"M :0:", True)] * len(move_times) + [(b"M ::0123", True)]
    assert [round(time * 1000) for time in receiver.write_times[2:]] == [
        *move_times,
        max(duration_ms, 700),
    ]


@pytest.mark.parametrize("duration_ms", [100, 249, 250])
async def test_ha_timed_move_rejects_durations_at_or_below_the_first_tick(
    hass, lp_comfort_entry, duration_ms
):
    receiver, device = lp_comfort_entry
    with raises_key("lp_comfort_timed_move_minimum"):
        await hass.services.async_call(
            DOMAIN,
            "timed_move",
            {
                CONF_DEVICE_ID: [device],
                "motor": "back",
                "direction": "up",
                "duration_ms": duration_ms,
            },
            blocking=True,
        )
    assert receiver.frames()[2:] == []


async def test_ha_short_renewable_leases_keep_one_hold_active(hass, lp_comfort_entry):
    receiver, device = lp_comfort_entry
    lease = {
        CONF_DEVICE_ID: [device],
        "motor": "back",
        "direction": "up",
        "duration_ms": 200,
        "hold_owner": "dashboard",
        "hold_generation": 1,
    }
    with virtual_clock():
        hold = asyncio.create_task(
            hass.services.async_call(DOMAIN, "timed_move", lease, blocking=True)
        )
        for _ in range(4):
            await asyncio.sleep(0.15)
            await hass.services.async_call(DOMAIN, "timed_move", lease, blocking=True)
            assert not hold.done()
        await hold
    assert receiver.frames()[2:] == [(b"M :0:", True)] * 3 + [(b"M ::0123", True)]
    assert [round(time * 1000) for time in receiver.write_times[2:]] == [250, 500, 750, 800]


@pytest.mark.parametrize("scoped", [True, False])
async def test_ha_release_sends_neutral_and_explicit_stop_remains_separate(
    hass,
    lp_comfort_entry,
    scoped,
):
    receiver, device = lp_comfort_entry
    target = {CONF_DEVICE_ID: [device]}
    lease = {**target, "hold_owner": "dashboard", "hold_generation": 1}
    with virtual_clock():
        task = asyncio.create_task(
            hass.services.async_call(
                DOMAIN,
                "timed_move",
                {**lease, "motor": "legs", "direction": "down", "duration_ms": 1000},
                blocking=True,
            )
        )
        await asyncio.sleep(0.6)
        await hass.services.async_call(
            DOMAIN, "stop_all", lease if scoped else target, blocking=True
        )
        await task
        assert receiver.frames()[2:] == [
            (b"M 1::", True),
            (b"M 1::", True),
            (b"M ::0123", True),
            *([] if scoped else [(b"STOP", True)]),
        ]


async def test_ha_all_save_entities_confirm_and_four_recalls_use_catalog_names(
    hass,
    lp_comfort_entry,
):
    receiver, _ = lp_comfort_entry
    for slot, name in enumerate(("Unwind", "Sleep", "Wake up", "Relax"), 1):
        recall = hass.states.get(entity_id(hass, "button", f"preset_memory_{slot}"))
        assert recall.name.endswith(name)
        save = entity_id(hass, "button", f"program_memory_{slot}")
        assert hass.states.get(save).name.endswith(f"Save {name}")
        assert hass.states.get(save).attributes["requires_confirmation"] is True
        with raises_key("button_confirmation_required"):
            await hass.services.async_call("button", "press", {CONF_ENTITY_ID: save}, blocking=True)
        assert len(receiver.frames()) == slot + 1
        await hass.services.async_call(
            DOMAIN,
            "press_confirmed",
            {CONF_ENTITY_ID: save, "confirmed": True},
            blocking=True,
        )
    snore = entity_id(hass, "button", "save_anti_snore")
    with raises_key("button_confirmation_required"):
        await hass.services.async_call("button", "press", {CONF_ENTITY_ID: snore}, blocking=True)
    await hass.services.async_call(
        DOMAIN,
        "press_confirmed",
        {CONF_ENTITY_ID: snore, "confirmed": True},
        blocking=True,
    )
    assert receiver.frames()[2:] == [
        (b"SMEM 1", True),
        (b"SMEM 2", True),
        (b"SMEM 3", True),
        (b"SMEM 4", True),
        (b"SNPOS 0", True),
    ]
    for slot in range(1, 5):
        recall = entity_id(hass, "button", f"preset_memory_{slot}")
        await hass.services.async_call("button", "press", {CONF_ENTITY_ID: recall}, blocking=True)
    assert receiver.frames()[-4:] == [(f"MEM {slot}".encode(), True) for slot in range(1, 5)]


async def test_ha_light_and_level_number_share_feedback_and_commanded_buckets(
    hass,
    lp_comfort_entry,
):
    receiver, _ = lp_comfort_entry
    light = entity_id(hass, "light", "under_bed_lights")
    level = entity_id(hass, "number", "light_level")
    receiver.notify(profile.STATE, ON_STATE)
    assert hass.states.get(light).attributes["brightness"] == 127
    assert float(hass.states.get(level).state) == 2
    await hass.services.async_call(
        "number",
        "set_value",
        {CONF_ENTITY_ID: level, "value": 3},
        blocking=True,
    )
    assert receiver.frames()[-1] == (b"RGBBRT 0:BF", True)
    assert hass.states.get(light).attributes["brightness"] == 191
    assert float(hass.states.get(level).state) == 3
    await hass.services.async_call(
        "light",
        "turn_on",
        {CONF_ENTITY_ID: light, "brightness": 255},
        blocking=True,
    )
    assert receiver.frames()[-1] == (b"RGBBRT 0:FF", True)
    assert float(hass.states.get(level).state) == 4

    receiver.notify(profile.STATE, ON_STATE)
    await hass.services.async_call(
        "light",
        "turn_on",
        {CONF_ENTITY_ID: light, "rgb_color": [1, 2, 3]},
        blocking=True,
    )
    assert receiver.frames()[-1] == (b"RGBSET 0:010203FF", True)
    assert hass.states.get(light).attributes["brightness"] == 255
    assert float(hass.states.get(level).state) == 4


async def test_ha_control_lock_reports_the_bed_setting_and_preserves_stop(hass, lp_comfort_entry):
    receiver, device = lp_comfort_entry
    lock = entity_id(hass, "switch", "controller_switch_control_lock")
    target = {CONF_ENTITY_ID: lock}
    assert hass.states.get(lock).state == "off"

    with raises_key("lp_comfort_lock_unconfirmed"):
        await hass.services.async_call("switch", "turn_on", target, blocking=True)
    assert receiver.frames()[-2:] == [(b"LOCK ON", True), (b"GET STATE", True)]
    assert hass.states.get(lock).state == "off"

    receiver.state_report = LOCKED_STATE
    await hass.services.async_call("switch", "turn_on", target, blocking=True)
    assert hass.states.get(lock).state == "on"
    with raises_key("lp_comfort_control_locked"):
        await hass.services.async_call(
            "button",
            "press",
            {CONF_ENTITY_ID: entity_id(hass, "button", "preset_memory_1")},
            blocking=True,
        )
    await hass.services.async_call(DOMAIN, "stop_all", {CONF_DEVICE_ID: [device]}, blocking=True)
    assert receiver.frames()[-3:] == [(b"LOCK ON", True), (b"GET STATE", True), (b"STOP", True)]

    receiver.state_report = None
    with virtual_clock(), raises_key("lp_comfort_lock_unconfirmed"):
        await hass.services.async_call("switch", "turn_off", target, blocking=True)
    assert receiver.frames()[-2:] == [(b"LOCK OFF", True), (b"GET STATE", True)]
    assert hass.states.get(lock).state == "unknown"
    with raises_key("lp_comfort_lock_unknown"):
        await hass.services.async_call(
            "button",
            "press",
            {CONF_ENTITY_ID: entity_id(hass, "button", "preset_memory_1")},
            blocking=True,
        )
    assert receiver.frames()[-1] == (b"GET STATE", True)
    receiver.state_report = OFF_STATE
    await hass.services.async_call("switch", "turn_off", target, blocking=True)
    assert hass.states.get(lock).state == "off"


async def test_ha_wave_selects_and_last_zone_cleanup_follow_signed_delays(
    hass,
    lp_comfort_entry,
):
    receiver, _ = lp_comfort_entry
    mode = entity_id(hass, "select", "controller_select_massage_mode")
    speed = entity_id(hass, "select", "controller_select_massage_wave_speed")
    head = entity_id(hass, "number", "massage_head_intensity")
    foot = entity_id(hass, "number", "massage_foot_intensity")

    report = bytes([0x22]) + ON_STATE[1:]
    receiver.notify(profile.STATE, report)
    assert hass.states.get(mode).state == "regular"
    assert hass.states.get(speed).state == "3"
    with raises_key("lp_comfort_wave_inactive"):
        await hass.services.async_call(
            "select",
            "select_option",
            {CONF_ENTITY_ID: speed, "option": "1"},
            blocking=True,
        )
    with virtual_clock():
        await hass.services.async_call(
            "select",
            "select_option",
            {CONF_ENTITY_ID: mode, "option": "wave"},
            blocking=True,
        )
        assert receiver.frames()[-2:] == [(b"MMODE 0:0", True), (b"WSP 0:1", True)]
        assert receiver.write_times[-1] - receiver.write_times[-2] == pytest.approx(0.350)
        assert hass.states.get(mode).state == "wave"
        assert hass.states.get(speed).state == "2"
        await hass.services.async_call(
            "select",
            "select_option",
            {CONF_ENTITY_ID: speed, "option": "3"},
            blocking=True,
        )
        assert receiver.frames()[-1] == (b"WSP 0:2", True)
        await hass.services.async_call(
            "number",
            "set_value",
            {CONF_ENTITY_ID: head, "value": 0},
            blocking=True,
        )
        assert receiver.frames()[-2:] == [(b"WSP 0:2", True), (b"MVI 0:0", True)]
        await hass.services.async_call(
            "number",
            "set_value",
            {CONF_ENTITY_ID: foot, "value": 0},
            blocking=True,
        )
        assert receiver.frames()[-2:] == [(b"MVI 1:0", True), (b"MMODE 0:2", True)]
        assert receiver.write_times[-1] - receiver.write_times[-2] == pytest.approx(0.200)
    assert hass.states.get(mode).state == "regular"
    with raises_key("lp_comfort_massage_inactive"):
        await hass.services.async_call(
            "select",
            "select_option",
            {CONF_ENTITY_ID: mode, "option": "wave"},
            blocking=True,
        )


@pytest.mark.parametrize("wave_start", [True, False])
async def test_delayed_massage_frames_stay_with_the_originating_link(hass, wave_start):
    receiver = Receiver()
    coordinator, controller = await connected(hass, receiver)
    other = Receiver()
    operation = (
        controller.set_massage_mode("wave")
        if wave_start
        else (controller.set_massage_intensity("foot", 0))
    )
    receiver.notify(profile.STATE, bytes.fromhex("200000820000a311223380000000"))
    with virtual_clock():
        task = asyncio.create_task(operation)
        await asyncio.sleep(0.1)
        coordinator.client = other.client
        coordinator.connection_generation += 1
        controller.on_disconnect()
        await task
    assert receiver.frames()[2:] == [(b"MMODE 0:0" if wave_start else b"MVI 1:0", True)]
    assert other.frames() == []
