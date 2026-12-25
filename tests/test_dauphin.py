"""Accepted DAUPHIN wire vectors and manual setup on Nordic UART."""

import asyncio
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import async_get_platforms
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const, services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.dauphin import DauphinController, select_link
from custom_components.adjustable_bed.codec import dauphin as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import dauphin as app
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, answer_app
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info

_FIXTURES = Path(__file__).parent / "fixtures"
ADDRESS = "AA:BB:CC:DD:EE:FF"
STOP = {"p1": "05020000000000", "p2": "aa000001010400000000"}
NUS = const.NORDIC_UART_SERVICE_UUID
TX = const.NORDIC_UART_WRITE_CHAR_UUID
RX = const.NORDIC_UART_READ_CHAR_UUID

# Each frozen app motor command is exercised against its deliberately chosen
# physical layout, including both combined actions and the nonstandard M5 mask.
_AXES = {
    "m1": ("signature", "head"), "m2": ("signature", "feet"),
    "m3": ("signature", "tilt"), "m4": ("signature", "lumbar"),
    "m1m2": ("duo", "both_heads"), "m3m4": ("duo", "both_tilts"),
    "m5": ("duo", "feet"),
}
_PRESETS = {
    "flat": "preset_flat", "zero": "preset_zero_g", "tv": "preset_tv",
    "antisnore": "preset_anti_snore", "m1m5": "preset_memory_1", "m2m6": "preset_memory_2",
}


def _vectors(name):
    return [json.loads(line) for line in (_FIXTURES / name).read_text().splitlines()]


def _transmit(route, command, inputs):
    if command == "stop":
        return app.stop(route)
    if command in _PRESETS:
        return app.recall(route, _PRESETS[command])
    if command.startswith("save_"):
        return app.save(_PRESETS[command[5:]])
    if command[0] == "m" and command.endswith(("up", "down")):
        motor = command.removesuffix("up").removesuffix("down")
        model, control = _AXES[motor]
        axis = next(axis for axis in app.LAYOUTS[model] if axis.key == control)
        return axis.frame(route, command.endswith("up"))
    if command == "checkMFP":
        return codec.mfp_query(inputs["page"])
    if command.startswith("check"):
        key = "settings" if command == "checkState" else command[5:].lower()
        return codec.QUERIES[route][key]
    if command == "calibrationTime":
        year, month, day, weekday, hour, minute, second = inputs["local"]
        now = datetime(year, month, day, hour, minute, second,
                       tzinfo=timezone(timedelta(hours=inputs["utc_offset_hours"])))
        assert now.isoweekday() == weekday
        return codec.clock(route, now)
    if command == "setupAlarm":
        hour, minute, days, mode, soft = inputs["other"]
        return codec.alarm(route, enabled=True, hour=hour, minute=minute, days=days, mode=mode, soft=soft)
    if command == "closeAlarm":
        return codec.alarm(route, enabled=False, hour=0, minute=0, days=0, mode=0, soft=0)
    if command == "lightTurnOnOff":
        return codec.light(route, not inputs.get("power"), 2 if inputs.get("mode") == "rgb" else 0,
                           bytes(inputs.get("channels", ())))
    control = {"timeUp": "timer", "waveUp": "mode", "strengHeadUp": "head", "strengFootUp": "foot"}[command]
    return codec.massage_step(route, control, inputs.get(control, 0))


@pytest.mark.parametrize(
    "route,inputs,expected",
    [pytest.param(route.lower(), inputs, expected, id=key)
     for key, route, inputs, expected in _vectors("dauphin_vectors.jsonl")],
)
def test_frozen_transmit_vectors(route, inputs, expected):
    assert _transmit(route, inputs["command"], inputs) == bytes.fromhex(expected)


@pytest.mark.parametrize(
    "route,raw,expected",
    [pytest.param(route.lower(), raw, expected, id=key)
     for key, route, raw, expected in _vectors("dauphin_notifications.jsonl")],
)
def test_frozen_receive_vectors(route, raw, expected):
    state = codec.parse(route, bytes.fromhex(raw))
    match expected["kind"]:
        case "light":
            assert state == codec.LightState(
                2 if expected["mode"] == "rgb" else 0, bool(expected["power"]), bytes(expected["channels"]),
            )
        case "mfp":
            assert state == codec.MfpPage(expected["page"], expected["next"], 0)
        case "alarm":
            assert state == codec.AlarmState(
                expected["hour"], expected["minute"], expected["week"], expected["mode"],
                bool(expected["open"]), expected["soft"],
            )
        case "massage" | "status" if route == "p1" or expected["kind"] == "massage":
            massage = expected.get("massage", expected)
            assert state == codec.MassageState(
                massage["head"], massage["foot"], massage["mode"], massage["timer"], massage["active"],
            )
        case _:
            assert state is None


