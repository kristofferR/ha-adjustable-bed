"""Teralife setup, both massage sides, the shared zone byte and the mattress reports."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.binary_sensor import _binary_sensor_entities_for
from custom_components.adjustable_bed.codec import teralife as wire
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.sensor import _sensor_entities_for
from custom_components.adjustable_bed.switch import _switch_entities_for
from scripts import wire_contract, wire_store
from scripts.wire_snapshot import FakeServices
from tests import teralife_vectors as v
from tests.entity_sends import entity_sends, layouts, scenario
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _PatchGate, _settings
from tests.test_detection import _make_service_info
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_TERALIFE
AE02 = "0000ae02-0000-1000-8000-00805f9b34fb"
LONGER_UUIDS = {"services": {"12345678-ae01-4a5b-8c6d-00805f9b34fb": [
    "12345678-ae02-4a5b-8c6d-00805f9b34fb", "12345679-ae02-4a5b-8c6d-00805f9b34fb",
]}}


def _client():
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(layouts()[BED]),
        write_gatt_char=AsyncMock(), start_notify=AsyncMock(), stop_notify=AsyncMock(),
        disconnect=AsyncMock(side_effect=lambda: setattr(client, "is_connected", False)),
    )
    return client


def test_codec_builds_every_frozen_frame():
    for (setting, side, value), frame in v.LEVELS.items():
        assert wire.level(wire.Setting[setting.upper()], side, value).hex() == frame
    for zone, frame in v.ZONES.items():
        assert wire.zones(wire.zone_bit(*zone)).hex() == frame
    for zone, frame in v.BOTH_ZONES.items():
        assert wire.zones(wire.zone_bit("a", zone) | wire.zone_bit("b", zone)).hex() == frame
    assert wire.zones(v.MIXED & ~wire.zone_bit("a", 1)).hex() == v.MIXED_A1_OFF
    assert wire.zones(v.MIXED | wire.zone_bit("b", 2)).hex() == v.MIXED_B2_ON
    assert {t: wire.timer(t).hex() for t in v.TIMERS} == v.TIMERS
    assert {on: wire.quantilife(on).hex() for on in (True, False)} == v.QUANTILIFE
    assert wire.POWER_ON.hex() == v.POWER_ON
    assert {t: wire.power_off(t).hex() for t in v.POWER_OFF} == v.POWER_OFF
    for value in (0, 21):
        with pytest.raises(ValueError, match="level"):
            wire.level(wire.Setting.SPEED, "a", value)
    for zone in (0, 5):
        with pytest.raises(ValueError, match="zone"):
            wire.zone_bit("a", zone)


@pytest.mark.parametrize("name", ["bioquantico", "Bioquantico 2", "Bioquantico ", "Teralife", ""])
def test_only_the_exact_name_is_a_teralife(name):
    assert detect_new_bed(_make_service_info("Bioquantico", ADDRESS)).bed_type == BED
    assert detect_new_bed(_make_service_info(name, ADDRESS)).bed_type != BED
    # The generic service alone says nothing about the product.
    assert detect_new_bed(_make_service_info(name, ADDRESS, [wire.SERVICE])).bed_type != BED


async def test_every_control_sends_its_frozen_frame_and_never_the_hello():
    drive = await entity_sends(scenario(BED))
    assert not drive.failures
    ctrl = drive.controller
    assert bed_traits(BED).kind is DeviceKind.MATTRESS
    assert not ctrl.motor_control_specs and not ctrl.memory_slot_count
    assert {s.char for s in drive.sends} == {AE02}
    sent: dict[str, list[str]] = {}
    for send in drive.sends:
        sent.setdefault(send.source, []).append(send.payload.hex())
    expected = {
        f"number:controller_number_teralife_{side}_{setting}={value}": [frame]
        for (setting, side, value), frame in v.LEVELS.items()
    }
    expected |= {f"button:teralife_{t}_timer:press": [frame] for t, frame in v.TIMERS.items()}
    for target, frame in v.POWER_OFF.items():
        key = f"switch:controller_switch_teralife_{target}_power"
        expected |= {f"{key}:on": [v.POWER_ON], f"{key}:off": [frame]}
    for on, frame in v.QUANTILIFE.items():
        expected[f"switch:controller_switch_teralife_quantilife:{'on' if on else 'off'}"] = [frame]
    assert {source: sent.get(source) for source in expected} == expected
    assert v.HELLO not in {frame for frames in sent.values() for frame in frames}


@pytest.fixture
async def bed(hass, mock_bluetooth_adapters):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Mattress", const.CONF_BED_TYPE: BED,
        const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_HAS_MASSAGE: True,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = coordinator._client = _client()
    ctrl = coordinator._controller = await create_controller(coordinator, BED, None, client)
    await ctrl.start_notify()
    char, receive = client.start_notify.await_args.args
    entities = {
        entity.translation_key.removeprefix("teralife_"): entity
        for build in (
            _number_entities_for, _switch_entities_for, _sensor_entities_for, _binary_sensor_entities_for,
        )
        for entity in build(hass, coordinator)
        if (entity.translation_key or "").startswith("teralife_")
    }

    def value(key):
        entity = entities[key]
        return entity.is_on if hasattr(entity, "is_on") else entity.native_value

    try:
        yield SimpleNamespace(
            coordinator=coordinator, client=client, ctrl=ctrl, value=value, entities=entities,
            report=lambda data: receive(char, bytearray(data)),
            writes=lambda: [c.args[1].hex() for c in client.write_gatt_char.await_args_list],
        )
    finally:
        await close(coordinator)


async def test_reports_fill_every_entity(bed):
    assert all(bed.value(key) is None for key in bed.entities)
    bed.report(v.STATUS)
    expected = {
        "a_power": True, "b_power": True, "both_power": True,
        "a_speed": 10, "a_intensity": 8, "a_program": 20,
        "b_speed": 5, "b_intensity": 3, "b_program": 1,
        **{f"a_zone_{n}": True for n in range(1, 5)},
        **{f"b_zone_{n}": n < 3 for n in range(1, 5)},
        **{f"a_zone_{n}_active": n == 2 for n in range(1, 5)},
        **{f"b_zone_{n}_active": n == 1 for n in range(1, 5)},
        "b_remaining": 15, "a_remaining": None,
        "quantilife": True, "quantilife_frequency": 7.8,
    }
    assert {key: bed.value(key) for key in bed.entities} == expected
    bed.report(v.CONTINUATION)
    expected |= {"a_remaining": 13, "quantilife_frequency": 7.3}
    assert {key: bed.value(key) for key in bed.entities} == expected

    # Side B off: its timer is hidden. Quantilife off: no frequency.
    bed.report(v.STATUS[:5] + b"\x20" + v.STATUS[6:12] + b"\x00" + v.STATUS[13:])
    assert (bed.value("a_power"), bed.value("b_power"), bed.value("both_power")) == (True, False, False)
    assert bed.value("b_remaining") is None and bed.value("a_remaining") == 13
    assert bed.value("quantilife") is False and bed.value("quantilife_frequency") is None

    # The app reads nothing but the two exact lengths.
    before = {key: bed.value(key) for key in bed.entities}
    for other in (b"", v.STATUS[:19], v.STATUS + v.CONTINUATION):
        bed.report(other)
    assert {key: bed.value(key) for key in bed.entities} == before
    assert bed.ctrl.protocol_diagnostics["ignored_report_length"] == 33

    bed.ctrl.on_disconnect()
    assert all(bed.value(key) is None for key in bed.entities)
    bed.report(v.STATUS)  # A late callback from the closed link.
    assert all(bed.value(key) is None for key in bed.entities)


async def test_an_unchanged_report_redraws_nothing_but_corrects_a_command(bed):
    bed.report(v.STATUS)
    calls = []
    bed.coordinator.register_controller_state_callback(lambda _state: calls.append(1))
    calls.clear()  # Registering redraws once.
    bed.report(v.STATUS)
    assert not calls
    await bed.entities["a_speed"].async_set_native_value(3)
    assert bed.value("a_speed") == 3
    bed.report(v.STATUS)
    assert bed.value("a_speed") == 10


async def test_a_zone_change_keeps_every_other_zone_of_both_sides(bed):
    status = bytearray(v.STATUS)
    status[4] = v.MIXED
    bed.report(status)
    await bed.entities["a_zone_1"].async_turn_off()
    assert bed.writes() == [v.MIXED_A1_OFF]
    assert bed.value("a_zone_1") is False and bed.value("b_zone_1") is True
    status[4] = v.MIXED
    with virtual_clock() as clock:
        # A report sent before the change arrived must not undo it in the next one.
        await bed.entities["a_zone_1"].async_turn_off()
        bed.report(status)
        await bed.entities["b_zone_2"].async_turn_on()
        assert bed.writes()[-1] == "020ae7000000000000"
        # Another zone switched on at the mattress within that time stays on.
        status[4] = 0x05
        bed.report(status)
        await bed.entities["a_zone_2"].async_turn_on()
        assert bed.writes()[-1] == "020a27000000000000"
        # Once settled, the mattress is right.
        status[4] = v.MIXED
        bed.report(status)
        await asyncio.sleep(1.1)
        assert clock.time()
        await bed.entities["b_zone_2"].async_turn_on()
        assert bed.writes()[-1] == v.MIXED_B2_ON


async def test_a_zone_reported_during_a_zone_write_survives_the_next_one(bed):
    status = bytearray(v.STATUS)
    status[4] = 0x00
    bed.report(status)
    status[4] = 0x01  # Side B zone 1 was switched on at the mattress.
    bed.client.write_gatt_char.side_effect = lambda *_a, **_k: bed.report(status)
    await bed.entities["a_zone_1"].async_turn_on()
    await bed.entities["a_zone_2"].async_turn_on()
    assert bed.writes() == [v.ZONES["a", 1], "020a31000000000000"]


async def test_unknown_zones_wait_for_a_report_and_are_never_overwritten(bed):
    with virtual_clock():
        with pytest.raises(ServiceValidationError) as error:
            await bed.entities["a_zone_1"].async_turn_on()
        assert error.value.translation_key == "teralife_zones_unknown"
        assert not bed.writes() and bed.value("a_zone_1") is None
        # Nothing else needs a report.
        await bed.entities["a_power"].async_turn_on()
        await bed.entities["b_speed"].async_set_native_value(20)
        assert bed.writes() == [v.POWER_ON, v.LEVELS["speed", "b", 20]]
        # The continuation says nothing about zones.
        bed.report(v.CONTINUATION)
        task = asyncio.create_task(bed.entities["b_zone_4"].async_turn_on())
        await asyncio.sleep(0.5)
        assert len(bed.writes()) == 2
        bed.report(v.STATUS)
        await task
        assert bed.writes()[-1] == "020afb000000000000"


async def test_power_shows_the_side_it_was_asked_for_until_the_mattress_reports(bed):
    await bed.entities["a_power"].async_turn_on()
    assert (bed.value("a_power"), bed.value("b_power"), bed.value("both_power")) == (True, None, None)
    bed.report(v.STATUS)
    await bed.entities["b_power"].async_turn_off()
    assert (bed.value("a_power"), bed.value("b_power"), bed.value("both_power")) == (True, False, False)
    await bed.entities["both_power"].async_turn_on()
    assert bed.value("b_power") is True
    await bed.entities["both_power"].async_turn_off()
    assert bed.writes() == [v.POWER_ON, v.POWER_OFF["b"], v.POWER_ON, v.POWER_OFF["both"]]
    assert (bed.value("a_power"), bed.value("b_power"), bed.value("both_power")) == (False, False, False)


async def test_a_side_switched_off_hides_its_time_and_quantilife_its_frequency(bed):
    bed.report(v.STATUS)
    bed.report(v.CONTINUATION)
    await bed.entities["a_power"].async_turn_off()
    await bed.entities["quantilife"].async_turn_off()
    for _ in range(2):
        assert bed.value("a_remaining") is None and bed.value("b_remaining") == 15
        assert bed.value("quantilife_frequency") is None
        bed.report(v.CONTINUATION)  # Read against the switched-off state.


async def test_switching_on_shows_no_time_or_frequency_before_the_status(bed):
    bed.report(v.STATUS[:5] + b"\x00" + v.STATUS[6:12] + b"\x00" + v.STATUS[13:])
    await bed.entities["a_power"].async_turn_on()
    await bed.entities["quantilife"].async_turn_on()
    bed.report(v.CONTINUATION)
    assert bed.value("a_remaining") is None and bed.value("quantilife_frequency") is None


async def test_a_status_during_the_write_wins_over_the_request(bed):
    only_b = v.STATUS[:5] + b"\x10" + v.STATUS[6:]
    bed.client.write_gatt_char.side_effect = lambda *_a, **_k: bed.report(only_b)
    await bed.entities["a_power"].async_turn_on()
    assert bed.value("a_power") is False and bed.value("b_power") is True


@pytest.mark.parametrize("change", ["service", "write", "notify"])
async def test_a_receiver_without_the_channel_is_refused(bed, change):
    client = _client()
    char = client.services.get_characteristic(AE02)
    if change == "service":
        client.services = FakeServices({"services": {"0000fff0-0000-1000-8000-00805f9b34fb": [AE02]}})
    else:
        char.properties = ["notify"] if change == "write" else ["write-without-response"]
    bed.coordinator._client = client
    with pytest.raises(BedNotConnectedError) as error:
        await bed.ctrl.start_notify()
    assert error.value.translation_key == "teralife_receiver"
    client.start_notify.assert_not_awaited()


@pytest.mark.parametrize("zones,tab", v.BIO_ZONES)
async def test_bioquantico_zone_taps_send_its_frames(bed, zones, tab):
    """Home Assistant switches one side at a time, so the Both tab takes two commands."""
    status = bytearray(v.BIO_STATUS)
    status[4] = zones
    sides = ("a", "b") if tab == "both" else (tab,)
    shown = "a" if tab == "a" else "b"  # The Both tab shows side B.
    with virtual_clock():
        for zone, mask in enumerate(v.BIO_ZONES[zones, tab], 1):
            bed.report(status)
            on = not bed.value(f"{shown}_zone_{zone}")
            for side in sides:
                switch = bed.entities[f"{side}_zone_{zone}"]
                await (switch.async_turn_on() if on else switch.async_turn_off())
            assert bed.writes()[-1] == f"020a{mask:02x}000000000000"
            await asyncio.sleep(1.1)  # The next tap starts from the report again.


async def test_bioquantico_levels_and_reports(bed):
    for (setting, side, value), frame in v.BIO_LEVELS.items():
        await bed.entities[f"{side}_{setting}"].async_set_native_value(value)
        assert bed.writes()[-1] == frame
    bed.report(v.BIO_STATUS)
    bed.report(v.BIO_CONTINUATION)
    assert {key: bed.value(key) for key in bed.entities} == {
        "a_power": False, "b_power": True, "both_power": False,
        "a_speed": 6, "a_intensity": 7, "a_program": 14,
        "b_speed": 5, "b_intensity": 4, "b_program": 10,
        **{f"a_zone_{n}": n < 4 for n in range(1, 5)},
        **{f"b_zone_{n}": n < 3 for n in range(1, 5)},
        **{f"a_zone_{n}_active": n == 2 for n in range(1, 5)},
        **{f"b_zone_{n}_active": n == 1 for n in range(1, 5)},
        "a_remaining": None, "b_remaining": 15, "quantilife": True, "quantilife_frequency": 7.3,
    }


async def test_a_longer_uuid_works_and_the_first_channel_is_used(bed):
    first = LONGER_UUIDS["services"]["12345678-ae01-4a5b-8c6d-00805f9b34fb"][0]
    client = _client()
    client.services = FakeServices(LONGER_UUIDS)
    bed.coordinator._client = client
    await bed.ctrl.start_notify()
    assert client.start_notify.await_args.args[0].uuid == first
    assert bed.ctrl.control_characteristic_uuid == first  # What diagnostics report.
    await bed.entities["a_power"].async_turn_on()
    assert client.write_gatt_char.await_args.args[0].uuid == first


@pytest.mark.parametrize("longer_uuids", [False, True])
async def test_discovery_sets_up_one_mattress_without_writing(
    hass, enable_custom_integrations, longer_uuids
):
    client = _client()
    if longer_uuids:
        client.services = FakeServices(LONGER_UUIDS)
    info = _make_service_info("Bioquantico", ADDRESS)
    manager = hass.config_entries.flow
    with (
        patch.object(bluetooth, "async_last_service_info", return_value=info),
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
        assert result["step_id"] == "bluetooth_confirm"
        result = await _settings(hass, result, {CONF_NAME: "Mattress"})
        result = await _advance_progress(hass, result)
        assert result["step_id"] == "verify_connection"
        result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["data"][const.CONF_BED_TYPE] == BED
    assert result["data"][CONF_ADDRESS] == ADDRESS
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("instant", [0, 1])
def test_two_way_snapshot(instant):
    snapshot = wire_store.load(family=BED)
    case = snapshot["scenarios"][BED]
    wire_store.require_full(case)
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    writes = [op for op in timeline.operations if op.kind is False]
    assert {op.characteristic for op in writes} == {AE02}
    frames = {op.payload.hex() for op in writes}
    assert v.HELLO not in frames
    assert {*v.LEVELS.values(), *v.TIMERS.values(), *v.QUANTILIFE.values(),
            *v.POWER_OFF.values(), v.POWER_ON} <= frames
