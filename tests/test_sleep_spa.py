"""Sleep Spa saved receiver selection, through a real Home Assistant entry."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakClient
from bleak.exc import BleakError
from bluetooth_data_tools import monotonic_time_coarse
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.sleep_spa import controller as bed
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import past_fitting_apps
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE
from tests.test_config_flow import _open_options_form
from tests.test_detection import _make_service_info
from tests.test_okin_family_flow import finish_check, reconfigure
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
EMPTY_ALARMS = "a50c00" + "0063636363630100000000" * 2
CONFLICTING_ALARMS = "a50c007f00020203030306140001" + "0063636363630107000000"
STAR_STOP = "5a010310300fa5"
BITMAP_STOP = "05020000000000"


def layout(*, revision: bool = True, manufacturer: bool = True, write: bool = True, rx: bool = True):
    return {
        "services": {
            UART: [*([TX] if write else []), *([RX] if rx else [])],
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

    def prepare(*, maker=b"STAR", revision=True, manufacturer=True, revision_value=b"1.07", client=mock_bleak_client):
        client.write_gatt_char = AsyncMock()
        client.services = FakeServices(layout(revision=revision, manufacturer=manufacturer))

        async def read(char, **_kwargs):
            if char.uuid == REV:
                return revision_value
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
    variant: str = "auto",
    connection_mode: str = const.CONNECTION_MODE_IDLE,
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
            const.CONF_PROTOCOL_VARIANT: variant,
            const.CONF_MOTOR_COUNT: 3 if product == "s5000" else 4,
            const.CONF_CONNECTION_MODE: connection_mode,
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
        {"product_type": "s9000", "ble_device_name": "SLEEPSTAR"}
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
    assert ctrl.supports_lights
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
@pytest.mark.parametrize(
    ("name", "product"),
    (
        ("STAR254257", "s9000"),
        ("STAR254255", "s5000"),
        ("STAR254256", "s9000ai"),
        ("STAR254203", "s9000"),
        ("STAR254202", "s5000"),
        ("STAR255402", "s9000ai"),
    ),
)
async def test_progress_action_admits_next_axis_on_either_report(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, running, name, product,
):
    client = receiver()
    entry = entry_for(hass, name, product)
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
        ("button", "sleep_spa_volume_up", "Increase speaker volume", "audio", "volume_up"),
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
    notify(client, STATUS[:30] + "00" + STATUS[32:])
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
    assert frames(client) == ["05020800400000"] * 55 + [BITMAP_STOP]


@pytest.mark.parametrize(("maker", "saves", "stop"), [
    (b"STAR", ("5a0103103094a5", "5a0103103095a5"), STAR_STOP),
    (b"DOT", ("05020801000000", "05020804000000"), BITMAP_STOP),
])
async def test_numbered_memory_buttons_confirm_before_writing(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, maker, saves, stop
):
    client = receiver(maker=maker)
    entry = entry_for(hass, "STAR254257", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and await target.async_connect()
    await hass.async_block_till_done()
    for slot, frame in enumerate(saves, 1):
        save = entity_id(hass, "button", f"program_memory_{slot}")
        state = hass.states.get(save)
        assert state is not None and state.attributes.get("requires_confirmation") is True
        assert state.attributes["card_slot"] == slot
        client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError) as err:
            await call(hass, "button", "press", save)
        assert err.value.translation_key == "button_confirmation_required"
        assert not frames(client)
        await call(hass, const.DOMAIN, "press_confirmed", save, confirmed=True)
        # A pending position read may run before the save, never during it.
        query = "5ad000a5" if maker == b"STAR" else "00d0"
        expected = [frame] * 55 + [stop]
        sent = frames(client)
        assert all(packet == query for packet in sent[:-len(expected)])
        assert sent[-len(expected):] == expected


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


def device_id_for(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    registry = er.async_get(hass)
    device_id = next(iter(registry.entities.get_entries_for_config_entry_id(entry.entry_id))).device_id
    assert device_id is not None
    return device_id


async def set_alarm(hass: HomeAssistant, device_id: str, **fields) -> None:
    await hass.services.async_call(
        const.DOMAIN, "set_alarm", {"device_id": device_id, **fields}, blocking=True,
    )


def alarm_frames(client) -> list[str]:
    return [frame for frame in frames(client) if frame not in {"00d0", "5ad000a5"}]


def answer_alarm_query(client, report: str) -> None:
    async def respond(_char, data, **_kwargs):
        if data.hex() in {"5ac000a5", "00c0"}:
            notify(client, report)

    client.write_gatt_char.side_effect = respond


@pytest.mark.parametrize(
    ("product", "revision", "params", "alarm_frame"),
    (
        ("s5000", b"107", {"time": "00:45", "wake_action": "anti_snore",
         "confirm_custom_position": True, "light_color": "white", "massage_mode": "level_2",
         "duration": 20}, "5a160bff040163630202002d0001a5"),
        ("s9000", b"150", {"time": "12:30", "wake_action": "flat",
         "confirm_custom_position": True, "light_color": "purple", "massage_mode": "acoustic_2",
         "sound": "music_2", "duration": 30, "slot": 1}, "5a150bff0007050200030c1e0001a5"),
        ("s9000ai", b"200", {"time": "08:20", "light_color": "blue", "massage_mode": "normal_3",
         "sound": "music_3"}, "5a160bff63060303000108140001a5"),
    ),
)
async def test_advanced_alarm_via_shared_action(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver,
    product, revision, params, alarm_frame,
):
    client = receiver(maker=b"DOT", revision_value=revision)
    entry = entry_for(hass, "STAR254257", product)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    device_id = device_id_for(hass, entry)
    client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await set_alarm(hass, device_id, enabled=True, time="07:00", wake_action="flat")
    assert alarm_frames(client) == []
    answer_alarm_query(client, EMPTY_ALARMS)
    await set_alarm(hass, device_id, enabled=True, **{"slot": 2, **params})
    assert alarm_frames(client) == ["5ac000a5", "5a14074a0c1b07010203a5", alarm_frame, "5ac000a5"]

    client.write_gatt_char.reset_mock()
    await set_alarm(hass, device_id, enabled=False, slot=2)
    assert alarm_frames(client) == ["5ac000a5", "5a160b0063636363630100000000a5", "5ac000a5"]

    client.write_gatt_char.reset_mock()
    answer_alarm_query(client, CONFLICTING_ALARMS)
    with pytest.raises(ServiceValidationError) as error:
        await set_alarm(hass, device_id, enabled=True, slot=2, time="06:20")
    assert error.value.translation_key == "sleep_spa_alarm_conflict"
    assert alarm_frames(client) == ["5ac000a5"]
    assert hass.states.is_state(entity_id(hass, "binary_sensor", "sleep_spa_alarm_1"), "on")
    client.write_gatt_char.reset_mock()
    await set_alarm(hass, device_id, enabled=False, slot=1)
    assert alarm_frames(client) == ["5ac000a5", "5a150b7f00020203030306140000a5", "5ac000a5"]


@pytest.mark.parametrize("reply", ("missing", "truncated", "conflict_after_clock"))
async def test_alarm_write_waits_for_current_table_and_rechecks_at_submission(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, monkeypatch, reply,
):
    monkeypatch.setattr(bed, "_STATUS_TIMEOUT", 0.15)
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, "STAR254257", "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # Prior unsolicited data does not replace the reply to this check.
    notify(client, EMPTY_ALARMS)
    client.write_gatt_char.reset_mock()

    async def respond(_char, data, **_kwargs):
        frame = data.hex()
        if frame == "5ac000a5" and reply != "missing":
            notify(client, EMPTY_ALARMS[:-2] if reply == "truncated" else EMPTY_ALARMS)
        elif frame.startswith("5a1407") and reply == "conflict_after_clock":
            notify(client, CONFLICTING_ALARMS)

    client.write_gatt_char.side_effect = respond
    with pytest.raises(ServiceValidationError) as error:
        await set_alarm(
            hass, device_id_for(hass, entry), enabled=reply == "conflict_after_clock",
            slot=2, time="06:20",
        )
    if reply == "conflict_after_clock":
        assert error.value.translation_key == "sleep_spa_alarm_conflict"
        assert alarm_frames(client) == ["5ac000a5", "5a14074a0c1b07010203a5"]
    else:
        assert error.value.translation_key == "sleep_spa_alarm_state_unknown"
        assert alarm_frames(client) == ["5ac000a5"]


async def test_alarm_rejects_returning_conflict_after_current_reply(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, monkeypatch,
):
    monkeypatch.setattr(bed, "_INTERVAL", 0.01)
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, "STAR254257", "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    target = loaded_runtime(hass, entry.entry_id)
    assert isinstance(target, AdjustableBedCoordinator) and target.controller is not None
    client.write_gatt_char.reset_mock()
    write = target.controller._write_gatt_with_retry

    async def observe_query(uuid, command, **kwargs):
        if command.hex() == "5ac000a5":
            notify(client, CONFLICTING_ALARMS)
        await write(uuid, command, **kwargs)

    async def respond(_char, data, **_kwargs):
        if data.hex() == "5ac000a5":
            notify(client, EMPTY_ALARMS)
        elif data.hex().startswith("5a1407"):
            notify(client, CONFLICTING_ALARMS)

    monkeypatch.setattr(target.controller, "_write_gatt_with_retry", observe_query)
    client.write_gatt_char.side_effect = respond
    with pytest.raises(ServiceValidationError) as error:
        await set_alarm(hass, device_id_for(hass, entry), enabled=True, slot=2, time="06:20")
    assert error.value.translation_key == "sleep_spa_alarm_conflict"
    assert alarm_frames(client) == ["5ac000a5", "5a14074a0c1b07010203a5"]
    assert hass.states.is_state(entity_id(hass, "binary_sensor", "sleep_spa_alarm_1"), "on")


@pytest.mark.parametrize(("name", "revision", "old", "new", "query", "setting"), (
    ("STAR254257", b"160", ALARMS, CONFLICTING_ALARMS,
     "5ac000a5", "5a150b7f00020203030306140000a5"),
    ("STAR254202", b"149", "a50c00007f050706000100ff0408000001",
     "a50c00007f040915000100ff0408000001", "5ac000a5", "07057f0409150000a5"),
))
async def test_alarm_disable_preserves_report_received_while_waiting_for_gatt(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, monkeypatch,
    name, revision, old, new, query, setting,
):
    client = receiver(revision_value=revision)
    entry = entry_for(hass, name, "s9000" if name == "STAR254257" else "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    target = loaded_runtime(hass, entry.entry_id)
    assert isinstance(target, AdjustableBedCoordinator) and target.controller is not None
    controller = target.controller
    client.write_gatt_char.reset_mock()
    write = controller._write_gatt_with_retry
    setting_waits = asyncio.Event()
    lane_locked = asyncio.Event()
    lane_release = asyncio.Event()
    lane_task = None

    async def hold_lane():
        async with controller._ble_lock:
            lane_locked.set()
            await lane_release.wait()

    async def respond(_char, data, **_kwargs):
        if data.hex() == query and lane_task is None:
            notify(client, old)

    async def observe_setting(uuid, command, **kwargs):
        nonlocal lane_task
        if kwargs.get("track_command_write") and lane_task is None:
            lane_task = asyncio.create_task(hold_lane())
            await lane_locked.wait()
            setting_waits.set()
        await write(uuid, command, **kwargs)

    client.write_gatt_char.side_effect = respond
    monkeypatch.setattr(controller, "_write_gatt_with_retry", observe_setting)
    task = asyncio.create_task(set_alarm(hass, device_id_for(hass, entry), enabled=False))
    try:
        await asyncio.wait_for(setting_waits.wait(), 2)
        assert controller._ble_lock.locked() and alarm_frames(client) == [query]
        notify(client, new)
    finally:
        lane_release.set()
        await asyncio.wait_for(task, 2)
        if lane_task is not None:
            await lane_task
    assert alarm_frames(client) == [query, setting, query]


@pytest.fixture
def spa_receivers(
    hass, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, enable_custom_integrations, receiver,
):
    right_address = "AA:BB:CC:DD:EE:52"
    left = receiver()
    right = receiver(maker=b"DOT", client=MagicMock(is_connected=False))
    clients = {ADDRESS: left, right_address: right}
    names = {ADDRESS: "STAR254257", right_address: "STAR254203"}
    writes = []
    reports = dict.fromkeys(clients, EMPTY_ALARMS)
    for address, client in clients.items():
        client.is_connected = False

        async def send(_char, data, *, owned=address, **_kwargs):
            frame = data.hex()
            writes.append((owned, frame))
            if frame == "5ac000a5":
                notify(clients[owned], reports[owned])

        async def close(*, owned=address):
            clients[owned].is_connected = False

        client.write_gatt_char.side_effect = send
        client.disconnect = AsyncMock(side_effect=close)

    def advertised(_hass, address, **_kwargs):
        return SimpleNamespace(address=address, name=names[address], details={"source": "local"})

    async def establish(_class, device, _name, **_kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_async_ble_device_from_address.side_effect = advertised
    mock_establish_connection.side_effect = establish
    return SimpleNamespace(
        names=names, clients=clients, right=right_address, reports=reports, writes=writes,
    )


@pytest.fixture(params=(const.PAIR_CONNECTION_MODE_CONCURRENT, const.PAIR_CONNECTION_MODE_SEQUENTIAL))
async def sleep_spa_pair(hass, spa_receivers, request):
    names = spa_receivers.names
    right_address = spa_receivers.right

    def side(address: str) -> dict:
        return {
            CONF_ADDRESS: address, CONF_NAME: names[address],
            const.CONF_BED_TYPE: const.BED_TYPE_SLEEP_SPA,
            const.CONF_BLE_DEVICE_NAME: names[address], const.CONF_PRODUCT_TYPE: "s9000",
            const.CONF_MOTOR_COUNT: 4, const.CONF_PROTOCOL_VARIANT: "auto",
        }

    data = build_pair_entry_data(side(ADDRESS), side(right_address), name="Pair")
    data[CONF_PAIR_CONNECTION_MODE] = request.param
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Pair", version=5, minor_version=14, data=data,
        unique_id=data[const.CONF_PAIR_ID],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    spa_receivers.entry = entry
    return spa_receivers


@pytest.fixture
async def release_receivers(hass, spa_receivers):
    buttons = []
    beds = []
    for address, name in spa_receivers.names.items():
        entry = entry_for(
            hass, name, "s9000", address=address, connection_mode=const.CONNECTION_MODE_RELEASE,
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        beds.append(loaded_runtime(hass, entry.entry_id))
        buttons.append(er.async_get(hass).async_get_entity_id(
            "button", const.DOMAIN, f"{address}_program_memory_1",
        ))

    spa_receivers.writes.clear()
    return beds, buttons


async def test_confirmed_save_keeps_early_receiver_until_last_button_finishes(
    hass, monkeypatch, spa_receivers, release_receivers,
):
    from custom_components.adjustable_bed.button import ControllerActionButton

    beds, buttons = release_receivers
    first_done = asyncio.Event()
    released = asyncio.Event()
    first = spa_receivers.clients[ADDRESS]
    disconnect = first.disconnect

    async def handoff():
        await disconnect()
        released.set()

    monkeypatch.setattr(first, "disconnect", handoff)
    press = ControllerActionButton.async_press_confirmed

    async def staggered(button, confirmed, **kwargs):
        if button.entity_id == buttons[0]:
            # Let the normal handoff expire before the other receiver can write.
            monkeypatch.setattr(beds[0], "_idle_disconnect_delay", lambda: 0)
            try:
                await press(button, confirmed, **kwargs)
            finally:
                first_done.set()
        else:
            await first_done.wait()
            for _ in range(10):
                await asyncio.sleep(0)
            await press(button, confirmed, **kwargs)

    monkeypatch.setattr(ControllerActionButton, "async_press_confirmed", staggered)
    await hass.services.async_call(
        const.DOMAIN, "press_confirmed", {"entity_id": buttons, "confirmed": True}, blocking=True,
    )
    assert (ADDRESS, "5a0103103094a5") in spa_receivers.writes
    assert (spa_receivers.right, "05020801000000") in spa_receivers.writes
    async with asyncio.timeout(2):
        await released.wait()
    assert not beds[0].is_connected


async def test_pending_preset_keeps_its_link_when_an_older_batch_finishes(
    hass, monkeypatch, release_receivers,
):
    from custom_components.adjustable_bed import services

    beds, buttons = release_receivers
    registry = er.async_get(hass)
    devices = [registry.async_get(button).device_id for button in buttons]
    with ExitStack() as older:
        older.enter_context(beds[1].hold_command_connection())

        async def after_preflight(*args, **kwargs):
            older.close()
            assert beds[1].is_connected and beds[1]._disconnect_timer is None
            raise asyncio.CancelledError

        monkeypatch.setattr(services, "_execute_preflighted", after_preflight)
        with pytest.raises(asyncio.CancelledError):
            await hass.services.async_call(
                const.DOMAIN, "save_preset",
                {"device_id": devices, "preset": 1, "confirmed": True}, blocking=True,
            )
    assert all(runtime._disconnect_timer is not None for runtime in beds)


@pytest.mark.parametrize("sleep_spa_pair", [const.PAIR_CONNECTION_MODE_SEQUENTIAL], indirect=True)
async def test_cancelled_save_releases_ready_sequential_side(hass, sleep_spa_pair, receiver):
    from custom_components.adjustable_bed.services import _Selection, async_confirmed_save_batch

    pair = loaded_runtime(hass, sleep_spa_pair.entry.entry_id)
    child = pair.children[const.SIDE_LEFT]
    address = "AA:BB:CC:DD:EE:54"
    sleep_spa_pair.names[address] = "STAR254257"
    sleep_spa_pair.clients[address] = receiver(client=MagicMock(is_connected=False, disconnect=AsyncMock()))
    entry = entry_for(hass, "STAR254257", "s9000", address=address)
    assert await hass.config_entries.async_setup(entry.entry_id)
    other = loaded_runtime(hass, entry.entry_id)

    async with pair.async_own_link(child):
        assert await child.async_ensure_connected()
    selection = _Selection.capture([(pair, const.SIDE_LEFT), (other, const.SIDE_BOTH)])
    with pytest.raises(asyncio.CancelledError):
        async with async_confirmed_save_batch([selection]):
            assert child.is_connected and other.is_connected
            assert child._disconnect_timer is None
            raise asyncio.CancelledError
    for runtime in (child, other):
        timer = runtime._disconnect_timer
        assert timer is not None and not timer.cancelled()


@pytest.mark.parametrize("target", ["left", "both", "children", "tv"])
async def test_stop_during_authorization_cancels_save(
    hass, hass_admin_user, monkeypatch, sleep_spa_pair, target,
):
    entry = sleep_spa_pair.entry
    pair = loaded_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    left = f"{ADDRESS}_program_memory_1"
    keys = {
        "left": [left],
        "both": [f"{entry.unique_id}_program_memory_1_both"],
        "children": [left, f"{sleep_spa_pair.right}_program_memory_1"],
        "tv": [f"{ADDRESS}_sleep_spa_save_tv"],
    }
    registry = er.async_get(hass)
    saves = [registry.async_get_entity_id("button", const.DOMAIN, key) for key in keys[target]]
    for save in saves:
        assert save is not None and hass.states.get(save).attributes["requires_confirmation"]
    get_user = hass.auth.async_get_user

    async def stop_during_authorization(user_id):
        await pair.async_stop_command(side=const.SIDE_LEFT)
        return await get_user(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", stop_during_authorization)
    sleep_spa_pair.writes.clear()
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            const.DOMAIN, "press_confirmed", {"entity_id": saves, "confirmed": True},
            context=Context(user_id=hass_admin_user.id), blocking=True,
        )
    assert err.value.translation_key == "action_stopped"
    save_frames = {"5a0103103094a5", "05020801000000", "5a0103103092a5", "05020800400000"}
    assert not any(frame in save_frames for _, frame in sleep_spa_pair.writes)


@pytest.mark.parametrize("invalid_target", [False, True])
async def test_rejected_confirmation_never_starts_the_other_save(
    hass, monkeypatch, sleep_spa_pair, invalid_target,
):
    from custom_components.adjustable_bed.button import ControllerActionButton
    from custom_components.adjustable_bed.paired_topology import PairedSideError

    entry = sleep_spa_pair.entry
    pair = loaded_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    right = "preset_flat" if invalid_target else "program_memory_1"
    registry = er.async_get(hass)
    buttons = [
        registry.async_get_entity_id("button", const.DOMAIN, key)
        for key in (f"{ADDRESS}_program_memory_1", f"{sleep_spa_pair.right}_{right}")
    ]
    assert all(buttons)
    if not invalid_target:
        # Both buttons passed dispatch. Stop the left before either gets its link.
        press = ControllerActionButton._async_press
        ready = asyncio.Barrier(2)
        stopped = asyncio.Event()

        async def wait_for_stop(button, press_fn):
            if await asyncio.wait_for(ready.wait(), 2) == 0:
                await pair.async_stop_command(side=const.SIDE_LEFT)
                stopped.set()
            await asyncio.wait_for(stopped.wait(), 2)
            await press(button, press_fn)

        monkeypatch.setattr(ControllerActionButton, "_async_press", wait_for_stop)
    sleep_spa_pair.writes.clear()
    with pytest.raises((ServiceValidationError, PairedSideError)) as err:
        await hass.services.async_call(
            const.DOMAIN, "press_confirmed", {"entity_id": buttons, "confirmed": True}, blocking=True,
        )
    expected = "button_confirmation_required" if invalid_target else "action_stopped"
    errors = err.value.side_errors.values() if isinstance(err.value, PairedSideError) else [err.value]
    assert {getattr(error, "translation_key", None) for error in errors} == {expected}
    assert not any(frame in {"5a0103103094a5", "05020801000000"} for _, frame in sleep_spa_pair.writes)


@pytest.mark.parametrize("key", ["program_memory_1", "sleep_spa_save_tv"])
async def test_a_disabled_label_target_blocks_both_saves(hass, sleep_spa_pair, key):
    from homeassistant.helpers import label_registry as lr

    label = lr.async_get(hass).async_create("Save both sides").label_id
    registry = er.async_get(hass)
    left, right = [
        registry.async_get_entity_id("button", const.DOMAIN, f"{address}_{key}")
        for address in (ADDRESS, sleep_spa_pair.right)
    ]
    registry.async_update_entity(left, labels={label})
    registry.async_update_entity(right, labels={label}, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    assert hass.states.get(right) is None
    sleep_spa_pair.writes.clear()
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            const.DOMAIN, "press_confirmed", {"label_id": label, "confirmed": True}, blocking=True,
        )
    assert err.value.translation_key == "confirmed_live_button_unavailable"
    assert not any(frame in {"5a0103103094a5", "5a0103103092a5"} for _, frame in sleep_spa_pair.writes)


@pytest.mark.parametrize("target", ["both", "children", "save_preset"])
async def test_unreachable_receiver_blocks_both_saves(
    hass, sleep_spa_pair, mock_establish_connection, target,
):
    from homeassistant.exceptions import HomeAssistantError

    entry = sleep_spa_pair.entry
    pair = loaded_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    right = sleep_spa_pair.right
    keys = [f"{ADDRESS}_program_memory_1", f"{right}_program_memory_1"]
    if target == "both":
        keys = [f"{entry.unique_id}_program_memory_1_both"]
    registry = er.async_get(hass)
    buttons = [registry.async_get_entity_id("button", const.DOMAIN, key) for key in keys]
    establish = mock_establish_connection.side_effect

    async def offline(_class, device, name, **kwargs):
        if device.address == right:
            raise BleakError("Right receiver is out of range")
        return await establish(_class, device, name, **kwargs)

    mock_establish_connection.side_effect = offline
    await pair.children[const.SIDE_RIGHT].async_disconnect()
    sleep_spa_pair.writes.clear()
    device = dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, entry.unique_id), entry.entry_id)
    assert device is not None
    action = "save_preset" if target == "save_preset" else "press_confirmed"
    data = {"device_id": device.id, "preset": 1} if target == "save_preset" else {"entity_id": buttons}
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(const.DOMAIN, action, {**data, "confirmed": True}, blocking=True)
    assert not any(frame in {"5a0103103094a5", "05020801000000"} for _, frame in sleep_spa_pair.writes)


async def test_paired_alarm_queries_each_receiver_before_writing(hass, sleep_spa_pair):
    entry, clients, right_address = sleep_spa_pair.entry, sleep_spa_pair.clients, sleep_spa_pair.right
    reports, writes = sleep_spa_pair.reports, sleep_spa_pair.writes
    pair = dr.async_get(hass).async_get_device_by_identifier(
        (const.DOMAIN, entry.unique_id), entry.entry_id,
    )
    assert pair is not None

    reports[right_address] = CONFLICTING_ALARMS
    writes.clear()
    with pytest.raises(ServiceValidationError) as error:
        await set_alarm(hass, pair.id, enabled=True, time="06:20", slot=2)
    assert error.value.translation_key == "sleep_spa_alarm_conflict"
    assert [address for address, frame in writes if frame == "5ac000a5"] == [ADDRESS, right_address]
    assert not [frame for _, frame in writes if frame.startswith("5a160b")]

    reports[right_address] = EMPTY_ALARMS
    writes.clear()
    await set_alarm(hass, pair.id, enabled=True, time="06:20", slot=2)
    setting = "5a160bff63636363000106140001a5"
    assert [(address, frame) for address, frame in writes if frame == setting] == [
        (ADDRESS, setting), (right_address, setting),
    ]
    for address in clients:
        target_frames = [frame for owner, frame in writes if owner == address]
        assert "5ac000a5" in target_frames[:target_frames.index(setting)]


@pytest.mark.parametrize(
    ("name", "product", "firmware", "maker", "request_fields", "expected"),
    (
        ("STAR254201", "s5000", b"150", b"", {}, ["5a14074a0c1b07010203a5", "0705ff0507000001a5", "00c0"]),
        ("STAR254202", "s9000", b"200", b"", {}, ["074a0c1b07010203", "0705ff0507000001a5", "00c0"]),
        ("STAR254202", "s9000", b"149", b"STAR", {}, ["5a14074a0c1b07010203a5", "0705ff0507000001a5", "5ac000a5"]),
        ("STAR254201", "s9000", b"199", b"", {"slot": 2}, ["5a14074a0c1b07010203a5", "5a160bff63636363000107000001a5", "5ac000a5"]),
        ("STAR254202", "s9000ai", b"150", b"STAR", {"slot": 1}, ["5a14074a0c1b07010203a5", "5a150bff63636363000107000001a5", "5ac000a5"]),
        ("STAR254202", "s9000ai", b"200", b"", None, []),
        ("STAR254256", "s5000", b"150", b"STAR", None, []),
    ),
)
async def test_alarm_layout_dispatched_by_receiver_and_revision(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver,
    name, product, firmware, maker, request_fields, expected,
):
    client = receiver(maker=maker, revision_value=firmware)
    entry = entry_for(hass, name, product)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    device_id = device_id_for(hass, entry)
    client.write_gatt_char.reset_mock()
    if request_fields is None:
        with pytest.raises(ServiceValidationError):
            await set_alarm(hass, device_id, enabled=True, time="07:00")
    else:
        report = "a50c" + "00" * 15 if expected[1].startswith("0705") else EMPTY_ALARMS
        answer_alarm_query(client, report)
        await set_alarm(
            hass, device_id, enabled=True, time="07:00", confirm_custom_position=True, **request_fields,
        )
    assert alarm_frames(client) == ([expected[-1], *expected] if expected else [])


@pytest.mark.parametrize("name", ("STAR254255", "STAR254256", "STAR254202", "STAR25220100123456"))
async def test_legacy_sonic_steps_use_current_link_levels(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, monkeypatch, name,
):
    monkeypatch.setattr(bed, "_STATUS_TIMEOUT", 0.15)
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, name, "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    head = entity_id(hass, "number", "sleep_spa_head")
    both = entity_id(hass, "number", "sleep_spa_both")
    client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "number", "set_value", head, value=6)
    assert error.value.translation_key == "sleep_spa_sonic_level_unknown"
    assert frames(client) == ["5ab000a5"]
    client.write_gatt_char.reset_mock()
    level_report = STATUS[:22] + "62" + STATUS[24:]

    async def answer_sonic(_char, data, **_kwargs):
        if data.hex() == "5ab000a5":
            notify(client, level_report)

    client.write_gatt_char.side_effect = answer_sonic
    await call(hass, "number", "set_value", both, value=3)
    assert frames(client) == ["5ab000a5", "5a0103103060a5", STAR_STOP, "5a0103103063a5", STAR_STOP]
    client.write_gatt_char.reset_mock()
    level_report = STATUS[:22] + "33" + STATUS[24:]
    await call(hass, "number", "set_value", both, value=3)
    assert frames(client) == ["5ab000a5"]
    assert er.async_get(hass).async_get_entity_id(
        "button", const.DOMAIN, f"{ADDRESS}_sleep_spa_usb",
    ) is None


def raw_receiver_advertisement(name: str, manufacturer: dict[int, bytes]) -> bytes:
    local_name = name.encode()
    return bytes((len(local_name) + 1, 0x09)) + local_name + b"".join(
        bytes((len(payload) + 3, 0xFF)) + company.to_bytes(2, "little") + payload
        for company, payload in manufacturer.items()
    )


async def check_sleep_spa_receiver(hass: HomeAssistant, name: str):
    manager = hass.config_entries.flow
    form = await manager.async_init(const.DOMAIN, context={"source": "user"})
    flow = form["flow_id"]
    await manager.async_configure(flow, {CONF_ADDRESS: "select_by_app"})
    await manager.async_configure(
        flow, {const.CONF_BED_TYPE: "Sleep Spa Technology (S5000 / S9000)"},
    )
    await manager.async_configure(flow, {CONF_ADDRESS: ADDRESS})
    answers: dict[str, object] = {const.CONF_PRODUCT_TYPE: "s9000ai", const.CONF_BLE_DEVICE_NAME: name}
    if name == "STAR254257":
        answers["advanced"] = {const.CONF_PROTOCOL_VARIANT: "sleep_spa_f23"}
    form = await manager.async_configure(flow, answers)
    assert form["step_id"] == "finish_settings"
    result = await finish_check(hass, await manager.async_configure(flow, {CONF_NAME: "Bed"}))
    assert result["step_id"] == "verify_connection"
    return result


@pytest.mark.parametrize(
    ("name", "variant", "product"),
    (
        ("STAR254203", "auto", "s5000"), ("STAR254205", "auto", "s9000"),
        ("STAR255401", "auto", "s9000ai"), ("STAR255402", "auto", "s9000"),
        ("STAR255403", "auto", "s5000"), ("STAR254255", "sleep_spa_f23", "s9000"),
        ("STAR254256", "sleep_spa_f23", "s5000"), ("STAR254257", "sleep_spa_f23", "s9000ai"),
    ),
)
async def test_f23_receiver_routes_through_home_assistant(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, name, variant, product,
):
    client = receiver(maker=b"DOT")
    entry = entry_for(hass, name, product, variant=variant)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert frames(client)[0] == "5a14074a0c1b07010203a5"
    client.write_gatt_char.reset_mock()
    await call(hass, "button", "press", entity_id(hass, "button", "sleep_spa_cycle"))
    assert frames(client) == ["5a0103103070a5", STAR_STOP]
    if name.startswith(("STAR255402", "STAR255403")):
        notify(client, "a50f000100030102")
        target = loaded_runtime(hass, entry.entry_id)
        assert target is not None and target.controller is not None
        assert target.controller.protocol_diagnostics["kneading"] == {
            "head": True, "foot": False, "intensity": 2, "time_seconds": 258,
        }
    for suffix in ("play", "previous", "next"):
        assert er.async_get(hass).async_get_entity_id(
            "button", const.DOMAIN, f"{ADDRESS}_sleep_spa_{suffix}",
        ) is None


@pytest.mark.parametrize(
    ("name", "product", "axis", "expected", "stop"),
    (
        ("SMARTBED0", "s5000", "lumbar", "05020000001000", BITMAP_STOP),
        ("SMARTBED5", "s9000", "pillow", "05020000004000", BITMAP_STOP),
        ("SMARTBED8", "s9000ai", "pillow", "05020000004000", BITMAP_STOP),
        ("SMARTBED7", "s5000", "lumbar", "aa000001010410000000", "aa0000010200"),
        ("SMARTBEDe4", "s9000", "pillow", "aa000001010440000000", "aa0000010200"),
        ("SMARTBEDb1", "s9000ai", "pillow", "aa000001010440000000", "aa0000010200"),
        ("ELEVATE", "s9000", "legs", "5a0103103042a5", STAR_STOP),
    ),
)
async def test_independent_receiver_motor_path(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver,
    name, product, axis, expected, stop,
):
    client = receiver(revision=name == "ELEVATE")
    entry = entry_for(hass, name, product)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if name == "ELEVATE":
        assert frames(client) == ["5a0b00a5"]
    elif stop == BITMAP_STOP:
        assert frames(client) == []
    else:
        assert frames(client) == [
            "2a000005810901ffff00002225124b", "aa00000301081a0c1b0701020300", "2a0000058200",
        ]
    client.write_gatt_char.reset_mock()
    await call(hass, "cover", "open_cover", entity_id(hass, "cover", axis))
    assert frames(client) == [expected] * (1 if stop == "aa0000010200" else 2) + [stop]
    if stop == BITMAP_STOP:
        notify(client, "a50b0000025802030200000000010000")
        assert hass.states.is_state(entity_id(hass, "binary_sensor", "sleep_spa_light_on"), "on")
        assert hass.states.is_state(entity_id(hass, "binary_sensor", "sleep_spa_massage_active"), "on")
        assert hass.states.is_state(entity_id(hass, "sensor", "sleep_spa_massage_remaining"), "10")
    assert er.async_get(hass).async_get_entity_id(
        "number", const.DOMAIN, f"{ADDRESS}_position_back",
    ) is None


@pytest.mark.parametrize(
    ("name", "manufacturer", "revision"),
    [
        ("SMARTBED", {123: b"prefixDOT\x00" + bytes((selector,)) + b"tail"}, False)
        for selector in (0, 1, 2, 4, 0x31)
    ] + [
        (f"SMARTBED{suffix}", {}, False)
        for suffix in ("0", "1", "2", "4", "5", "8", "7", "94", "a2", "b2", "c4", "d6", "e4")
    ] + [
        ("SMARTBED71", {321: b"DOT\x00\x02"}, False),
        ("ELEVATE", {}, True),
        ("STAR254257", {}, True),
    ],
)
async def test_sleep_spa_selector_routes_through_setup(
    hass, enable_custom_integrations, receiver, name, manufacturer, revision,
):
    client = receiver(revision=revision)
    info = _make_service_info(name, ADDRESS, [UART])
    info.raw = raw_receiver_advertisement(name, manufacturer) if manufacturer else None
    info.advertisement.local_name = name
    detected = detect_bed_type_detailed(info)
    assert const.BED_TYPE_SLEEP_SPA in {detected.bed_type, *(detected.ambiguous_types or ())}
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, client)
        scanned_connectable = _make_service_info("Receiver", ADDRESS, [UART]) if name == "SMARTBED" else info
        stack.enter_context(patch.object(
            bluetooth, "async_last_service_info",
            side_effect=lambda _hass, _address, *, connectable=True: (
                scanned_connectable if connectable else info
            ),
        ))
        result = await check_sleep_spa_receiver(hass, name)
        assert frames(client) == []
        result = await manager.async_configure(result["flow_id"], {})
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["data"][const.CONF_MOTOR_COUNT] == (2 if name == "ELEVATE" else 4)
        if name == "STAR254257":
            assert result["data"][const.CONF_PROTOCOL_VARIANT] == "sleep_spa_f23"


@pytest.mark.parametrize("raw", (
    None, b"\x08\xff\x7b\x00DOT\x00\x02", b"\x09\x09SMARTBED",
))
async def test_cb24_selector_requires_name_and_manufacturer_in_one_packet(
    hass, enable_custom_integrations, receiver, raw,
):
    client = receiver(revision=False)
    info = _make_service_info("SMARTBED", ADDRESS, [UART], {123: b"DOT\x00\x02"})
    info.raw = raw
    info.advertisement.local_name = info.name
    info.advertisement.manufacturer_data = info.manufacturer_data
    info.advertisement.platform_data = ()
    detected = detect_bed_type_detailed(info)
    assert const.BED_TYPE_SLEEP_SPA not in {detected.bed_type, *(detected.ambiguous_types or ())}
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=info))
        result = await check_sleep_spa_receiver(hass, info.name)
        assert "retry" in result["data_schema"].schema["action"].config["options"]
        assert frames(client) == []
        client.start_notify.assert_not_awaited()
        manager.async_abort(result["flow_id"])


@pytest.mark.parametrize(("name", "accepted"), (("SMARTBED", False), ("SMARTBED0", True)))
async def test_cb24_bluez_merged_properties_only_admit_name_selector(
    hass, enable_custom_integrations, receiver, name, accepted,
):
    bluez = pytest.importorskip("bleak.backends.bluezdbus.scanner")
    observations = []

    def collect(device, advertisement):
        observations.append(bluetooth.BluetoothServiceInfoBleak.from_scan(
            "host", device, advertisement, monotonic_time_coarse(), True,
        ))

    scanner = bluez.BleakScannerBlueZDBus(collect, None, "active", bluez={})
    path = "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_51"
    initial = {"Address": ADDRESS, "Alias": name, "Name": name, "UUIDs": [UART]}
    scanner._handle_advertising_data(path, initial)
    marker = {123: b"DOT\x00\x02"}
    scanner._handle_advertising_data(path, {**initial, "ManufacturerData": marker})
    first, merged = observations
    assert first.manufacturer_data == {}
    assert merged.raw is None and merged.advertisement.platform_data
    assert merged.advertisement.local_name == name
    assert merged.advertisement.manufacturer_data == marker

    client = receiver(revision=False)
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=merged))
        result = await check_sleep_spa_receiver(hass, name)
        assert frames(client) == []
        client.start_notify.assert_not_awaited()
        if accepted:
            result = await manager.async_configure(result["flow_id"], {})
            assert result["type"] == FlowResultType.CREATE_ENTRY
        else:
            assert "retry" in result["data_schema"].schema["action"].config["options"]
            manager.async_abort(result["flow_id"])

    detected = detect_bed_type_detailed(merged)
    assert (const.BED_TYPE_SLEEP_SPA in {detected.bed_type, *(detected.ambiguous_types or ())}) is accepted


@pytest.mark.parametrize(("current_app", "next_app", "current_variant", "next_variant"), (
    ("Sleep Spa Technology (S5000 / S9000)", "Sleep Spa Technology (1.3.7)", "auto", "sleep_spa_f23"),
    ("Sleep Spa Technology (1.3.7)", "Sleep Spa Technology (S5000 / S9000)", "sleep_spa_f23", "auto"),
))
async def test_sleep_spa_reconfigure_names_both_routes(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver,
    current_app, next_app, current_variant, next_variant,
):
    name = "STAR254256"
    client = receiver()
    info = _make_service_info(name, ADDRESS, [UART])
    check_client = receiver(client=MagicMock(spec=BleakClient))
    check_client.is_connected = True

    async def disconnect():
        check_client.is_connected = False

    check_client.disconnect = AsyncMock(side_effect=disconnect)
    entry = entry_for(hass, name, "s9000", variant=current_variant)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    back = entity_id(hass, "cover", "back")
    client.write_gatt_char.reset_mock()
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, check_client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=info))
        form = await past_fitting_apps(hass, await reconfigure(hass, entry))
        assert form["step_id"] == "reconfigure_bed_type"
        flow = form["flow_id"]
        form = await manager.async_configure(flow, {const.CONF_BED_TYPE: next_app})
        if form["step_id"] == "reconfigure_route":
            form = await manager.async_configure(flow, {const.CONF_PROTOCOL_VARIANT: next_variant})
        assert form["step_id"] == "profile_questions"
        result = await manager.async_configure(flow, form["data_schema"]({
            const.CONF_PRODUCT_TYPE: "s9000", const.CONF_BLE_DEVICE_NAME: name,
        }))
        if result["type"] == FlowResultType.SHOW_PROGRESS:
            result = await finish_check(hass, result)
        assert result["step_id"] == "migration_confirm", result["description_placeholders"]
        assert entry.data[const.CONF_PROTOCOL_VARIANT] == current_variant
        assert not frames(check_client)
        assert result["description_placeholders"]["current"] == current_app
        assert result["description_placeholders"]["selection"] == next_app
        result = await manager.async_configure(flow, {"action": "apply"})
        assert result["reason"] == "migration_applied"
        assert result["description_placeholders"]["current"] == current_app
        assert result["description_placeholders"]["selection"] == next_app
    await hass.async_block_till_done()
    assert entry.data.get(const.CONF_PROTOCOL_VARIANT, "auto") == next_variant
    assert entity_id(hass, "cover", "back") == back


async def test_cb24_runtime_uses_complete_manufacturer_advertisement(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, monkeypatch,
):
    client = receiver(revision=False)
    named = _make_service_info("Receiver", ADDRESS, [UART])
    dot = _make_service_info("SMARTBED", ADDRESS, [UART])
    named.advertisement.local_name = "Receiver"
    dot.raw = raw_receiver_advertisement("SMARTBED", {777: b"DOT\x00\x02"})
    detected = detect_bed_type_detailed(dot)
    assert const.BED_TYPE_SLEEP_SPA in {detected.bed_type, *(detected.ambiguous_types or ())}
    monkeypatch.setattr(
        bluetooth, "async_last_service_info",
        lambda _hass, _address, *, connectable=True: named if connectable else dot,
    )
    entry = entry_for(hass, "SMARTBED", "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await call(hass, "cover", "open_cover", entity_id(hass, "cover", "pillow"))
    assert frames(client) == ["05020000004000"] * 2 + [BITMAP_STOP]


@pytest.mark.parametrize(("writer", "subscription"), ((False, True), (True, False)))
async def test_cb37_requires_writer_and_allows_missing_notify(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, writer, subscription,
):
    client = receiver(revision=False)
    client.services = FakeServices(layout(revision=False, write=writer, rx=subscription))
    entry = entry_for(hass, "SMARTBED7", "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id) == writer
    await hass.async_block_till_done()
    client.start_notify.assert_not_awaited()
    if writer:
        await call(hass, "cover", "open_cover", entity_id(hass, "cover", "back"))
        assert frames(client)[-2:] == ["aa000001010401000000", "aa0000010200"]
    else:
        assert frames(client) == []


@pytest.mark.parametrize(("mode", "maker", "special_frame"), (
    ("palette", b"STAR", "5a0103103079a5"),
    ("custom", b"STAR", "5a010310307aa5"),
    ("palette", b"DOT", "05020002000400"),
))
async def test_rgb_correction_repeats_35_without_stop(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, mode, maker, special_frame,
):
    client = receiver(maker=maker)
    entry = entry_for(hass, "STAR25220100012345", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client.write_gatt_char.reset_mock()
    await call(
        hass, "select", "select_option", entity_id(hass, "select", "sleep_spa_light_mode"), option=mode,
    )
    assert [frame for frame in frames(client) if frame not in {"00d0", "5ad000a5"}] == [special_frame] * 35


async def test_cb37_revision_sensor_displays_only_the_version_text(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver,
):
    client = receiver(revision=False)
    entry = entry_for(hass, "SMARTBED94", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    revision = entity_id(hass, "sensor", "sleep_spa_revision", enabled=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    notify(client, (b"\x2a\0\0\x05\x82\x0d OKIN-1.2    ").hex())
    assert hass.states.is_state(revision, "OKIN-1.2")
    notify(client, "2a000005827631323320202020202020202020")
    assert hass.states.is_state(revision, "v123")
    target = loaded_runtime(hass, entry.entry_id)
    assert target.controller.protocol_diagnostics["software_version_reply"] == "\x05\x82v123"


@pytest.mark.parametrize("cycle", [False, True])
async def test_cb37_brightness_cannot_restore_the_previous_custom_color(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, cycle, monkeypatch,
):
    monkeypatch.setattr(bed, "_STATUS_TIMEOUT", 0.15)
    client = receiver(revision=False)
    entry = entry_for(hass, "SMARTBED94", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    refresh = entity_id(hass, "button", "sleep_spa_refresh_light", enabled=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    level = er.async_get(hass).async_get_entity_id("number", const.DOMAIN, f"{ADDRESS}_light_level")
    assert level is not None
    notify(client, "2a000004810603000102032a")
    await call(hass, "number", "set_value", level, value=43)

    fresh = False

    async def light_response(_char, packet, **_kwargs):
        if packet.hex() == "2a0000048100":
            notify(client, "2a000004810603000102032b")
            if fresh:
                if cycle:
                    notify(client, "2a0000048106000100000000")
                else:
                    notify(client, "2a0000048106020600000000")
                notify(client, "2a0000048106030005060732")
                notify(client, "2a000004810603000102032b")
        elif not cycle and packet.hex() == "aa0000040106020600000000":
            notify(client, "2a000004810603000102032b")

    client.write_gatt_char.side_effect = light_response
    if cycle:
        await call(hass, "button", "press", entity_id(hass, "button", "sleep_spa_cycle"))
        notify(client, "2a000004810603000102032b")
    else:
        color = entity_id(hass, "select", "sleep_spa_light_color")
        await call(hass, "select", "select_option", color, option="blue")
    client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "number", "set_value", level, value=50)
    assert error.value.translation_key == "sleep_spa_light_color_unknown"
    assert frames(client) == []
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "button", "press", refresh)
    assert error.value.translation_key == "sleep_spa_light_color_unknown"
    assert frames(client) == ["2a0000048100"]
    fresh = True
    client.write_gatt_char.reset_mock()
    await call(hass, "button", "press", refresh)
    await call(hass, "number", "set_value", level, value=50)
    assert frames(client) == ["2a0000048100", "aa0000040106030005060732"]


async def test_cb37_configuration_and_rgb_report_drive_public_controls(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver,
):
    client = receiver(revision=False)
    entry = entry_for(hass, "SMARTBED94", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    target = loaded_runtime(hass, entry.entry_id)
    assert target is not None and target.controller is not None
    client.write_gatt_char.reset_mock()
    paged = asyncio.Event()

    async def observe(_char, packet, **_kwargs):
        if packet.hex() == "2a000005810980ffff00002225124b":
            paged.set()

    client.write_gatt_char.side_effect = observe
    notify(client, "2a000005810183010f0700120200000000000000")
    await asyncio.wait_for(paged.wait(), 2)
    assert frames(client) == [
        "2a000005810902ffff00002225124b", "2a000005810980ffff00002225124b",
    ]
    notify(client, "2a000005810e8302030100070034120000000000")
    notify(client, "2a000005810e8308010800000000000000000000")
    assert target.controller.protocol_diagnostics["configuration_loaded"] is True
    assert target.controller.protocol_diagnostics["peripherals"] == [1, 7, 8, 0x1234]

    client.write_gatt_char.reset_mock()
    notify(client, "2a0000048106000000000000")
    notify(client, "2a0000048106020000000000")
    lamp = entity_id(hass, "light", "under_bed_lights")
    assert hass.states.is_state(lamp, "off")
    notify(client, "2a000004810603000102032a")
    assert hass.states.is_state(lamp, "off")
    await asyncio.sleep(0.25)
    assert frames(client) == ["aa0000040106000100000000"]
    assert hass.states.is_state(lamp, "off")
    client.write_gatt_char.reset_mock()
    level = er.async_get(hass).async_get_entity_id("number", const.DOMAIN, f"{ADDRESS}_light_level")
    assert level is not None
    await call(hass, "number", "set_value", level, value=42)
    assert frames(client) == ["aa000004010603000102032a"]
    notify(client, "2a000002810101")
    massage = entity_id(hass, "switch", "sleep_spa_massage")
    assert hass.states.is_state(massage, "on")
    await call(hass, "switch", "turn_off", massage)
    assert frames(client)[-1] == "aa000002010141"


@pytest.mark.parametrize(("maker", "stop"), ((b"STAR", STAR_STOP), (b"DOT", BITMAP_STOP)))
async def test_acoustic_lease_renews_without_releasing_on_first_deadline(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, maker, stop,
):
    client = receiver(maker=maker)
    entry = entry_for(hass, "STAR254257", "s9000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    device_id = device_id_for(hass, entry)
    client.write_gatt_char.reset_mock()
    first_write = asyncio.Event()
    volume = "5a0103104016a5"

    async def observe(_char, data, **_kwargs):
        if data.hex() == volume:
            first_write.set()

    client.write_gatt_char.side_effect = observe

    async def hold() -> None:
        await hass.services.async_call(
            const.DOMAIN, "hold_control", {
                "device_id": device_id, "control": "volume_up", "duration": 0.45,
                "hold_owner": "speaker-test", "hold_generation": 1,
            }, blocking=True,
        )

    task = asyncio.create_task(hold())
    try:
        await asyncio.wait_for(first_write.wait(), 2)
        await asyncio.sleep(0.2)
        await asyncio.wait_for(hold(), 0.2)
        assert not task.done()
        assert stop not in frames(client)
        await asyncio.wait_for(task, 2)
        commands = [frame for frame in frames(client) if frame in (volume, stop)]
        assert len(commands) >= 5
        assert commands == [volume] * (len(commands) - 1) + [stop]
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize(("maker", "second_slot"), ((b"STAR", "on"), (b"DOT", "unknown")))
async def test_ordinary_alarm_reply_and_slot_zero_disable(
    hass, mock_coordinator_connected, enable_custom_integrations, receiver, maker, second_slot,
):
    client = receiver(maker=maker, revision_value=b"149")
    entry = entry_for(hass, "STAR254202", "s5000")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    report = "a50c00007f050706000100ff0408000001"
    answer_alarm_query(client, report)
    notify(client, report)
    assert hass.states.is_state(entity_id(hass, "binary_sensor", "sleep_spa_alarm_1"), "on")
    assert hass.states.is_state(entity_id(hass, "binary_sensor", "sleep_spa_alarm_2"), second_slot)
    client.write_gatt_char.reset_mock()
    await set_alarm(hass, device_id_for(hass, entry), enabled=False)
    query = "5ac000a5" if maker == b"STAR" else "00c0"
    assert alarm_frames(client) == [query, "07057f0507060000a5", query]