def _client(*, write="write-without-response", notify="notify", service=NUS):
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True,
        services=FakeServices({
            "services": {service: [TX, RX]},
            "properties": {TX: [write], RX: [notify]},
        }),
        start_notify=AsyncMock(), stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(), disconnect=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    return client


async def _connected(route, model):
    coordinator = _FactoryCoordinator()
    coordinator.motor_pulse_count = 1
    coordinator.record_command_trace = MagicMock()
    coordinator.handle_controller_state_updates = MagicMock()
    client = coordinator.client = _client()
    bed = DauphinController(coordinator, route, model)
    await bed.async_discover_capabilities()
    await bed.start_notify()
    return bed, coordinator, client


@pytest.mark.parametrize("route", ["p1", "p2"])
async def test_cancel_and_repeat_stop_stay_on_original_receiver(route):
    bed, coordinator, client = await _connected(route, "duo")
    writes = []
    async def write(char, data, *, response):
        assert char is client.services.get_characteristic(TX)
        assert not response
        writes.append((round((asyncio.get_running_loop().time() - start) * 1000), data.hex()))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        task = asyncio.create_task(bed.hold_control("feet_down", 1000))
        await asyncio.sleep(245 / 1000)
        coordinator.cancel_command.set()
        await task
    down = "05028000000000" if route == "p1" else "aa000001010400020000"
    assert writes == [(0, down), (200, down), (245, STOP[route]), (345, STOP[route])]


@pytest.mark.parametrize("model", ["fjora", "confort"])
@pytest.mark.parametrize("route", ["p1", "p2"])
async def test_preset_release_and_memory_save_are_route_specific(route, model):
    bed, _, client = await _connected(route, model)
    assert bed.supports_memory_presets and bed.memory_slot_count == 2
    with virtual_clock():
        await bed.preset_memory(1)
        if route == "p2":
            await bed.program_memory_confirmed(1)
    packets = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
    if route == "p1":
        assert packets == ["05020001000000"] * 25 + [STOP[route]] * 2
    else:
        assert packets == ["aa000001030105", "aa000001050125"]


@pytest.mark.parametrize("route", ["p1", "p2"])
@pytest.mark.parametrize("error", [BleakError, ConnectionResetError])
async def test_failed_first_stop_still_attempts_second(route, error):
    bed, _, client = await _connected(route, "fjora")
    client.write_gatt_char.side_effect = [None, error("first STOP failed"), None]
    with virtual_clock():
        await bed.move_head_up()
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        _transmit(route, "m1up", {}).hex(), STOP[route], STOP[route],
    ]


async def test_delayed_stop_never_moves_to_replacement_connection():
    bed, coordinator, original = await _connected("p2", "fjora")
    first_stop = asyncio.Event()

    async def write(_char, data, *, response):
        if data.hex() == STOP["p2"]:
            first_stop.set()

    original.write_gatt_char.side_effect = write
    replacement = _client()
    with virtual_clock():
        task = asyncio.create_task(bed.move_head_up())
        await first_stop.wait()
        bed.on_disconnect()
        coordinator.client = replacement
        await task
    assert original.write_gatt_char.await_count == 2
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("name", ["SmartBed012", "sMARTbEDd_Unit"])
def test_shared_nerum_prefix_does_not_suggest_dauphin(name):
    result = detect_bed_type_detailed(_make_service_info(name, ADDRESS, service_uuids=[NUS]))
    assert result.bed_type != const.BED_TYPE_DAUPHIN
    assert const.BED_TYPE_DAUPHIN not in (result.ambiguous_types or ())


@pytest.mark.parametrize(
    "kwargs", [{"write": "write"}, {"notify": "read"}, {"service": "180a"}],
)
def test_receiver_requires_exact_uart_roles(kwargs):
    with pytest.raises(BedNotConnectedError):
        select_link(_client(**kwargs), ADDRESS)


