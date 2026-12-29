"""Sleep Spa saved receiver selection, through a real Home Assistant entry."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.sleep_spa import controller as bed
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from scripts.wire_snapshot import FakeServices
from tests.test_config_flow import _open_options_form
from tests.test_detection import _make_service_info
from tests.test_okin_family_flow import finish_check
from tests.test_richmat_family_flow import setup_flow
from tests.test_vibradorm_family_flow import bluetooth_patches

ADDRESS = "AA:BB:CC:DD:EE:51"
UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
DIS = "0000180a-0000-1000-8000-00805f9b34fb"
REV = "00002a28-0000-1000-8000-00805f9b34fb"
MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
REPORT = "a50d00001ac8492037002a00000000000000"
STATUS = "a50b000004b0a3520102583409002f1012345600"
AUDIO = "a50e00020800002143658702005500000000808364070d"
ALARMS = "a50c00ff010304020102062d00017f070000000101071e0000"
STAR_STOP = "5a010310300fa5"
BITMAP_STOP = "05020000000000"


def layout(*, revision: bool = True, manufacturer: bool = True):
    return {
        "services": {
            UART: [TX, RX],
            DIS: [*([REV] if revision else []), *([MAKER] if manufacturer else [])],
        },
        "properties": {
            TX: ["write-without-response"],
            RX: ["notify"],
            REV: ["read"],
            MAKER: ["read"],
        },
    }


def notify(client, packet: str) -> None:
    callback = client.start_notify.call_args.args[1]
    callback(client.services.get_characteristic(RX), bytearray.fromhex(packet))


def frames(client) -> list[str]:
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


@pytest.fixture
def receiver(mock_bleak_client, monkeypatch):
    monkeypatch.setattr(bed.dt_util, "now", lambda: datetime(2026, 12, 27, 1, 2, 3))

    def prepare(*, maker=b"STAR", revision=True, manufacturer=True, client=mock_bleak_client):
        client.write_gatt_char = AsyncMock()
        client.services = FakeServices(layout(revision=revision, manufacturer=manufacturer))

        async def read(char, **_kwargs):
            if char.uuid == REV:
                return b"1.07"
            if isinstance(maker, Exception):
                raise maker
            return maker

        client.read_gatt_char = AsyncMock(side_effect=read)
        client.start_notify = AsyncMock()
        client.stop_notify = AsyncMock()
        return client

    return prepare


def entry_for(
    hass: HomeAssistant,
    name: str,
    product: str,
    *,
    address: str = ADDRESS,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        version=5,
        minor_version=14,
        title="Sleep Spa",
        unique_id=address,
        data={
            CONF_ADDRESS: address,
            CONF_NAME: "Sleep Spa",
            const.CONF_BED_TYPE: const.BED_TYPE_SLEEP_SPA,
            const.CONF_BLE_DEVICE_NAME: name,
            const.CONF_PRODUCT_TYPE: product,
            const.CONF_MOTOR_COUNT: 3 if product == "s5000" else 4,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
            const.CONF_MOTOR_PULSE_COUNT: 2,
        },
    )
    entry.add_to_hass(hass)
    return entry


def entity_id(hass: HomeAssistant, domain: str, key: str, *, enabled=False) -> str:
    registry = er.async_get(hass)
    prefix = f"controller_{domain}_" if domain in {"number", "select", "switch"} else ""
    result = registry.async_get_entity_id(domain, const.DOMAIN, f"{ADDRESS}_{prefix}{key}")
    assert result is not None, (domain, key)
    if enabled and (entry := registry.async_get(result)) and entry.disabled:
        registry.async_update_entity(result, disabled_by=None)
    return result


async def call(hass: HomeAssistant, domain: str, service: str, entity: str, **data) -> None:
    await hass.services.async_call(domain, service, {"entity_id": entity, **data}, blocking=True)


@pytest.mark.parametrize("prefix", ("STAR254255", "star254256", "Star254255", "Star254256", "Star254257"))
async def test_saved_receiver_discovery_and_setup_question(hass, prefix):
    name = f"{prefix}0001"
    flow = setup_flow(hass, name, bed_type=const.BED_TYPE_SLEEP_SPA)
    info = flow._discovery_info
    info.manufacturer_data = {}
    info.service_data = {}
    info.service_uuids = [UART]
    info.connectable = True
    result = detect_bed_type_detailed(info)
    assert result.bed_type == const.BED_TYPE_SLEEPYS_BOX25
    assert const.BED_TYPE_SLEEP_SPA in result.ambiguous_types
    form = await flow.async_step_profile_questions()
    assert "product_type" in {str(key) for key in form["data_schema"].schema}
    wrong = await flow.async_step_profile_questions(
        {"product_type": "s9000", "ble_device_name": "SMARTBED5"}
    )
    assert wrong["errors"] == {"ble_device_name": "sleep_spa_saved_receiver"}


def test_name_only_discovery_retains_legacy_candidates():
    result = detect_bed_type_detailed(_make_service_info("star254257", ADDRESS, []))
    assert result.bed_type == const.BED_TYPE_OKIN_CB35
    assert {const.BED_TYPE_SLEEPYS_BOX25, const.BED_TYPE_OCTO} <= set(result.ambiguous_types or [])
    assert const.BED_TYPE_SLEEP_SPA not in (result.ambiguous_types or [])


@pytest.mark.parametrize(
    ("advertised", "saved", "revision", "error"),
    (
        ("STAR254257", "STAR254257", True, None),
        ("STAR254255", "STAR254256", True, None),
        ("STAR254257", "STAR254257", False, "Software Revision characteristic (2A28)"),
        ("STAR254255", "STAR254257", True, "reports a different Sleep Spa model"),
        ("STAR254203", "STAR254257", True, "reports a different Sleep Spa model"),
        ("STAR254202", "STAR254257", True, "reports a different Sleep Spa model"),
        ("STAR255402", "STAR254257", True, "reports a different Sleep Spa model"),
        ("Star352201", "STAR254257", True, "reports a different Sleep Spa model"),
    ),
)
async def test_setup_checks_receiver_and_gatt_roles(
    hass, enable_custom_integrations, receiver, advertised, saved, revision, error
):
    client = receiver(revision=revision)
    info = _make_service_info(advertised, ADDRESS, [UART])
    info.advertisement.local_name = advertised
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=info))
        flow = (await manager.async_init(const.DOMAIN, context={"source": "user"}))["flow_id"]
        await manager.async_configure(flow, {CONF_ADDRESS: "select_by_app"})
        await manager.async_configure(
            flow, {const.CONF_BED_TYPE: "Sleep Spa Technology (S5000 / S9000)"}
        )
        form = await manager.async_configure(flow, {CONF_ADDRESS: ADDRESS})
        assert form["step_id"] == "profile_questions"
        form = await manager.async_configure(
            flow, {const.CONF_PRODUCT_TYPE: "s9000", const.CONF_BLE_DEVICE_NAME: saved}
        )
        assert form["step_id"] == "finish_settings"
        result = await finish_check(hass, await manager.async_configure(flow, {CONF_NAME: "Bed"}))
        assert result["step_id"] == "verify_connection"
        assert establish.await_args.kwargs["use_services_cache"] is False
        client.write_gatt_char.assert_not_awaited()
        client.read_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()
        if error:
            assert error in str(result["description_placeholders"])
            assert set(result["data_schema"].schema["action"].config["options"]) == {
                "retry",
                "change_app",
            }
            manager.async_abort(flow)
        else:
            result = await manager.async_configure(flow, {})
            assert result["type"] == FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_BLE_DEVICE_NAME] == saved
            assert result["data"][const.CONF_BED_TYPE] == const.BED_TYPE_SLEEP_SPA


@pytest.mark.parametrize("suffix", ("255", "256", "257"))
@pytest.mark.parametrize("maker", (b"StAr", b"Star "))
@pytest.mark.parametrize("product", ("s5000", "s9000"))
async def test_loaded_rgb_route_differs_from_historical_f23(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, suffix, maker, product
):
    client = receiver(maker=maker)
    entry = entry_for(hass, f"STAR254{suffix}0001", product)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    ctrl = target.controller
    assert isinstance(ctrl, bed.SleepSpaController)
    star = maker == b"StAr"
    startup = (["5a0b00a5"] if star else []) + (
        ["5a14074a0c1b07010203a5"] if suffix == "257" else []
    )
    assert frames(client)[: len(startup)] == startup
    if suffix != "257":
        assert "5a14074a0c1b07010203a5" not in frames(client)
    assert all(call.kwargs["response"] is False for call in client.write_gatt_char.await_args_list)
    cycle = entity_id(hass, "button", "sleep_spa_cycle")
    registered = er.async_get(hass).async_get(cycle)
    assert registered is not None and registered.translation_key == "sleep_spa_cycle"
    state = hass.states.get(cycle)
    assert state is not None and state.name.endswith("Cycle light color")
    assert state.attributes["icon"] == "mdi:gesture-tap"
    assert state.attributes["card_section"] == "lighting"
    assert state.attributes["card_role"] == "cycle"
    client.write_gatt_char.reset_mock()
    await call(hass, "button", "press", cycle)
    old_f23 = ["5a0103103070a5", STAR_STOP]
    assert frames(client) == (
        old_f23
        if suffix == "257"
        else [old_f23[0]] * 2 + [STAR_STOP]
        if star
        else ["05020004000000"] * 2 + [BITMAP_STOP]
    )
    client.write_gatt_char.reset_mock()
    await target.async_execute_controller_command(lambda c: c.read_light_state())
    assert frames(client) == ["5ab000a5" if star or suffix == "257" else "00b0"]
    assert ctrl.supports_lights == (suffix == "257")
    notify(client, STATUS)
    notify(client, REPORT[:-2] + "01")
    await hass.async_block_till_done()
    assert hass.states.is_state(entity_id(hass, "binary_sensor", "sleep_spa_moving"), "on")
    if suffix != "257":
        assert hass.states.is_state(entity_id(hass, "binary_sensor", "sleep_spa_light_on"), "on")
        registry = er.async_get(hass)
        assert (
            registry.async_get_entity_id(
                "button", const.DOMAIN, f"{ADDRESS}_sleep_spa_refresh_alarm"
            )
            is None
        )


@pytest.mark.parametrize(
    ("maker", "manufacturer"), [(b"", False), (BleakError("read failed"), True)]
)
async def test_optional_manufacturer_defaults_to_bitmap(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, maker, manufacturer
):
    client = receiver(maker=maker, manufacturer=manufacturer)
    entry = entry_for(hass, "STAR254257", "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    assert frames(client)[0] == "5a14074a0c1b07010203a5"
    assert "5a0b00a5" not in frames(client)


async def test_missing_software_revision_blocks_sender(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver
):
    client = receiver(revision=False)
    entry = entry_for(hass, "STAR254257", "s5000")
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert loaded_runtime(hass, entry.entry_id) is None
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("name", ("STAR2542030099", "Star352201011800"))
async def test_conflicting_receiver_never_starts_session(
    hass, mock_coordinator_connected, mock_async_ble_device_from_address,
    enable_custom_integrations, receiver, name
):
    client = receiver()
    mock_async_ble_device_from_address.return_value.name = name
    entry = entry_for(hass, "STAR254257", "s5000")
    assert not await hass.config_entries.async_setup(entry.entry_id)
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("product", ("s5000", "s9000"))
@pytest.mark.parametrize(("model_code", "model"), [(1, "USDMQAH"), (2, "XBUQ"), (3, "M26-965A")])
async def test_model_feedback_retains_base_controls(
    hass,
    mock_coordinator_connected,
    enable_custom_integrations,
    receiver,
    product,
    model_code,
    model,
):
    client = receiver()
    entry = entry_for(hass, "STAR254257", product)
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    ctrl = target.controller
    assert isinstance(ctrl, bed.SleepSpaController)
    notify(client, REPORT)
    notify(client, f"5abc10{model_code:02x}0000")
    notify(client, "5abc10040000")
    notify(client, STATUS)
    notify(client, ALARMS)
    await hass.async_block_till_done()
    assert ctrl.model and ctrl.model[0] == model
    assert list(target.position_data.items()) == [
        ("back", 26.0),
        ("legs", 73.0),
        ("lumbar", 55.0),
        *([("pillow", 42.0)] if product == "s9000" else []),
    ]
    assert hass.states.is_state(entity_id(hass, "binary_sensor", "sleep_spa_alarm_1"), "on")
    intensity = hass.states.get(entity_id(hass, "number", "sleep_spa_head"))
    assert intensity is not None
    assert float(intensity.state) == (4 if product == "s9000" else 1)
    client.write_gatt_char.reset_mock()
    await call(hass, "switch", "turn_on", entity_id(hass, "switch", "sleep_spa_massage"))
    assert frames(client) == (
        ["5ae00411030300a5"] * 2 if product == "s9000" else ["5a0103103058a5"] * 2
    ) + [STAR_STOP]


@pytest.mark.parametrize("product", ("s5000", "s9000"))
async def test_massage_timer_off_from_command_and_report(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, product
):
    client = receiver()
    entry = entry_for(hass, "STAR254257", product)
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    timer = er.async_get(hass).async_get_entity_id("select", const.DOMAIN, f"{ADDRESS}_massage_timer")
    assert timer is not None
    await call(hass, "select", "select_option", timer, option="Off")
    assert hass.states.is_state(timer, "Off")
    await call(hass, "select", "select_option", timer, option="10 min")
    assert hass.states.is_state(timer, "10 min")
    notify(client, "a50b" + "00" * 18)
    assert hass.states.is_state(timer, "Off")


@pytest.mark.parametrize("running", (False, True))
async def test_progress_action_admits_next_axis_on_either_report(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, running
):
    client = receiver()
    entry = entry_for(hass, "STAR254257", "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    notify(client, REPORT)
    target_device = next(
        iter(er.async_get(hass).entities.get_entries_for_config_entry_id(entry.entry_id))
    ).device_id
    client.write_gatt_char.reset_mock()

    async def respond(_char, data, **_kwargs):
        if data.hex() in ("5af003003200a5", "5af003013c00a5"):
            # The bed may still report identical positions when the second target arrives.
            reply = bytearray.fromhex(REPORT)
            reply[4], reply[17] = 31, int(running)
            notify(client, reply.hex())

    client.write_gatt_char.side_effect = respond
    await hass.services.async_call(
        const.DOMAIN,
        "set_positions",
        {
            "device_id": target_device,
            "positions": [
                {"motor": "back", "position": 50},
                {"motor": "legs", "position": 60},
                {"motor": "lumbar", "position": 40},
            ],
        },
        blocking=True,
    )
    assert [p for p in frames(client) if p.startswith("5af0")] == [
        "5af003003200a5",
        "5af003013c00a5",
        "5af003022800a5",
    ]
    await target.async_stop_command()
    assert frames(client)[-2:] == [STAR_STOP, "5af003070000a5"]


@pytest.mark.parametrize("path", ("set_position", "set_positions", "number"))
async def test_matching_seek_replaces_live_position(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, path
):
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, "STAR254257", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    await target.async_pause_position_hydration()
    device_id = next(
        iter(er.async_get(hass).entities.get_entries_for_config_entry_id(entry.entry_id))
    ).device_id
    notify(client, REPORT)
    client.write_gatt_char.reset_mock()

    async def respond(_char, data, **_kwargs):
        if data.hex() == "03f0070000":
            notify(client, REPORT)

    async def seek(value):
        if path == "number":
            slider = er.async_get(hass).async_get_entity_id(
                "number", const.DOMAIN, f"{ADDRESS}_back_position"
            )
            assert slider is not None
            await call(hass, "number", "set_value", slider, value=value)
        else:
            request = {"motor": "back", "position": value}
            data = request if path == "set_position" else {"positions": [request]}
            await hass.services.async_call(
                const.DOMAIN, path, {"device_id": device_id, **data}, blocking=True
            )

    client.write_gatt_char.side_effect = respond
    await seek(26)
    await seek(45)
    assert target.position_may_run
    await seek(26)
    assert [frame for frame in frames(client) if frame.startswith("03f0")] == [
        "03f0002d00", "03f0070000",
    ]
    assert not target.position_may_run


@pytest.mark.parametrize(
    ("pulses", "name", "action", "pulse"),
    (
        (1, "STAR254257", "open_cover", "5a0103103000a5"),
        (3, "STAR254256", "close_cover", "5a0103103001a5"),
        (15, "STAR254257", "close_cover", "5a0103103001a5"),
    ),
)
async def test_cover_tap_uses_saved_movement_pulses(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, pulses, name, action,
    pulse,
):
    client = receiver()
    entry = entry_for(hass, name, "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    form = await _open_options_form(hass, entry.entry_id)
    saved = await hass.config_entries.options.async_configure(
        form["flow_id"], {const.CONF_MOTOR_PULSE_COUNT: pulses}
    )
    assert saved["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    assert target.motor_pulse_count == pulses
    await target.async_pause_position_hydration()
    client.write_gatt_char.reset_mock()
    await call(hass, "cover", action, entity_id(hass, "cover", "back"))
    assert [frame for frame in frames(client) if frame != "5ad000a5"] == [
        *([pulse] * pulses), STAR_STOP,
    ]


async def test_sonic_and_usb_are_ordered_in_bitmap_motion_mode(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver
):
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, "STAR254257", "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    notify(client, AUDIO)
    await hass.async_block_till_done()
    assert hass.states.is_state(entity_id(hass, "select", "sleep_spa_eq_preset"), "game")
    for domain, key, name, section, role in (
        ("button", "sleep_spa_reading", "Reading", "presets", None),
        ("button", "sleep_spa_play", "Play or pause audio", "audio", "play_pause"),
        ("select", "sleep_spa_light_color", "Light color", "lighting", "mood"),
    ):
        control = hass.states.get(entity_id(hass, domain, key))
        assert control is not None and control.name.endswith(name)
        assert control.attributes["card_section"] == section
        assert control.attributes.get("card_role") == role
    refresh = entity_id(hass, "button", "sleep_spa_refresh_sonic", enabled=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    refresh_state = hass.states.get(refresh)
    assert refresh_state is not None and refresh_state.attributes["card_section"] == "hidden"
    client.write_gatt_char.reset_mock()
    await call(hass, "button", "press", refresh)
    assert [p for p in frames(client) if p != "00d0"] == ["5ab000a5", "5ae000a5", "5ae000a5"]
    client.write_gatt_char.reset_mock()
    await call(hass, "button", "press", entity_id(hass, "button", "sleep_spa_usb"))
    assert frames(client) == ["5a0103105003a5", STAR_STOP, "5ab000a5", "5ae000a5"]
    client.write_gatt_char.reset_mock()

    async def answer_status(_char, data, **_kwargs):
        if data.hex() == "5ae000a5":
            notify(client, AUDIO)

    client.write_gatt_char.side_effect = answer_status
    notify(client, AUDIO)
    await call(hass, "button", "press", entity_id(hass, "button", "sleep_spa_bluetooth"))
    assert frames(client) == ["5ae000a5", "5a0103104031a5"]


@pytest.mark.parametrize("status", (None, "a50e0002", "bluetooth"))
async def test_bluetooth_audio_suppresses_exit_without_valid_away_mode(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, monkeypatch, status
):
    monkeypatch.setattr(bed, "_SPEAKER_STATUS_TIMEOUT", 0.05)
    client = receiver()
    entry = entry_for(hass, "STAR254257", "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    notify(client, AUDIO)
    client.write_gatt_char.reset_mock()

    async def answer_status(_char, data, **_kwargs):
        if status is not None and data.hex() == "5ae000a5":
            if status == "bluetooth":
                report = bytearray.fromhex(AUDIO)
                report[3] = report[11] = 0
                notify(client, report.hex())
            else:
                notify(client, status)

    client.write_gatt_char.side_effect = answer_status
    button = entity_id(hass, "button", "sleep_spa_bluetooth")
    if status == "bluetooth":
        await call(hass, "button", "press", button)
    else:
        with pytest.raises(ServiceValidationError) as error:
            await call(hass, "button", "press", button)
        assert error.value.translation_key == "sleep_spa_audio_input_unknown"
    assert frames(client) == ["5ae000a5"]


async def test_slow_write_handoff_releases_and_discards_old_notification(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver
):
    client = receiver()
    entry = entry_for(hass, "STAR254257", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    old_callback = client.start_notify.call_args.args[1]
    client.write_gatt_char.reset_mock()
    started, finish = asyncio.Event(), asyncio.Event()

    async def delay(_char, data, **_kwargs):
        if data.hex() == "5a0103103000a5":
            started.set()
            await finish.wait()

    client.write_gatt_char.side_effect = delay
    move = asyncio.create_task(
        target.async_execute_controller_command(lambda c: c.hold_control("back_up", 2000))
    )
    await asyncio.wait_for(started.wait(), 2)
    stop = asyncio.create_task(target.async_stop_command())
    await asyncio.sleep(0.05)
    assert not stop.done()
    finish.set()
    await asyncio.gather(move, stop)
    assert frames(client).count("5a0103103000a5") == 1
    assert STAR_STOP in frames(client)
    await target.async_disconnect("idle_timeout")
    client = receiver(maker=b"DOT")
    assert await target.async_connect()
    old_callback(None, bytearray.fromhex(REPORT))
    assert not target.position_data


@pytest.mark.parametrize("scenario", ("stop", "stalled_write", "audio", "position"))
async def test_sequential_pair_uses_current_link(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    receiver,
    monkeypatch,
    scenario,
):
    right_address = "AA:BB:CC:DD:EE:52"
    left_client = receiver()
    right_client = receiver(maker=b"DOT", client=MagicMock(is_connected=False))
    clients = {ADDRESS: left_client, right_address: right_client}
    events: list[tuple[str, str]] = []
    started, finish, aborted = asyncio.Event(), asyncio.Event(), asyncio.Event()
    position_queries = {"5ad000a5", "00d0"}
    progress_targets = {"5af003002d00a5", "03f0002d00"}
    progress_stops = {"5af003070000a5", "03f0070000"}
    moving: set[str] = set()
    replacing_position = False
    if scenario == "stalled_write":
        monkeypatch.setattr(bed, "_WRITE_TIMEOUT", 0.15)

    def advertised(_hass, address, **_kwargs):
        return SimpleNamespace(address=address, name="STAR254257", details={"source": "local"})

    async def establish(_class, device, _name, **_kwargs):
        client = clients[device.address]
        assert all(not other.is_connected for other in clients.values() if other is not client)
        client.is_connected = True
        events.append((device.address, "connect"))
        return client

    async def disconnect(address):
        clients[address].is_connected = False
        events.append((address, "disconnect"))

    async def write(address, _char, data, **_kwargs):
        content = data.hex()
        assert clients[address].is_connected
        events.append((address, content))
        if address == ADDRESS and content == "5a0103103000a5":
            started.set()
            try:
                await finish.wait()
            except asyncio.CancelledError:
                aborted.set()
                raise
        elif content == "5ae000a5":
            status = bytearray.fromhex(AUDIO)
            if address == right_address:
                status[11] = 0
            notify(clients[address], status.hex())
        elif scenario == "position":
            if content in progress_targets:
                moving.add(address)
            elif content in position_queries | progress_stops:
                if content in progress_stops:
                    moving.discard(address)
                report = bytearray.fromhex(REPORT)
                report[4] = 29 if replacing_position else 26
                report[17] = int(address in moving)
                notify(clients[address], report.hex())

    mock_async_ble_device_from_address.side_effect = advertised
    mock_establish_connection.side_effect = establish
    for address, client in clients.items():
        client.is_connected = False

        async def close(owned_address=address):
            await disconnect(owned_address)

        async def send(char, data, owned_address=address, **kwargs):
            await write(owned_address, char, data, **kwargs)

        client.disconnect = AsyncMock(side_effect=close)
        client.write_gatt_char.side_effect = send

    left = await AdjustableBedCoordinator.async_create(
        hass, entry_for(hass, "STAR254257-left", "s9000")
    )
    right = await AdjustableBedCoordinator.async_create(
        hass, entry_for(hass, "STAR254257-right", "s9000", address=right_address)
    )
    for coordinator in (left, right):
        await coordinator.async_prime_offline_controller()
    pair_entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "sleep-spa"})
    pair_entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass,
        pair_entry,
        {const.SIDE_LEFT: left, const.SIDE_RIGHT: right},
        connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    try:
        if scenario == "position":
            assert await pair.async_connect()
            await pair.async_execute_controller_command(
                lambda ctrl: ctrl.set_motor_position("back", 45), side=const.SIDE_BOTH
            )
            assert left.position_may_run and right.position_may_run
            assert all(not client.is_connected for client in clients.values())
            replacing_position = True
            events.clear()
            await pair.async_execute_controller_command(
                lambda ctrl: ctrl.set_motor_position("back", 29), side=const.SIDE_BOTH
            )
            assert [
                (address, frame) for address, frame in events if frame.startswith(("5af0", "03f0"))
            ] == [(ADDRESS, "5af003070000a5"), (right_address, "03f0070000")]
            assert not left.position_may_run and not right.position_may_run
            for address, stop in ((ADDRESS, "5af003070000a5"), (right_address, "03f0070000")):
                assert events.index((address, stop)) < events.index((address, "disconnect"))
            return

        if scenario == "audio":

            async def press(ctrl, key):
                spec = next(spec for spec in ctrl.controller_button_specs if spec.key == key)
                await spec.press_fn(ctrl)

            await pair.async_execute_controller_command(
                lambda ctrl: press(ctrl, "sleep_spa_refresh_speaker"), side=const.SIDE_BOTH
            )
            assert all(not client.is_connected for client in clients.values())
            events.clear()
            await pair.async_execute_controller_command(
                lambda ctrl: press(ctrl, "sleep_spa_bluetooth"), side=const.SIDE_BOTH
            )
            link_events = {
                "connect", "5ae000a5", "5a0103104031a5", "5a0103104023a5", STAR_STOP, "disconnect",
            }
            assert [
                (address, event) for address, event in events if event in link_events
            ] == [
                (ADDRESS, "connect"),
                (ADDRESS, "5ae000a5"),
                (ADDRESS, "5a0103104031a5"),
                (ADDRESS, "disconnect"),
                (right_address, "connect"),
                (right_address, "5ae000a5"),
                (right_address, "5a0103104023a5"),
                (right_address, STAR_STOP),
                (right_address, "disconnect"),
            ]
            return
        move = asyncio.create_task(
            pair.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("back_up", 1000),
                side=const.SIDE_BOTH,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=3)
        stopping = asyncio.create_task(pair.async_stop_command(side=const.SIDE_BOTH))
        await asyncio.sleep(0.05)
        assert not stopping.done()
        if scenario == "stalled_write":
            await asyncio.wait_for(aborted.wait(), timeout=1)
            await asyncio.wait_for(stopping, timeout=2)
            await asyncio.gather(move, return_exceptions=True)
        else:
            finish.set()
            await asyncio.gather(move, stopping)
        assert events.index((ADDRESS, STAR_STOP)) < events.index((ADDRESS, "disconnect"))
        assert events.count((ADDRESS, "5a0103103000a5")) == 1
        assert (right_address, "05020000000100") not in events
    finally:
        finish.set()
        await left.async_shutdown()
        await right.async_shutdown()


async def test_light_and_confirmed_memory_use_fixed_or_active_frames(
    hass,
    mock_coordinator_connected,
    enable_custom_integrations,
    receiver,
):
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, "STAR254257", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    notify(client, STATUS)
    await hass.async_block_till_done()
    lamp = entity_id(hass, "light", "under_bed_lights")
    assert hass.states.is_state(lamp, "on")
    client.write_gatt_char.reset_mock()
    await call(hass, "light", "turn_off", lamp)
    assert [p for p in frames(client) if p != "00d0"] == ["5a0103103074a5", STAR_STOP]
    save = entity_id(hass, "button", "sleep_spa_save_tv")
    client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "button", "press", save)
    assert err.value.translation_key == "button_confirmation_required"
    assert not frames(client)
    await call(hass, const.DOMAIN, "press_confirmed", save, confirmed=True)
    assert frames(client) == ["05020800400000"] * 110 + [BITMAP_STOP]


@pytest.mark.parametrize(("reported_position", "replace"), ((29, False), (31, True)))
async def test_same_axis_target_checks_threshold_after_releasing_pending_work(
    hass,
    mock_coordinator_connected,
    enable_custom_integrations,
    receiver,
    reported_position,
    replace,
):
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, "STAR254257", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    notify(client, REPORT)
    client.write_gatt_char.reset_mock()

    async def respond(_char, data, **_kwargs):
        if data.hex() == "03f0070000":
            reply = bytearray.fromhex(REPORT)
            reply[4] = reported_position
            notify(client, reply.hex())

    client.write_gatt_char.side_effect = respond
    await target.async_execute_controller_command(lambda c: c.set_motor_position("back", 45))
    await target.async_execute_controller_command(lambda c: c.set_motor_position("back", 26))
    assert [f for f in frames(client) if f.startswith("03f0")] == [
        "03f0002d00",
        "03f0070000",
        *(["03f0001a00"] if replace else []),
    ]


@pytest.mark.parametrize("stop_reply", ("duplicate", "silent", "truncated"))
async def test_replacement_wait_requires_position_feedback_after_stop_submission(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, stop_reply
):
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, "STAR254257", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    ctrl = target.controller
    assert isinstance(ctrl, bed.SleepSpaController)
    client.write_gatt_char.reset_mock()

    write_gatt = ctrl._write_gatt_with_retry

    async def before_submit(uuid, frame, **kwargs):
        if frame.hex() in {"03f0002d00", "03f0070000"}:
            # Establish the last report immediately before each actual GATT submission.
            notify(client, STATUS)
            notify(client, REPORT)
        await write_gatt(uuid, frame, **kwargs)

    async def respond(_char, data, **_kwargs):
        if data.hex() == "03f0070000":
            if stop_reply == "duplicate":
                notify(client, REPORT)
            elif stop_reply == "truncated":
                notify(client, "a50d00")
        elif data.hex() in {"03f0002d00", "03f0001400"}:
            notify(client, REPORT)

    client.write_gatt_char.side_effect = respond
    with (
        patch.object(ctrl, "_write_gatt_with_retry", side_effect=before_submit),
        patch.object(
            ctrl, "forward_controller_state_update", wraps=ctrl.forward_controller_state_update
        ) as publish,
    ):
        notify(client, REPORT)
        await target.async_execute_controller_command(lambda c: c.set_motor_position("back", 45))
        if stop_reply == "duplicate":
            await target.async_execute_controller_command(
                lambda c: c.set_motor_position("back", 20)
            )
        else:
            with pytest.raises(ServiceValidationError) as raised:
                await target.async_execute_controller_command(
                    lambda c: c.set_motor_position("back", 20)
                )
            assert raised.value.translation_key == "position_feedback_missing"

    # Only the STOP reply can advance a command while duplicate state stays suppressed.
    assert sum(update.args[0] is bed.MOVING for update in publish.call_args_list) == 3
    assert [frame for frame in frames(client) if frame.startswith("03f0")] == [
        "03f0002d00",
        "03f0070000",
        *(["03f0001400"] if stop_reply == "duplicate" else []),
    ]


async def test_replacement_wait_ends_when_its_link_is_replaced(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver
):
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, "STAR254257", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    old_callback = client.start_notify.call_args.args[1]
    notify(client, REPORT)
    client.write_gatt_char.reset_mock()
    stop_sent = asyncio.Event()

    async def respond(_char, data, **_kwargs):
        if data.hex() == "03f0070000":
            stop_sent.set()

    client.write_gatt_char.side_effect = respond
    await target.async_execute_controller_command(lambda c: c.set_motor_position("back", 45))
    replacement = asyncio.create_task(
        target.async_execute_controller_command(lambda c: c.set_motor_position("back", 20))
    )
    try:
        await asyncio.wait_for(stop_sent.wait(), 2)
        assert await target.async_disconnect("idle_timeout")
        assert [frame for frame in frames(client) if frame.startswith("03f0")] == [
            "03f0002d00",
            "03f0070000",
        ]
        client = receiver(maker=b"DOT")
        assert await target.async_connect()
        previous_positions = dict(target.position_data)
        late_report = bytearray.fromhex(REPORT)
        late_report[4] = 95
        old_callback(None, late_report)
        assert target.position_data == previous_positions
        with pytest.raises(BedNotConnectedError):
            await asyncio.wait_for(replacement, 2)
        assert not [frame for frame in frames(client) if frame.startswith("03f0")]
    finally:
        if not replacement.done():
            replacement.cancel()
            await asyncio.gather(replacement, return_exceptions=True)
