"""Solaire and Digital Sleep setup, per-side controls and link-scoped PV20 state."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import voluptuous as vol
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds.saatva_solaire import SolaireController
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.codec import smart_zone_bed as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_SAATVA_SOLAIRE,
    CONF_BED_TYPE,
    CONF_PRODUCT_TYPE,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import smart_zone_bed as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.saatva_solaire_vectors import DIGITAL_SLEEP_RX, RX, TX, UNREADABLE
from tests.state_helpers import state_writer
from tests.test_smart_zone_bed import ADDRESS, _client, _coordinator, _notify, _writes

SIZES = ("single_full", "single_twin_xl", "single_twin", "single_queen", "dual_cking", "dual_king", "dual_queen")


def pump():
    client = _client("FAP1")
    # FFE2 is present and not a Solaire notification source. The count is
    # across the whole table, including unrelated services.
    client.services.append(SimpleNamespace(
        uuid="other", characteristics=[
            SimpleNamespace(uuid=f"extra-{i}", handle=i, descriptors=[], properties=["read"]) for i in (5, 6)
        ],
    ))
    return client


def entry_device(hass, entry):
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return device.id


def test_pv20_transmit_vectors():
    frames = {
        "pressure": codec.EXTENDED_QUERY, "settings": codec.STATUS_QUERY,
        "on": codec.AUTO_FILL[True], "off": codec.AUTO_FILL[False],
    }
    for channel, selector in ((0, "0"), (1, "1")):
        for name, command in (
            ("check", codec.ChannelCommand.SELECT), ("increase", codec.ChannelCommand.FILL),
            ("decrease", codec.ChannelCommand.DEFLATE),
        ):
            frames[f"{name}_{channel}"] = codec.channel_frame(command, channel)
        for name, command in (
            ("recall_1", codec.SideCommand.RECALL), ("save_1", codec.SideCommand.SAVE),
            ("recall_2", codec.SideCommand.RECALL_SECOND), ("save_2", codec.SideCommand.SAVE_SECOND),
        ):
            frames[f"{name}_{channel}"] = codec.side_frame(command, selector)
    assert frames == TX


def test_solaire_reply_layouts_and_invalid_chunks():
    short = codec.ExtendedRetStatus(
        codec.PressureStatus((0, 0), 66, (10, 20), (30, 40)), (11, 21), (4660, 43981), None, None,
    )
    expected = [
        codec.PressureStatus((1, -128), 66, (10, 20), (30, 40)),
        codec.PressureStatus((0, 1), 66, (1, 2, 3, 4), (5, 6, 7, 8)),
        short, short,
        codec.ExtendedRetStatus(
            codec.PressureStatus((1, -126), 66, (33, 16), (16, 17)), (10, 11), (4660, 43981), -1, None,
        ),
        codec.ExtendedRetStatus(
            codec.PressureStatus((1, -126), 66, (33, 255), (16, 17)), (10, 11), (4660, 43981), -1, (48, 64),
        ),
        codec.UnreadableStatus(),
        codec.ExtendedRbdStatus(
            codec.PressureStatus((1, 2), 66, (1, 2, 3, 4), (5, 6, 7, 8)),
            (2057, 2571, 3085, 3599), (-155647, 515, 1029, 1543),
        ),
        codec.PumpId("123"), codec.PumpTime("2026-12-20 13:14:15"), codec.MovementCount(3),
        codec.PressureStatus((0, 0), 66, (10, 20), (30, 40)),
        None, codec.UnreadableStatus(), None, None, None,
    ]
    stream = codec.SolaireStream()
    for index, (chunks, result) in enumerate(zip(RX, expected, strict=True), 1):
        assert [stream.feed(chunk) for chunk in chunks] == [None] * (len(chunks) - 1) + [result], index


@pytest.mark.parametrize("size", [1, 7, 20])
@pytest.mark.parametrize(("frame", "pressures", "memory", "second"), DIGITAL_SLEEP_RX)
def test_digital_sleep_replies_survive_any_split(frame, pressures, memory, second, size):
    stream = codec.SolaireStream()
    *unfinished, reply = [stream.feed(frame[i:i + size]) for i in range(0, len(frame), size)]
    assert not any(unfinished)
    status = reply.ordinary if isinstance(reply, codec.ExtendedRetStatus) else reply
    assert (status.pressures, status.memory) == (pressures, memory)
    assert getattr(reply, "second_memory", None) == second
    # An unfinished reply gives way to the next header.
    assert stream.feed(frame[:9]) is None
    assert stream.feed(frame) == reply


@pytest.mark.parametrize("services", [[], [app.SERVICE]])
def test_case_sensitive_platform_name_and_explicit_app_choice(services):
    advert = SimpleNamespace(
        name="not the platform name", device=SimpleNamespace(name="FAP1"),
        address=ADDRESS, service_uuids=services, manufacturer_data={},
    )
    result = detect_bed_type_detailed(advert)
    assert result.bed_type == BED_TYPE_SAATVA_SOLAIRE
    assert config_flow._confident_auto_detect(result) is None
    assert standalone_only_app(result.bed_type) == "Saatva Solaire / Digital Sleep"
    advert.name = "FAP1"
    for name in (None, "FAP", "fap1", " FAP1", "6ZONE-1"):
        advert.device.name = name
        assert detect_bed_type_detailed(advert).bed_type != BED_TYPE_SAATVA_SOLAIRE


async def test_receiver_and_size_required_before_read_only_setup_check(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._manual_data = {CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_SAATVA_SOLAIRE}
    schema = (await flow.async_step_profile_questions())["data_schema"]
    assert schema is not None
    with pytest.raises(vol.Invalid):
        schema({})
    for size in SIZES:
        assert schema({CONF_PRODUCT_TYPE: size})[CONF_PRODUCT_TYPE] == size

    client = pump()
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, client))
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)

    async def probe(size):
        return await flow._probe_capabilities(
            ADDRESS, "auto", BED_TYPE_SAATVA_SOLAIRE, smart_zone_model=size,
        )

    assert (await probe("2ZONE")).smart_zone_bed_error == "solaire_receiver"
    client.name = "FAP"
    assert (await probe("dual_king")).smart_zone_bed_error == "solaire_receiver"
    connect.assert_not_awaited()
    client.name = "FAP1"
    report = await probe("dual_king")
    assert report.connected and report.writable_count == 1
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_settings_readback_survives_recall_and_failed_poll():
    client = pump()
    controller = SolaireController(_coordinator(client, "dual_queen"), app.SOLAIRE_LAYOUTS["dual_queen"])
    await controller.start_notify()
    await controller.send_control(TX["on"])
    await controller.send_control(TX["recall_2_1"])
    client.write_gatt_char.side_effect = [BleakError("busy"), None, None]
    with pytest.raises(BleakError):
        await controller.async_refresh_diagnostics()
    await controller.async_refresh_diagnostics()
    await controller.async_refresh_diagnostics()
    assert [data for data, _ in _writes(client)] == [
        TX["on"], TX["recall_2_1"], TX["settings"], TX["settings"], TX["pressure"],
    ]
    await controller.stop_notify()


async def test_a_pump_with_unreadable_extended_replies_is_polled_for_the_ordinary_one():
    client = pump()
    coordinator = _coordinator(client, "dual_king")
    state = {}
    coordinator.handle_controller_state_updates = state_writer(state)
    controller = SolaireController(coordinator, app.SOLAIRE_LAYOUTS["dual_king"])
    await controller.start_notify()
    await controller.async_refresh_diagnostics()
    _notify(client, UNREADABLE)
    assert state.get("solaire_side_1_pressure") is None
    await controller.async_refresh_diagnostics()
    await controller.async_refresh_diagnostics()
    refresh = next(spec for spec in controller.controller_button_specs if spec.key == "solaire_refresh_pressure")
    await refresh.press_fn(controller)
    assert [data for data, _ in _writes(client)] == [TX["pressure"], *[TX["settings"]] * 3]
    _notify(client, DIGITAL_SLEEP_RX[4][0])
    assert (state["solaire_side_1_pressure"], state["solaire_side_2_pressure"]) == (25, 25)
    assert state["solaire_side_1_memory_2"] is None
    controller.on_disconnect()
    assert controller.pressure_query == TX["pressure"]


async def test_subscription_and_partial_replies_belong_to_one_link(hass, monkeypatch):
    client = pump()
    coordinator = _coordinator(client, "dual_queen")
    coordinator.hass = hass
    state = {}
    coordinator.handle_controller_state_updates = state_writer(state)
    controller = await create_controller(
        coordinator, BED_TYPE_SAATVA_SOLAIRE, None, client, device_name=client.name,
    )
    assert isinstance(controller, SolaireController)
    client.services[1].characteristics.pop()
    with pytest.raises(BedNotConnectedError):
        await controller.start_notify()
    client.services[1] = pump().services[1]
    client.services[0].characteristics[0].properties = ["write"]
    with pytest.raises(BedNotConnectedError):
        await controller.start_notify()
    client.services[0] = pump().services[0]
    client.start_notify.side_effect = [BleakError("busy"), None]
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    await controller.start_notify()
    assert [call.args[0].uuid for call in client.start_notify.await_args_list] == [app.WRITE] * 2
    sleep.assert_awaited_once_with(0.1)
    for chunks in RX[6:11]:
        for chunk in chunks:
            _notify(client, chunk, 1)
    assert state["smart_zone_bed_pump_id"] == "123"
    assert state["smart_zone_bed_pump_time"] == "2026-12-20 13:14:15"
    assert state["smart_zone_bed_movement_count"] == 3
    assert controller.protocol_diagnostics["extended_rbd_status"]["adc"][0] == -155647
    for chunk in RX[5]:
        _notify(client, chunk, 1)
    assert state["solaire_side_1_memory_2"] == 48
    _notify(client, b"RBD>SP>", 1)
    replacement = coordinator.client = pump()
    coordinator.connection_generation += 1
    await controller.start_notify()
    _notify(client, RX[0][0], 1)
    _notify(replacement, b"0001420102030405060708\n")
    assert state["solaire_side_1_pressure"] is None
    _notify(replacement, RX[0][0])
    assert state["solaire_side_1_pressure"] == 15
    assert state["solaire_side_1_memory_2"] is None
    assert state["smart_zone_bed_pump_id"] is None
    assert state["solaire_active_side"] == "idle"
    coordinator.cancel_command.set()
    await controller.send_control(TX["increase_1"])
    await controller.stop_all()
    replacement.write_gatt_char.assert_not_awaited()
    await controller.stop_notify()


@pytest.mark.parametrize("size", SIZES)
async def test_ha_pressures_and_confirmed_memories(
    hass, mock_coordinator_connected, mock_establish_connection, mock_async_ble_device_from_address,
    enable_custom_integrations, mock_config_entry_data, size,
):
    client = pump()
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    mock_async_ble_device_from_address.return_value.name = client.name
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(
        domain=DOMAIN, title="Solaire", unique_id=ADDRESS,
        version=config_flow.AdjustableBedConfigFlow.VERSION,
        minor_version=config_flow.AdjustableBedConfigFlow.MINOR_VERSION,
        data={**mock_config_entry_data, CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_SAATVA_SOLAIRE,
              CONF_PRODUCT_TYPE: size},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    try:
        coordinator = entry_runtime(hass, entry.entry_id)
        assert isinstance(coordinator.controller, SolaireController)
        assert coordinator.controller.diagnostic_poll_interval == 0.4
        assert not coordinator.controller.held_control_options
        assert client.start_notify.await_count == 1
        entries = {
            item.unique_id.removeprefix(f"{ADDRESS}_").removeprefix("controller_switch_"): item.entity_id
            for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        }
        assert "stop" not in entries and "release_held_control" not in entries
        sides = {"side_1": 1, "side_2": 0} if size.startswith("dual_") else {"single": 0}
        assert {k for k in entries if k.startswith("solaire_check_")} == (
            {f"solaire_check_{side}" for side in sides} if len(sides) == 2 else set()
        )

        before = len(_writes(client))
        with pytest.raises(ServiceValidationError) as stop:
            await hass.services.async_call(
                DOMAIN, "stop_all", {"device_id": entry_device(hass, entry)}, blocking=True,
            )
        assert stop.value.translation_key == "solaire_stop_unavailable"
        assert not [data for data, _ in _writes(client)[before:] if data.startswith(b"C>")]

        def reading(key):
            return hass.states.get(entries[f"solaire_{key}"]).state

        for chunk in RX[5]:
            _notify(client, chunk)
        assert reading("auto_fill") == "on"
        if len(sides) == 2:
            assert reading("active_side") == "side_1"
        else:
            assert "solaire_active_side" not in entries
        for side, channel in sides.items():
            assert reading(f"{side}_pressure") == ("25", "75")[channel]
            assert reading(f"{side}_memory_1") == "12"
            assert reading(f"{side}_memory_2") == ("36", "48")[channel]
        for chunk in RX[1]:
            _notify(client, chunk)
        assert reading("auto_fill") == "off"
        if len(sides) == 2:
            assert reading("active_side") == "side_2"
        for side, channel in sides.items():
            assert reading(f"{side}_pressure") == ("0", "1")[channel]
            assert reading(f"{side}_memory_2") == ("36", "48")[channel]
            for slot in (1, 2):
                save = entries[f"solaire_save_{slot}_{side}"]
                assert hass.states.get(save).attributes["requires_confirmation"]
                before = len(_writes(client))
                with pytest.raises(ServiceValidationError):
                    await hass.services.async_call("button", "press", {"entity_id": save}, blocking=True)
                await hass.services.async_call(
                    "button", "press", {"entity_id": entries[f"solaire_recall_{slot}_{side}"]}, blocking=True,
                )
                await hass.services.async_call(
                    DOMAIN, "press_confirmed", {"entity_id": save, "confirmed": True}, blocking=True,
                )
                assert [data for data, _ in _writes(client)[before:] if data.startswith(b"C>")] == [
                    TX[f"recall_{slot}_{channel}"], TX[f"save_{slot}_{channel}"],
                ]
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