@pytest.mark.parametrize(("ble_name", "route", "subscribes", "creates"), [
    ("Receiver", "p2", True, True),
    ("SMARTBED-123", "p1", True, True),
    ("sMaRtBeDd-123", "p2", True, True),
    ("SmartBed-123", "p2", True, False),
    ("SmartBedd-123", "p1", True, False),
    ("Receiver", "p2", False, False),
])
async def test_manual_setup_checks_notification_without_a_bed_write(
    hass, enable_custom_integrations, monkeypatch, ble_name, route, subscribes, creates,
):
    client = _client(notify="indicate")
    if not subscribes:
        client.start_notify.side_effect = BleakError("cannot subscribe")
    monkeypatch.setattr("custom_components.adjustable_bed.config_flow.get_discovered_service_info", lambda *_, **__: [])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(return_value=client))
    monkeypatch.setattr("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock(return_value=True))
    evidence, device = _fresh_gate("hci0", -55)
    device.name = ble_name
    monkeypatch.setattr("custom_components.adjustable_bed.config_flow.async_gate_connection", MagicMock(return_value=(evidence, device)))
    monkeypatch.setattr("custom_components.adjustable_bed.config_flow.async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": "user"})
    result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "select_by_app"})
    result = await answer_app(hass, result, const.BED_TYPE_DAUPHIN)
    result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await manager.async_configure(result["flow_id"], {
        const.CONF_PRODUCT_TYPE: "duo", const.CONF_PROTOCOL_VARIANT: route,
    })
    if result.get("step_id") == "finish_settings":
        result = await manager.async_configure(result["flow_id"], {
            CONF_NAME: "FJORA DUO", const.CONF_PREFERRED_ADAPTER: "auto",
        })
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    if creates:
        result = await manager.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][const.CONF_PROTOCOL_VARIANT] == route
        assert result["data"][const.CONF_MOTOR_COUNT] == 5
    else:
        assert not hass.config_entries.async_entries(const.DOMAIN)
    if creates or not subscribes:
        client.start_notify.assert_awaited_once()
    else:
        client.start_notify.assert_not_awaited()
    client.disconnect.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("route", "device_name", "local_name", "valid"), [
    ("p1", "sMaRtBeD-12", None, True),
    ("p1", "sMaRtBeDd-12", None, False),
    ("p2", "SmartBedd", "SmartBed", True),
    ("p2", "SmartBed", None, False),
    ("p1", "Receiver", "SmartBedd", False),
    ("p2", None, None, True),
])
async def test_live_factory_checks_recognized_names_only(route, device_name, local_name, valid):
    coordinator = _FactoryCoordinator()
    coordinator.entry.data[const.CONF_PRODUCT_TYPE] = "duo"
    client = _client()
    if valid:
        assert isinstance(await create_controller(
            coordinator, const.BED_TYPE_DAUPHIN, route, client,
            device_name=device_name, advertisement_local_name=local_name,
        ), DauphinController)
    else:
        with pytest.raises(BedNotConnectedError) as error:
            await create_controller(
                coordinator, const.BED_TYPE_DAUPHIN, route, client,
                device_name=device_name, advertisement_local_name=local_name,
            )
        assert error.value.translation_key == "dauphin_route_mismatch"
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()


async def test_p2_light_preserves_reported_channels_and_massage_uses_report():
    bed, _, client = await _connected("p2", "signature")
    callback = client.start_notify.await_args.args[1]
    rx = client.services.get_characteristic(RX)

    async def write(_char, data, *, response):
        assert not response
        if data == bytes.fromhex("2a0000048100"):
            callback(rx, bytearray.fromhex("2a000004810602013c5080c4"))

    client.write_gatt_char.side_effect = write
    callback(rx, bytearray.fromhex("2a000002810103235802355902"))
    with virtual_clock():
        await bed.lights_off()
        await bed._step_massage("head")
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "2a0000048100", "aa000004010602003c5080c4", "2a0000048100",
        "aa000002010152", "2a000002810103",
    ]


async def test_p2_startup_pages_follow_expected_reply_then_clock(monkeypatch):
    bed, _, client = await _connected("p2", "signature")
    callback = client.start_notify.await_args.args[1]
    rx = client.services.get_characteristic(RX)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dauphin.dt_util.now",
        lambda: datetime(2026, 12, 1, 19, 23, 42, tzinfo=timezone(timedelta(hours=1))),
    )
    writes = []

    async def write(_char, data, *, response):
        assert not response
        writes.append((round((asyncio.get_running_loop().time() - start) * 1000), data.hex()))
        if data.hex() == "2a000005810901ffff00002225124b":
            callback(rx, bytearray.fromhex("2a000005810e01000000000001"))
        if data.hex() == "2a000005810902ffff00002225124b":
            callback(rx, bytearray.fromhex("2a000005810e0202"))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        await bed.async_on_connect(SimpleNamespace(async_start_notify=bed.start_notify))
    assert writes == [
        (0, "2a000005810901ffff00002225124b"),
        (0, "2a000005810902ffff00002225124b"),
        (300, "aa00000301081a0c010213172a01"),
        (300, "2a000003810101"),
        (300, "2a000002810103"),
        (300, "2a0000048100"),
    ]


