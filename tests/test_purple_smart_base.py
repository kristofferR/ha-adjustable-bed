"""Purple Smart Base app layouts, exercising the HA surface and signed-app literals."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.bed_traits import bed_traits
from custom_components.adjustable_bed.beds import gatt_write
from custom_components.adjustable_bed.beds.keeson import purple_smart_base
from custom_components.adjustable_bed.beds.keeson.purple_smart_base import PurpleSmartBaseController
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import build_pair_entry_data, effective_child_data
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import keeson
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from scripts.wire_beds import Route
from scripts.wire_beds._keeson_purple_smart_base import PurpleSmartBase
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import finish_new_bed, start_new_bed
from tests.test_keeson_family_flow import ADDRESS, options, setup_flow

PREMIUM = const.KEESON_VARIANT_PURPLE_PREMIUM
PLUS = const.KEESON_VARIANT_PURPLE_PREMIUM_PLUS
STOP = bytes.fromhex("04020000000000")
VERSION = bytes.fromhex("01c000")
STATUS = bytes.fromhex("00b0")
VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/purple_smart_base_vectors.json").read_text()
)
PREMIUM_MOTORS = {
    "head": ("e5fe160100000005", "e5fe160200000004"),
    "feet": ("e5fe160400000002", "e5fe1608000000fe"),
}
PLUS_MOTORS = {
    "head": ("04020000000100", "04020000000200"),
    "feet": ("04020000000400", "04020000000800"),
    "tilt": ("04020000001000", "04020000002000"),
    "lumbar": ("04020000004000", "04020000008000"),
}
PREMIUM_RECALLS = {
    "flat": "e5fe1600000008fe",
    "zero_g": "e5fe1600100000f6",
    "anti_snore": "e5fe160080000086",
    "lounge": "e5fe1600200000e6",
    "memory_1": "e5fe160000010005",
    "memory_2": "e5fe1600400000c6",
}
PLUS_RECALLS = {
    "flat": "04020800000000",
    "zero_g": "04020000100000",
    "anti_snore": "04020000800000",
    "memory_1": "04020001000000",
    "memory_2": "04020000200000",
    "memory_3": "04020000400000",
}
ZONE_KEY = {"Head": "04020000080000", "Legs": "04020000040000", "Both": "04020000010000"}
MASSAGE_STOP = "04020200000000"
ADVANCE_TIMER = "04020000020000"


@pytest.mark.parametrize(
    ("vector_id", "inputs", "literal"), VECTORS, ids=[row[0] for row in VECTORS]
)
def test_frozen_app_vectors(vector_id, inputs, literal) -> None:
    profile = keeson.PURPLE_PREMIUM_PLUS if vector_id.startswith("P1") else keeson.PURPLE_PREMIUM
    match inputs["op"]:
        case "command" | "confirmed-memory":
            carrier = keeson.PURPLE_PREMIUM_PLUS if inputs["codec"] == "instruct" else profile
            frame = keeson.encode(carrier, inputs["key"])
        case "status-query":
            frame = codec.STATUS_QUERY
        case "version-query":
            frame = codec.PURPLE_VERSION_QUERY
        case "motion":
            frame = codec.purple_motion_light(inputs["enabled"])
        case "duration":
            frame = codec.purple_motion_light_duration(inputs["new_ticks"] - inputs["old_ticks"])
        case "massage-start":
            zone = {"head": "Head", "foot": "Legs", "both": "Both"}[inputs["zone"]]
            sequence = codec.purple_massage_sequence(zone, inputs["minutes"])
            assert [delay for delay, _ in sequence] == [0, 500] + [1000] * (
                inputs["minutes"] // 10 - 1
            )
            frame = b"".join(part for _, part in sequence)
        case _:
            pytest.fail(vector_id)
    assert frame == bytes.fromhex(literal)


class Bed:
    def __init__(
        self, hass: HomeAssistant, entry: MockConfigEntry, client: MagicMock, model: PurpleSmartBase
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.client = client
        self.model = model
        self.registry = er.async_get(hass)

    def entity(self, platform: str, key: str) -> str | None:
        return self.registry.async_get_entity_id(
            platform, const.DOMAIN, f"{self.client.address}_{key}"
        )

    async def call(self, platform, action, key, expected, **data) -> None:
        entity_id = self.entity(platform, key)
        assert entity_id, key
        self.client.write_gatt_char.reset_mock()
        await self.hass.services.async_call(
            platform, action, {"entity_id": entity_id, **data}, blocking=True
        )
        self.check_writes(expected)

    def check_writes(self, expected: list[str | bytes]) -> None:
        writes = self.client.write_gatt_char.await_args_list
        assert all(args.args[0].uuid == self.model.tx for args in writes)
        frames = [bytes(args.args[1]) for args in writes]
        if STATUS not in expected:
            frames = [frame for frame in frames if frame != STATUS]
        assert frames == [
            bytes.fromhex(frame) if isinstance(frame, str) else frame for frame in expected
        ]

    @property
    def device_id(self) -> str:
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            (const.DOMAIN, ADDRESS), self.entry.entry_id
        )
        assert device is not None
        return device.id


@pytest.mark.parametrize("variant", [PREMIUM, PLUS])
@pytest.mark.parametrize(
    "failure", [None, "device name", "advertisement name", "local name", "unwritable"]
)
async def test_setup_probe_qualifies_the_selected_model_without_writing(
    hass, monkeypatch, variant, failure
):
    plus = variant == PLUS
    name, opposite = ("KSBT04C012345678", "base-i5.012345") if plus else (
        "base-i5.012345", "KSBT04C012345678"
    )
    device = BLEDevice(ADDRESS, opposite if failure == "device name" else name, {})
    local_name = (opposite if failure == "local name" else name).encode()
    info = MagicMock(raw=bytes((len(local_name) + 1, 0x09)) + local_name)
    info.name = opposite if failure == "advertisement name" else name
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: info)
    _, layout = case(f"keeson:{variant}")
    if failure == "unwritable":
        tx = next(iter(layout["properties"]))
        layout["properties"][tx] = ["read"]
    client = MagicMock(address=ADDRESS, is_connected=True, services=FakeServices(layout))
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device))
    monkeypatch.setattr(config_flow, "client_source", lambda _client: None)
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
    )

    flow = setup_flow(hass, const.BED_TYPE_KEESON, variant)
    report = await flow._probe_capabilities(ADDRESS, "auto", const.BED_TYPE_KEESON, variant)
    assert report.connected is (failure is None), report.error
    assert report.purple_receiver_valid is (failure is None)
    assert report.writable_count == int(failure is None)
    client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()

    entry = MockConfigEntry(domain=const.DOMAIN, data=flow._manual_data)
    runtime = AdjustableBedCoordinator(hass, entry)
    client.is_connected = True
    if failure is None:
        assert isinstance(
            await create_controller(runtime, const.BED_TYPE_KEESON, variant, client, device.name),
            PurpleSmartBaseController,
        )
    else:
        with pytest.raises(BedNotConnectedError):
            await create_controller(runtime, const.BED_TYPE_KEESON, variant, client, device.name)
    client.is_connected = False

    flow._pending_entry = flow._manual_data
    flow.operation.address = ADDRESS
    outcome = OperationOutcome.SUCCESS if failure is None else OperationOutcome.CONNECTION_FAILED
    flow.operation.result = OperationResult(outcome, payload=report)
    form = await flow.async_step_verify_connection()
    if failure is not None:
        assert (
            report.error and "does not match the selected Purple Smart Base model" in report.error
        )
        assert options(form, "action") == ["retry", "change_app"]
    with patch.object(flow, "_async_create_selected_app_entry", new=AsyncMock()) as finish:
        await flow.async_step_verify_connection({"action": "finish"})
    assert finish.await_count == int(failure is None)
    if failure is None:
        assert flow._purple_probe_verified(flow._pending_entry)
        for changes in (
            {const.CONF_PROTOCOL_VARIANT: PREMIUM if plus else PLUS},
            {"address": "11:22:33:44:55:67"},
        ):
            assert not flow._purple_probe_verified({**flow._pending_entry, **changes})


@pytest.mark.parametrize("variant", [PREMIUM, PLUS])
@pytest.mark.parametrize("reconfigure", [False, True])
async def test_explicit_route_always_enters_probe(hass, variant, reconfigure):
    flow = setup_flow(hass, const.BED_TYPE_KEESON, variant)
    data = flow._manual_data
    if reconfigure:
        flow._migration = MagicMock()
    with (
        patch.object(flow, "_verification_possible", return_value=False),
        patch.object(flow, "_resolves_to_saved_setup", return_value=False),
        patch.object(flow, "async_step_setup_progress", new=AsyncMock()) as progress,
    ):
        if reconfigure:
            assert flow._migration_requires_check
        await flow._async_create_selected_app_entry(title="Purple", data=data)
    progress.assert_awaited_once()
    assert flow._pending_entry is data


def _simulate_purple_receiver(client: MagicMock, data: dict) -> PurpleSmartBase:
    variant = data[const.CONF_PROTOCOL_VARIANT]
    scenario, layout = case(f"keeson:{variant}")
    model = PurpleSmartBase(Route(const.BED_TYPE_KEESON, variant, scenario.id, layout, data))
    client.services = FakeServices(layout)
    callbacks = {}

    async def subscribe(char, callback):
        callbacks[char.uuid] = (char, callback)

    epoch = asyncio.get_running_loop().time()

    async def write(char, data, *, response):
        assert response is not model.plus

        def notify(uuid, payload):
            rx, callback = callbacks[uuid]
            callback(rx, bytearray(payload))

        model.respond(
            "write",
            char.uuid,
            bytes(data),
            round((asyncio.get_running_loop().time() - epoch) * 1000),
            notify,
        )

    client.start_notify.side_effect = subscribe
    client.write_gatt_char.side_effect = write
    return model


@pytest.fixture
def no_protocol_waits(monkeypatch):
    # Wire replay checks timing. Keep the real HA event loop and skip only
    # the inter-frame waits in these finite control tests.
    monkeypatch.setattr(gatt_write, "_wait_for_repeat", AsyncMock())
    monkeypatch.setattr(
        purple_smart_base,
        "asyncio",
        SimpleNamespace(
            sleep=AsyncMock(),
            get_running_loop=asyncio.get_running_loop,
            Event=asyncio.Event,
            CancelledError=asyncio.CancelledError,
        ),
    )


@pytest.fixture(params=[PREMIUM, PLUS])
async def bed(
    request,
    hass: HomeAssistant,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
):
    variant = request.param
    plus = variant == PLUS
    name = "KSBT04C012345678" if plus else "base-i5.012345"
    flow = setup_flow(hass, const.BED_TYPE_KEESON)
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        result = await start_new_bed(flow, "typed", f"keeson:{variant}", ADDRESS)
        if not plus:
            assert result["step_id"] == "profile_questions"
            result = await flow.async_step_profile_questions({const.CONF_HAS_MASSAGE: True})
        await finish_new_bed(flow, result)
    saved = finish.call_args.args[0]
    assert saved[const.CONF_PROTOCOL_VARIANT] == variant
    assert resolve_profile_id(saved) == f"keeson:{variant}"
    assert saved[const.CONF_MOTOR_COUNT] == (4 if plus else 2)
    assert saved[const.CONF_HAS_MASSAGE] is True
    assert bed_traits(const.BED_TYPE_KEESON, variant).no_angle_feedback

    mock_bleak_client.address = ADDRESS
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_async_ble_device_from_address.return_value.name = name
    model = _simulate_purple_receiver(mock_bleak_client, saved)
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title=name,
        data={**saved, const.CONF_PROFILE_ID: resolve_profile_id(saved)},
        options={
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
        },
        unique_id=ADDRESS,
        version=5,
        minor_version=AdjustableBedConfigFlow.MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert [call.args[0].uuid for call in mock_bleak_client.start_notify.await_args_list] == [
        model.rx
    ]
    assert [bytes(call.args[1]) for call in mock_bleak_client.write_gatt_char.await_args_list][
        :2
    ] == [VERSION, STATUS]
    yield Bed(hass, entry, mock_bleak_client, model)
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("no_protocol_waits")
@pytest.mark.parametrize(("variant", "fixed_count", "shared_count"), [(PREMIUM, 2, 4), (PLUS, 4, 2)])
async def test_mixed_pair_preserves_purples_receiver_settings_and_controls(
    hass: HomeAssistant,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    variant: str,
    fixed_count: int,
    shared_count: int,
) -> None:
    right_address = "11:22:33:44:55:67"
    massage_enabled = variant == PLUS
    left = {
        "address": ADDRESS,
        "name": "Base",
        const.CONF_BED_TYPE: const.BED_TYPE_KEESON,
        const.CONF_PROTOCOL_VARIANT: "base",
        const.CONF_MOTOR_COUNT: 3,
        const.CONF_HAS_MASSAGE: massage_enabled,
        const.CONF_DISABLE_ANGLE_SENSING: True,
    }
    right = {
        **left,
        "address": right_address,
        "name": "Purple",
        const.CONF_PROTOCOL_VARIANT: variant,
        const.CONF_MOTOR_COUNT: fixed_count,
    }
    mock_bleak_client.address = right_address
    model = _simulate_purple_receiver(mock_bleak_client, right)
    _, layout = case("keeson:base")
    left_client = MagicMock(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices(layout),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
    )
    left_client.disconnect = AsyncMock(side_effect=lambda: setattr(left_client, "is_connected", False))
    clients = {ADDRESS: left_client, right_address: mock_bleak_client}
    devices = {
        ADDRESS: BLEDevice(ADDRESS, "base-i4.012345", {"source": "local"}),
        right_address: BLEDevice(
            right_address, "KSBT04C012345678" if model.plus else "base-i5.012345", {"source": "local"}
        ),
    }
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **_kw: devices[address]

    async def establish(_cls, device, *_args, **_kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = establish
    data = build_pair_entry_data(left, right, name="Mixed pair")
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title=data["name"],
        data=data,
        unique_id=data[const.CONF_PAIR_ID],
        options={const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS},
        version=5,
        minor_version=AdjustableBedConfigFlow.MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    async def open_options(step: str):
        menu = await hass.config_entries.options.async_init(entry.entry_id)
        return await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": step}
        )

    saved = entry.data
    for key, new_value in (
        (const.CONF_MOTOR_COUNT, shared_count),
        (const.CONF_HAS_MASSAGE, not massage_enabled),
    ):
        form = await open_options("settings")
        defaults = form["data_schema"]({})
        assert defaults[key] == left[key]
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {**defaults, key: new_value}
        )
        assert result["type"] == FlowResultType.FORM, key
        assert result["errors"][key] == "app_profile_unpair_first"
        assert entry.data == saved
        hass.config_entries.options.async_abort(result["flow_id"])

    form = await open_options("left_settings")
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {**form["data_schema"]({}), const.CONF_MOTOR_PULSE_COUNT: "5"}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    left_saved = effective_child_data(entry.data, const.SIDE_LEFT, entry.options)
    assert left_saved[const.CONF_MOTOR_COUNT] == 3
    assert left_saved[const.CONF_MOTOR_PULSE_COUNT] == 5
    right_saved = effective_child_data(entry.data, const.SIDE_RIGHT, entry.options)
    assert right_saved[const.CONF_MOTOR_COUNT] == fixed_count
    assert right_saved[const.CONF_HAS_MASSAGE] == massage_enabled

    purple = Bed(hass, entry, mock_bleak_client, model)
    assert bool(purple.entity("cover", "tilt")) == model.plus
    assert bool(purple.entity("cover", "lumbar")) == model.plus
    left_client.write_gatt_char.reset_mock()
    motors = ("tilt", "lumbar") if model.plus else ("head", "feet")
    frames = PLUS_MOTORS if model.plus else PREMIUM_MOTORS
    for motor in motors:
        await purple.call("cover", "open_cover", motor, [frames[motor][0]] * 10 + [STOP])
    left_client.write_gatt_char.assert_not_awaited()
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("no_protocol_waits")
async def test_native_motors_presets_stop_and_confirmed_save(bed: Bed) -> None:
    motor_frames = PLUS_MOTORS if bed.model.plus else PREMIUM_MOTORS
    for motor, (up, down) in motor_frames.items():
        await bed.call("cover", "open_cover", motor, [up] * 10 + [STOP])
        await bed.call("cover", "close_cover", motor, [down] * 10 + [STOP])
    assert bool(bed.entity("cover", "tilt")) == bed.model.plus
    assert bool(bed.entity("cover", "lumbar")) == bed.model.plus
    recalls = PLUS_RECALLS if bed.model.plus else PREMIUM_RECALLS
    for preset, frame in recalls.items():
        await bed.call("button", "press", f"preset_{preset}", [frame])
    bed.client.write_gatt_char.reset_mock()
    await bed.hass.services.async_call(
        const.DOMAIN, "stop_all", {"device_id": bed.device_id}, blocking=True
    )
    bed.check_writes([STOP])

    save = {"device_id": bed.device_id, "preset": 2}
    bed.client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await bed.hass.services.async_call(const.DOMAIN, "save_preset", save, blocking=True)
    bed.check_writes([])
    await bed.hass.services.async_call(
        const.DOMAIN, "save_preset", {**save, "confirmed": True}, blocking=True
    )
    bed.check_writes([recalls["memory_2"]] * 26)
    button = bed.entity("button", "program_memory_2")
    assert button
    state = bed.hass.states.get(button)
    assert state is not None and state.attributes["requires_confirmation"] is True
    with pytest.raises(ServiceValidationError):
        await bed.call("button", "press", "program_memory_2", [])
    bed.check_writes([])
    await bed.hass.services.async_call(
        const.DOMAIN, "press_confirmed", {"entity_id": button, "confirmed": True}, blocking=True
    )
    bed.check_writes([recalls["memory_2"]] * 26)


@pytest.mark.usefixtures("no_protocol_waits")
async def test_native_feedback_and_accessory_controls(bed: Bed) -> None:
    switch = "controller_switch_purple_motion_light"
    light = "under_bed_lights"
    if bed.model.plus:
        await bed.call("light", "turn_on", light, ["04020002000000"])
        await bed.call("light", "turn_on", light, [])
        await bed.call("light", "turn_off", light, ["04020002000000"])
        await bed.call("switch", "turn_off", switch, ["010500"])
        await bed.call("switch", "turn_on", switch, ["010501"])
    else:
        assert bed.entity("switch", switch) is None
        assert bed.entity("light", light) is None

    for option, delta in (
        ("0 s", "02060005"),
        ("10 min 30 s", "02060115"),
        ("2 min 30 s", "02060010"),
    ):
        await bed.call(
            "select", "select_option", "light_timer", [STATUS, delta, STATUS], option=option
        )
    await bed.call("select", "select_option", "light_timer", [STATUS], option="2 min 30 s")

    for zone, minutes in (("Head", 10), ("Legs", 20), ("Both", 30)):
        await bed.call(
            "select", "select_option", "controller_select_purple_massage_zone", [], option=zone
        )
        frames = [MASSAGE_STOP, ZONE_KEY[zone]] + [ADVANCE_TIMER] * (minutes // 10 - 1)
        await bed.call("select", "select_option", "massage_timer", frames, option=f"{minutes} min")
    await bed.call("button", "press", "purple_cycle_head_massage", [ZONE_KEY["Head"]])
    await bed.call("button", "press", "purple_cycle_legs_massage", [ZONE_KEY["Legs"]])
    head = bed.entity("sensor", "purple_head_massage_strength")
    remaining = bed.entity("sensor", "purple_massage_seconds")
    assert head and remaining
    assert (head_state := bed.hass.states.get(head)) is not None and head_state.state == "2"
    assert (timer_state := bed.hass.states.get(remaining)) is not None and int(
        timer_state.state
    ) > 1700
    await bed.call("select", "select_option", "massage_timer", [MASSAGE_STOP], option="Off")
    assert (timer_state := bed.hass.states.get(remaining)) is not None and timer_state.state == "0"
    timer = bed.entity("select", "massage_timer")
    assert timer and bed.hass.states.get(timer).state == "Off"
    rx, receive = bed.client.start_notify.await_args.args
    active = bytearray.fromhex("a50b0001020003060000000000000105")
    receive(rx, active)
    assert bed.hass.states.get(timer).state == "unknown"
    runtime = entry_runtime(bed.hass, bed.entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    bed.model.until_ms = 60_000  # Massage keeps running while HA changes links.
    await runtime.async_disconnect()
    assert await runtime.async_connect()
    assert bed.hass.states.get(timer).state == "unknown"


@pytest.mark.parametrize("report_before_error", [False, True])
async def test_failed_submitted_query_allows_polling_but_fences_lighting(
    bed: Bed, report_before_error: bool,
) -> None:
    runtime = entry_runtime(bed.hass, bed.entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    controller = runtime.controller
    assert isinstance(controller, PurpleSmartBaseController)
    write = bed.client.write_gatt_char.side_effect
    fail_once = True
    answer_version = False
    rx, receive = bed.client.start_notify.await_args.args
    stale = bytearray.fromhex("a50b0001020003060000000001000105")
    controller._firmware_current = False

    async def selective_reply(char, data, *, response):
        nonlocal fail_once
        if data == VERSION and not answer_version:
            return
        if data == STATUS and fail_once:
            fail_once = False
            if report_before_error:
                receive(rx, stale)
            raise BleakError("Status write was not acknowledged")
        await write(char, data, response=response)

    bed.client.write_gatt_char.side_effect = selective_reply
    bed.client.write_gatt_char.reset_mock()
    await controller.async_refresh_diagnostics()
    bed.check_writes([VERSION, STATUS])
    assert not controller._status_pending
    assert controller._comfort is None
    answer_version = True
    await controller.async_refresh_diagnostics()
    bed.check_writes([VERSION, STATUS, VERSION, STATUS])
    assert not controller._status_pending and controller._firmware_current
    assert controller._comfort is not None
    with pytest.raises(ServiceValidationError, match="Reconnect the bed"):
        await bed.call("select", "select_option", "light_timer", [], option="5 min")
    if bed.model.plus:
        assert not bed.model.light
        receive(rx, stale)
        with pytest.raises(ServiceValidationError, match="Reconnect the bed"):
            await bed.call("light", "turn_off", "under_bed_lights", [])
        assert not bed.model.light
    bed.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("late_at", ["before_next_query", "during_next_query"])
async def test_late_reply_cannot_trigger_state_based_lighting(bed: Bed, late_at: str) -> None:
    runtime = entry_runtime(bed.hass, bed.entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    controller = runtime.controller
    assert isinstance(controller, PurpleSmartBaseController)
    rx, receive = bed.client.start_notify.await_args.args
    write = bed.client.write_gatt_char.side_effect
    late_reply = bytearray.fromhex("a50b0001020003060000000001000105")
    replies = iter(("drop", "late") if late_at == "during_next_query" else ("drop",))

    async def selective_reply(char, data, *, response):
        if data == STATUS:
            match next(replies, None):
                case "drop":
                    receive(rx, late_reply[:13])  # Comfort feedback has no duration baseline.
                    return
                case "late":
                    receive(rx, late_reply)
                    return
        await write(char, data, response=response)

    bed.client.write_gatt_char.side_effect = selective_reply
    bed.client.write_gatt_char.reset_mock()
    await controller.async_refresh_diagnostics()
    bed.check_writes([STATUS])
    assert controller._status_pending
    controller._status_requested_at -= 10
    bed.model.ticks = 8
    if late_at == "before_next_query":
        receive(rx, late_reply)
        if bed.model.plus:
            with pytest.raises(ServiceValidationError, match="Reconnect the bed"):
                await bed.call("light", "turn_off", "under_bed_lights", [])
            bed.client.write_gatt_char.assert_not_awaited()
            assert not bed.model.light

    with pytest.raises(ServiceValidationError, match="Reconnect the bed"):
        await bed.call("select", "select_option", "light_timer", [], option="5 min")
    bed.client.write_gatt_char.assert_not_awaited()
    assert bed.model.ticks == 8

    await controller.async_refresh_diagnostics()
    await controller.async_refresh_diagnostics()
    bed.check_writes([STATUS, STATUS])
    timer = bed.entity("select", "light_timer")
    assert timer and bed.hass.states.get(timer).state == "4 min"
    with pytest.raises(ServiceValidationError, match="Reconnect the bed"):
        await bed.call("select", "select_option", "light_timer", [], option="5 min")
    bed.client.write_gatt_char.assert_not_awaited()

    await runtime.async_disconnect()
    assert await runtime.async_connect()
    await bed.hass.async_block_till_done()
    assert runtime.controller is not controller
    await bed.call(
        "select", "select_option", "light_timer", [STATUS, "02060102", STATUS], option="5 min"
    )
    assert bed.model.ticks == 10


async def test_wrong_model_and_replaced_link_cannot_receive_movement_or_stop(bed: Bed) -> None:
    runtime = entry_runtime(bed.hass, bed.entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    original = runtime.controller
    assert isinstance(original, PurpleSmartBaseController)
    opposite = PREMIUM if bed.model.plus else PLUS
    bed.client.write_gatt_char.reset_mock()
    with pytest.raises(BedNotConnectedError):
        await create_controller(
            coordinator=runtime,
            bed_type=const.BED_TYPE_KEESON,
            protocol_variant=opposite,
            client=bed.client,
            device_name=bed.entry.title,
        )
    bed.check_writes([])

    replacement = MagicMock(is_connected=True, write_gatt_char=AsyncMock())
    write = bed.client.write_gatt_char.side_effect

    async def lose_link(char, data, *, response):
        await write(char, data, response=response)
        runtime._client = replacement

    with (
        patch.object(runtime, "_client", bed.client),
        patch.object(bed.client.write_gatt_char, "side_effect", lose_link),
    ):
        with pytest.raises(ConnectionError):
            await original.move_head_up()
        with pytest.raises(BedNotConnectedError):
            await original.stop_all()
    expected = PLUS_MOTORS if bed.model.plus else PREMIUM_MOTORS
    bed.check_writes([expected["head"][0]])
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "mode", [const.PAIR_CONNECTION_MODE_CONCURRENT, const.PAIR_CONNECTION_MODE_SEQUENTIAL]
)
async def test_paired_stop_admits_the_live_session_and_cancels_the_offline_side(
    bed: Bed, mode
) -> None:
    live = entry_runtime(bed.hass, bed.entry.entry_id)
    assert isinstance(live, AdjustableBedCoordinator)
    other_entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={**bed.entry.data, "address": "11:22:33:44:55:67"},
    )
    offline = AdjustableBedCoordinator(bed.hass, other_entry)
    pair = PairedBedCoordinator(
        bed.hass,
        MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "purple-pair"}),
        {const.SIDE_LEFT: live, const.SIDE_RIGHT: offline},
        connection_mode=mode,
    )
    bed.client.write_gatt_char.reset_mock()
    with (
        patch.object(
            offline, "request_command_cancel", wraps=offline.request_command_cancel
        ) as cancel,
        patch.object(offline, "async_connect", new=AsyncMock()) as offline_connect,
    ):
        async with pair._connection_mode_transition_lock:
            await asyncio.wait_for(pair.async_stop_command(), 1)
        cancel.assert_called()
        offline_connect.assert_not_awaited()
    bed.check_writes([STOP])


@pytest.mark.parametrize("motor_stop", [False, True])
@pytest.mark.parametrize("stop_at", ["preset", "unsubscribe", "failed_then_retry"])
async def test_sequential_link_closes_after_admitted_stops(
    bed: Bed, motor_stop: bool, stop_at: str,
) -> None:
    live = entry_runtime(bed.hass, bed.entry.entry_id)
    assert isinstance(live, AdjustableBedCoordinator)
    other_entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={**bed.entry.data, "address": "11:22:33:44:55:67"},
    )
    pair = PairedBedCoordinator(
        bed.hass,
        MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "purple-pair"}),
        {
            const.SIDE_LEFT: live,
            const.SIDE_RIGHT: AdjustableBedCoordinator(bed.hass, other_entry),
        },
        connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    flat = bytes.fromhex((PLUS_RECALLS if bed.model.plus else PREMIUM_RECALLS)["flat"])
    entered, release = asyncio.Event(), asyncio.Event()
    stop_admitted, stop_started, finish_stop = asyncio.Event(), asyncio.Event(), asyncio.Event()
    next_started, finish_next_stop = asyncio.Event(), asyncio.Event()
    closing, finish_disconnect = asyncio.Event(), asyncio.Event()
    stop_frames = 0
    write = bed.client.write_gatt_char.side_effect
    disconnect = bed.client.disconnect.side_effect
    admit = live.admit_stop_command

    async def hold_writes(char, data, *, response):
        nonlocal stop_frames
        if data == flat and stop_at != "unsubscribe":
            entered.set()
            await release.wait()
        elif data == STOP:
            stop_frames += 1
            if stop_frames == 1:
                stop_started.set()
                await finish_stop.wait()
                if stop_at == "failed_then_retry":
                    raise BleakError("First STOP was rejected")
            else:
                next_started.set()
                await finish_next_stop.wait()
        assert bed.client.is_connected
        await write(char, data, response=response)

    async def unsubscribe(_char):
        if stop_at == "unsubscribe":
            entered.set()
            await release.wait()

    async def disconnect_after_stops():
        closing.set()
        await finish_disconnect.wait()
        return await disconnect()

    def signal_stop_admitted(**kwargs):
        task = admit(**kwargs)
        stop_admitted.set()
        return task

    async def stop(one_motor: bool) -> None:
        if one_motor:
            await pair.async_stop_motor(
                lambda c: c.move_head_stop(), "motor:head", side=const.SIDE_LEFT
            )
        else:
            await pair.async_stop_command(side=const.SIDE_LEFT)

    bed.client.write_gatt_char.reset_mock()
    bed.client.disconnect.reset_mock()
    with (
        patch.object(bed.client.write_gatt_char, "side_effect", hold_writes),
        patch.object(bed.client.stop_notify, "side_effect", unsubscribe),
        patch.object(bed.client.disconnect, "side_effect", disconnect_after_stops),
        patch.object(live, "admit_stop_command", side_effect=signal_stop_admitted),
    ):
        preset = asyncio.create_task(pair.async_execute_controller_command(
            lambda c: c.preset_flat(), side=const.SIDE_LEFT,
        ))
        pending = [preset]
        try:
            await asyncio.wait_for(entered.wait(), 1)
            pending.append(asyncio.create_task(stop(motor_stop)))
            await asyncio.wait_for(stop_admitted.wait(), 1)
            if stop_at == "unsubscribe":
                await asyncio.wait_for(stop_started.wait(), 1)
            release.set()
            await asyncio.wait_for(stop_started.wait(), 1)
            if stop_at == "failed_then_retry":
                stop_admitted.clear()
                pending.append(asyncio.create_task(stop(not motor_stop)))
                await asyncio.wait_for(stop_admitted.wait(), 1)
                finish_stop.set()
                await asyncio.wait_for(next_started.wait(), 1)
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(closing.wait(), 0.05)
            bed.client.disconnect.assert_not_awaited()
            assert live.is_connected
            finish_stop.set()
            finish_next_stop.set()
            await asyncio.wait_for(closing.wait(), 1)
            with pytest.raises(BedNotConnectedError):
                live.admit_stop_command(current_link_only=True)
        finally:
            release.set()
            finish_stop.set()
            finish_next_stop.set()
            finish_disconnect.set()
            results = await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), 2)
    if stop_at == "failed_then_retry":
        assert isinstance(results[1], HomeAssistantError)
        assert results[0] is results[2] is None
    else:
        assert results == [None, None]
    bed.client.disconnect.assert_awaited_once()
    bed.check_writes([flat, STOP, *([STOP] if stop_at == "failed_then_retry" else [])])


async def test_feedback_does_not_cross_sessions_or_guess_duration(bed: Bed) -> None:
    runtime = entry_runtime(bed.hass, bed.entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    controller = runtime.controller
    assert isinstance(controller, PurpleSmartBaseController)
    rx, receive = bed.client.start_notify.await_args.args

    # The firmware and countdown fields have separate minimum lengths. Neither
    # a short packet nor another status header can supply a duration baseline.
    status = bytearray.fromhex("a50b0001020003060000000001000105")
    receive(rx, status[:12])
    receive(rx, status)
    seconds = bed.entity("sensor", "purple_massage_seconds")
    assert seconds and (state := bed.hass.states.get(seconds)) is not None and state.state == "257"

    receive(rx, bytearray.fromhex("a50c0000000000000000006f"))  # 111: below the duration threshold.
    bed.client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await controller.set_light_timer("5 min")
    bed.check_writes([])

    receive(rx, bytearray.fromhex("a50c00000000000000000079"))
    receive(rx, status[:13])  # Comfort data without a motion-light duration.
    controller.on_disconnect()
    receive(rx, status)  # A pending callback belonging to the dead session.
    assert (state := bed.hass.states.get(seconds)) is not None and state.state == "unknown"
    with pytest.raises(TimeoutError):
        await controller.set_light_timer("5 min")
    bed.check_writes([])