@pytest.mark.parametrize(("response", "expected"), [
    (None, None),
    ("2a000002810103235802355902", "aa000002010145"),
    ("2a000002810103f35802f55902", None),
])
async def test_p2_mode_cycle_waits_for_valid_feedback(response, expected):
    bed, _, client = await _connected("p2", "confort")
    callback = client.start_notify.await_args.args[1]
    rx = client.services.get_characteristic(RX)
    query = "2a000002810103"

    async def write(_char, data, **_kwargs):
        if data.hex() == query and response is not None:
            callback(rx, bytearray.fromhex(response))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        if expected is None:
            with pytest.raises(ServiceValidationError) as error:
                await bed._step_massage("mode")
            assert error.value.translation_key == "dauphin_massage_state_unknown"
        else:
            await bed._step_massage("mode")
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == (
        [query, expected, query] if expected is not None else [query]
    )


@pytest.mark.parametrize("route", ["p1", "p2"])
async def test_alarm_rejects_partial_week_then_writes_daily_and_reads_back(route):
    bed, _, client = await _connected(route, "confort")
    fields = {
        "enabled": True, "hour": 6, "minute": 45, "wake_action": "memory_1",
        "reference_time": datetime(2026, 12, 1, tzinfo=UTC),
        "confirm_custom_position": True,
    }
    with pytest.raises(ServiceValidationError):
        await bed.configure_alarm(AlarmRequest(weekdays=(1, 2), **fields))
    client.write_gatt_char.assert_not_awaited()
    with virtual_clock():
        await bed.configure_alarm(AlarmRequest(weekdays=tuple(range(7)), **fields))
    expected = (
        ["0705ff05062d00010100", "00c0"] if route == "p1"
        else ["aa000003020801ff0501062d0000", "2a000003810101"]
    )
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == expected


@pytest.mark.parametrize(("route", "enabled", "disabled", "expected"), [
    ("p1", "a50c0000ff05062d0001", "a50c0000000000000000", "0705ff05062d000101"),
    ("p2", "2a000003810101ff0501062d", "2a0000038101010000000000", "aa000003020801ff0501062d00"),
])
@pytest.mark.parametrize(("reported_flag", "saved_flag"), [(0, 0), (1, 1), (10, 0), (20, 0)])
async def test_disabled_alarm_does_not_replace_last_enabled_flag(
    route, enabled, disabled, expected, reported_flag, saved_flag,
):
    bed, coordinator, client = await _connected(route, "confort")
    coordinator.handle_controller_state_updates.side_effect = lambda *updates: (
        coordinator.controller_state.update((update.key, update.value) for update in updates)
    )
    callback = client.start_notify.await_args.args[1]
    rx = client.services.get_characteristic(RX)
    callback(rx, bytearray.fromhex(enabled) + bytearray((reported_flag,)))
    # A separate controller is built the next time the entry takes the link.
    bed.on_disconnect()
    bed = DauphinController(coordinator, route, "confort")
    await bed.async_discover_capabilities()
    await bed.start_notify()
    callback = client.start_notify.await_args.args[1]
    callback(rx, bytearray.fromhex(disabled) + bytearray((1 - saved_flag,)))
    with virtual_clock():
        await bed.configure_alarm(AlarmRequest(
            enabled=True, hour=6, minute=45, weekdays=tuple(range(7)), wake_action="memory_1",
            reference_time=datetime(2026, 12, 1, tzinfo=UTC), confirm_custom_position=True,
        ))
    assert client.write_gatt_char.await_args_list[0].args[1].hex() == f"{expected}{saved_flag:02x}"


@pytest.mark.parametrize("route", ["p1", "p2"])
async def test_startup_feedback_is_gated_by_layout(route):
    bed, _, client = await _connected(route, "fjora")
    with virtual_clock():
        await bed.async_on_connect(SimpleNamespace(async_start_notify=bed.start_notify))
    queries = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
    assert queries[-1] == ("00c0" if route == "p1" else "2a000003810101")
    assert len(queries) == (2 if route == "p1" else 3)


@pytest.fixture
async def p2_entry(
    hass, enable_custom_integrations, mock_coordinator_connected,
    mock_establish_connection, mock_async_ble_device_from_address,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="DAUPHIN", unique_id=ADDRESS, data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "DAUPHIN", const.CONF_BED_TYPE: const.BED_TYPE_DAUPHIN,
            const.CONF_PROTOCOL_VARIANT: "p2", const.CONF_PRODUCT_TYPE: "confort",
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_RELEASE,
        },
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.config.components.add(const.DOMAIN)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_async_ble_device_from_address.return_value.name = "SmartBedd-123"
    first, second = _client(), _client()
    mock_establish_connection.side_effect = [first, second]
    coordinator = AdjustableBedCoordinator(hass, entry)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    await coordinator.async_prime_offline_controller()
    await services.async_register_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, ["button"])
    await hass.async_block_till_done()
    try:
        yield coordinator, first, second, mock_establish_connection
    finally:
        for platform in list(async_get_platforms(hass, const.DOMAIN)):
            await platform.async_reset()
        await coordinator.async_shutdown()


def _button_id(hass, coordinator, key):
    entity_id = er.async_get(hass).async_get_entity_id(
        "button", const.DOMAIN, coordinator.entity_unique_id(key),
    )
    assert entity_id is not None
    return entity_id


async def test_confirmed_save_entities_back_card_and_public_services(hass, p2_entry, tmp_path):
    coordinator, first, _, establish = p2_entry
    snapshot = {"entities": {}, "states": {}}
    saves = {
        "program_memory_1": "aa000001050125", "program_memory_2": "aa000001050126",
        "dauphin_save_preset_zero_g": "aa000001050121", "dauphin_save_preset_tv": "aa000001050123",
        "dauphin_save_preset_anti_snore": "aa000001050124",
    }
    for key in (*saves, "preset_memory_1", "preset_memory_2"):
        entity_id = _button_id(hass, coordinator, key)
        registry_entry = er.async_get(hass).async_get(entity_id)
        state = hass.states.get(entity_id)
        assert registry_entry is not None and state is not None
        attrs = {
            attr: value for attr, value in state.attributes.items()
            if attr.startswith("card_") or attr in ("requires_confirmation", "held_control")
        }
        snapshot["entities"][entity_id] = {
            "entity_id": entity_id, "platform": registry_entry.platform,
            "translation_key": registry_entry.translation_key, "device_id": "receiver",
        }
        snapshot["states"][entity_id] = {
            "entity_id": entity_id, "state": state.state, "attributes": attrs,
        }
        if key in saves:
            assert attrs["requires_confirmation"] is True
            assert "held_control" not in attrs
            with pytest.raises(ServiceValidationError) as error:
                await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
            assert error.value.translation_key == "button_confirmation_required"
    establish.assert_not_awaited()
    with virtual_clock():
        for key, frame in saves.items():
            await hass.services.async_call(
                const.DOMAIN, "press_confirmed", {
                    "entity_id": _button_id(hass, coordinator, key), "confirmed": True,
                }, blocking=True,
            )
            assert first.write_gatt_char.await_args.args[1].hex() == frame

        save_entity = er.async_get(hass).async_get(_button_id(hass, coordinator, "program_memory_2"))
        assert save_entity is not None and save_entity.device_id is not None
        await hass.services.async_call(
            const.DOMAIN, "save_preset", {
                "device_id": save_entity.device_id, "preset": 2, "confirmed": True,
            }, blocking=True,
        )
        assert first.write_gatt_char.await_args.args[1].hex() == saves["program_memory_2"]
    fixture = _FIXTURES / "dauphin_card_metadata.json"
    actual = tmp_path / fixture.name
    actual.write_text(json.dumps(snapshot, indent=2) + "\n")
    assert fixture.exists() and snapshot == json.loads(fixture.read_text()), str(actual)


async def test_explicit_p2_stop_reconnects_after_public_recall_and_idle_handoff(hass, p2_entry):
    coordinator, first, second, establish = p2_entry
    with virtual_clock():
        await hass.services.async_call(
            "button", "press", {"entity_id": _button_id(hass, coordinator, "preset_memory_1")}, blocking=True,
        )
        assert first.write_gatt_char.await_args.args[1].hex() == "aa000001030105"
        coordinator.pause_disconnect_timer()
        await coordinator._async_idle_disconnect()
        assert not coordinator.is_connected
        await hass.services.async_call(
            "button", "press", {"entity_id": _button_id(hass, coordinator, "stop")}, blocking=True,
        )
    assert establish.await_count == 2
    assert [call.args[1].hex() for call in second.write_gatt_char.await_args_list][-3:] == [STOP["p2"], STOP["p2"], "aa0000010200"]
