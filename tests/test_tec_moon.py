"""TEC MOON and Shindo: access id, reported state and the keys that lead to it."""

import asyncio
import json
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.app_profiles import foreign_settings, per_side_profile
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds.tec_moon import TecMoonController
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import tec_moon as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.pairing import build_pair_entry_data, effective_child_data
from custom_components.adjustable_bed.profiles.tec_moon import CONF_TEC_MOON_UNIT_ID
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from custom_components.adjustable_bed.select import AdjustableBedControllerSelect
from custom_components.adjustable_bed.support_logs import sanitize_log_message
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from scripts.wire_beds.tec_moon import UNIT_ID, Unit
from scripts.wire_snapshot import FakeServices
from tests import tec_moon_vectors as v
from tests.entity_sends import _Runtime, layouts
from tests.hold_lease_wire import virtual_clock
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

NAME = f"MC-{ADDRESS}"
ENTITIES = {
    "button": ControllerActionButton,
    "number": AdjustableBedControllerNumber,
    "select": AdjustableBedControllerSelect,
    "switch": AdjustableBedControllerSwitch,
}


def test_every_frozen_frame_is_reproduced():
    assert bytes.fromhex(v.FRAME_VERS) == v.frame(v.VERS) == wire.VERSION
    assert v.frame(v.GETID) == wire.GET_ID and v.frame(v.STATUS) == wire.STATUS
    assert all(wire.check_id(unit) == v.frame(text) for unit, text in v.CHKID.items())
    built = [
        wire.ONOFF, wire.INTENSITY_UP, wire.INTENSITY_DOWN, wire.SPEED_UP, wire.SPEED_DOWN,
        wire.HEAT_STEP, wire.HEAT_OFF,
        *(wire.program(name, hold=hold) for name in wire.PROGRAMS for hold in (False, True)),
        *(wire.zone(n, hold=hold) for n in wire.ZONES for hold in (False, True)),
    ]
    assert {name: wire.key(name) for name in built} == {k: v.frame(t) for k, t in v.KEYS.items()}
    assert (wire.SERVICE, wire.WRITE, wire.NOTIFY) == (v.SERVICE, v.WRITE, v.NOTIFY)


def test_replies():
    for text, expected in v.REPLIES.items():
        status = wire.parse(text.encode())
        assert isinstance(status, wire.Status)
        assert (status.program, status.zones, status.intensity, status.speed, status.heat) == expected
    assert wire.parse(b'{"GETID":{"id":"001122AABBCC"}}') == wire.UnitId("001122AABBCC")
    assert wire.parse(b'{"CHKID":{"result":"OK"}}') == wire.IdResult(True)
    assert wire.parse(b'{"CHKID":{"result":"NOK"}}') == wire.IdResult(False)
    assert wire.parse(b'{"err":{"code":"3","msg":""}}') == wire.Refused("3")
    # A program neither app knows still counts as vibration, and heat may say OFF.
    other = wire.parse(b'{"STATUS":{"vbr":{"new":{"zd":0}},"heat":{"mode":"OFF"}}}')
    assert other == wire.Status(wire.OTHER)
    for bad in (b"", b"\0", b"[]", b'{"STATUS":1}', b'{"GETID":{"id":"12"}}', b'{"STATUS":{}}\0'):
        assert wire.parse(bad) is None


def test_detection_and_kind():
    info = _make_service_info(NAME, ADDRESS, [v.SERVICE])
    assert detect_new_bed(info).bed_type == "tec_moon"
    info.service_uuids = []
    assert detect_new_bed(info).bed_type == "tec_moon"
    # The bare rule both apps use is too common to act on without the service.
    for name, services, found in (
        ("MC-1234", [], False),
        ("MC-1234", [v.SERVICE], True),
        ("mc-1234", [v.SERVICE], False),
        (f"OA-{ADDRESS}", [v.SERVICE], False),
    ):
        info = _make_service_info(name, ADDRESS, services)
        assert (detect_new_bed(info).bed_type == "tec_moon") is found
    assert bed_traits("tec_moon").kind is DeviceKind.MATTRESS


def link(unit, address=ADDRESS):
    """A client in front of the fake unit, on the running loop's clock."""
    client = SimpleNamespace(
        address=address, is_connected=True, services=FakeServices(layouts()["tec_moon"]), sent=[]
    )

    async def start_notify(char, callback):
        client.notify = lambda uuid, data: callback(char, bytearray(data))

    async def write(char, data, response):
        assert (char.uuid, response) == (v.WRITE, True)
        client.sent.append(json.loads(data.rstrip(b"\0")))
        unit.respond(
            "write", char.uuid, data, round(asyncio.get_running_loop().time() * 1000), client.reply
        )

    client.reply = lambda uuid, data: client.notify(uuid, data)
    client.start_notify = AsyncMock(side_effect=start_notify)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    return client


async def connected(unit=None, unit_id=UNIT_ID, *, start=True):
    unit = unit or Unit()
    owner = _FactoryCoordinator()
    owner.bed_type = "tec_moon"
    owner.address = ADDRESS
    owner.entry.data.update(bed_type="tec_moon", **{CONF_TEC_MOON_UNIT_ID: unit_id})
    owner.position_data = {}
    owner.record_command_trace = Mock()
    client = owner.client = link(unit)
    ctrl = owner.controller = await create_controller(owner, "tec_moon", None, client)
    runtime = _Runtime(ctrl)
    entities = {
        (domain, spec.key): entity(runtime, spec)
        for domain, entity in ENTITIES.items()
        for spec in getattr(ctrl, f"controller_{domain}_specs")
    }
    bed = SimpleNamespace(ctrl=ctrl, owner=owner, client=client, unit=unit, entities=entities)
    if start:
        await ctrl.start_notify()
        unit.pressed.clear()
        client.sent.clear()
    return bed


async def choose(bed, key, option):
    await bed.entities["select", key].async_select_option(option)


_VALUE = {"select": "current_option", "switch": "is_on", "number": "native_value"}


def state(bed, domain, key):
    entity = bed.entities[domain, key]
    return getattr(entity, _VALUE[domain]) if entity.available else "unavailable"


async def test_connection_identifies_before_anything_else():
    bed = await connected(start=False)
    await bed.ctrl.start_notify()
    assert [record["cmd"] for record in bed.client.sent] == ["CHKID", "VERS", "STATUS"]
    assert bed.ctrl.protocol_diagnostics["firmware"] == "00.29"
    assert state(bed, "switch", "tec_moon_massage") is False
    assert state(bed, "select", "tec_moon_program") == state(bed, "select", "heat_level") == "off"
    # Nothing runs, so no program setting applies.
    assert state(bed, "switch", "tec_moon_zone_1") == "unavailable"
    assert state(bed, "number", "tec_moon_intensity") == "unavailable"
    assert bed.ctrl.diagnostic_poll_interval == 2


@pytest.mark.parametrize("unit_id", ["AABBCCDDEEFF", None, "not an id"])
async def test_a_refused_id_ends_the_session(unit_id):
    bed = await connected(unit_id=unit_id, start=False)
    with pytest.raises(BedNotConnectedError) as raised:
        await bed.ctrl.start_notify()
    assert raised.value.translation_key == "tec_moon_id_refused"
    assert [record["cmd"] for record in bed.client.sent] in (["CHKID"], [])


async def test_programs_start_with_the_held_key_and_switch_with_the_tapped_one():
    bed = await connected()
    names = {"detox": "SELECT", "relax": "WAVE1", "pain_relief": "WAVE2", "lymphatic": "WAVE3", "muscle_release": "PULSE"}
    for name, code in names.items():
        await choose(bed, "tec_moon_program", name)
        assert bed.unit.pressed.pop() == f"V_MODE_{code}_LONG"
        assert state(bed, "select", "tec_moon_program") == name
        await choose(bed, "tec_moon_program", name)
        assert not bed.unit.pressed
        await choose(bed, "tec_moon_program", "relax" if name != "relax" else "detox")
        bed.unit.pressed.clear()
        await choose(bed, "tec_moon_program", name)
        assert bed.unit.pressed.pop() == f"V_MODE_{code}"
        await choose(bed, "tec_moon_program", "off")
        assert bed.unit.pressed.pop() == "V_ONOFF" and bed.unit.program is None


async def test_the_power_key_is_pressed_only_against_the_reported_state():
    bed = await connected()
    switch = bed.entities["switch", "tec_moon_massage"]
    # Another remote started the massage after the last report.
    bed.unit.program = "WAVE1"
    await switch.async_turn_on()
    assert not bed.unit.pressed and switch.is_on
    await switch.async_turn_off()
    await switch.async_turn_off()
    assert bed.unit.pressed == ["V_ONOFF"] and switch.is_on is False


async def test_levels_follow_the_running_program():
    bed = await connected()
    with pytest.raises(ServiceValidationError) as raised:
        await bed.entities["number", "tec_moon_intensity"].async_set_native_value(5)
    assert raised.value.translation_key == "tec_moon_massage_off"
    await choose(bed, "tec_moon_program", "relax")
    await bed.entities["number", "tec_moon_intensity"].async_set_native_value(5)
    await bed.entities["number", "tec_moon_speed"].async_set_native_value(1)
    assert (state(bed, "number", "tec_moon_intensity"), state(bed, "number", "tec_moon_speed")) == (5, 1)
    assert bed.unit.pressed[1:] == ["V_INT_UP", "V_INT_UP", "V_SPEED_DOWN"]
    assert state(bed, "number", "tec_moon_zone_1_level") == "unavailable"
    await choose(bed, "tec_moon_program", "pain_relief")
    assert state(bed, "number", "tec_moon_intensity") == "unavailable"
    with pytest.raises(ServiceValidationError) as raised:
        await bed.entities["number", "tec_moon_speed"].async_set_native_value(2)
    assert raised.value.translation_key == "tec_moon_no_level"


async def test_zone_switches_in_each_kind_of_program():
    bed = await connected()
    await choose(bed, "tec_moon_program", "relax")
    zone = bed.entities["switch", "tec_moon_zone_2"]
    await zone.async_turn_off()
    assert zone.is_on is False and bed.unit.pressed[-1] == "V_ZONE_2"
    await zone.async_turn_on()
    assert zone.is_on and bed.unit.pressed[-1] == "V_ZONE_2"
    await choose(bed, "tec_moon_program", "detox")
    bed.unit.levels = [2, 3, 0, 0]
    await zone.async_turn_off()
    assert bed.unit.pressed[-1] == "V_ZONE_2_LONG" and bed.unit.levels == [2, 0, 0, 0]
    # The last zone ends the massage, which is what the user asked for.
    await bed.entities["switch", "tec_moon_zone_1"].async_turn_off()
    assert bed.unit.program is None
    with pytest.raises(ServiceValidationError):
        await zone.async_turn_on()


async def test_detox_zone_levels_never_pass_through_an_empty_mattress():
    bed = await connected()
    await choose(bed, "tec_moon_program", "detox")
    number = bed.entities["number", "tec_moon_zone_1_level"]
    bed.unit.levels = [4, 0, 1, 0]
    bed.unit.pressed.clear()
    await number.async_set_native_value(2)
    assert bed.unit.pressed == ["V_ZONE_1_LONG", "V_ZONE_1", "V_ZONE_1"]
    bed.unit.levels = [4, 0, 0, 0]
    bed.unit.pressed.clear()
    await number.async_set_native_value(2)
    assert bed.unit.pressed == ["V_INT_DOWN", "V_INT_DOWN"]
    assert bed.unit.levels == [2, 0, 0, 0] and number.native_value == 2


async def test_the_step_buttons_need_a_running_massage():
    bed = await connected()
    up = bed.entities["button", "tec_moon_intensity_up"]
    with pytest.raises(ServiceValidationError):
        await up.async_press()
    await choose(bed, "tec_moon_program", "detox")
    bed.unit.levels = [1, 1, 1, 1]
    await up.async_press()
    assert bed.unit.levels == [2] * 4


async def test_low_heat_never_starts_at_the_remembered_high_level():
    with virtual_clock() as clock:
        unit = Unit()
        # The 30 minute auto-off in the high level keeps it.
        unit.remembered = 2
        bed = await connected(unit)
        levels = []
        original = unit._heat_time

        def watch(now_ms):
            original(now_ms)
            levels.append(unit.heat)

        unit._heat_time = watch
        await choose(bed, "heat_level", "low")
        assert unit.pressed == ["H_12", "H_OFF", "H_12"] and unit.heat == "low"
        assert "high" not in levels and state(bed, "select", "heat_level") == "low"
        await choose(bed, "heat_level", "high")
        assert unit.heat == "high" and unit.pressed[3:] == ["H_12"]
        await choose(bed, "heat_level", "low")
        assert unit.heat == "low" and unit.pressed[4:] == ["H_OFF", "H_12"]
        await choose(bed, "heat_level", "off")
        await choose(bed, "heat_level", "off")
        assert unit.heat == "off" and unit.pressed[6:] == ["H_OFF"]
        assert clock is not None


@pytest.mark.parametrize("remembered", [1, 2])
async def test_high_heat_from_off_steps_only_as_far_as_needed(remembered):
    with virtual_clock():
        unit = Unit()
        unit.remembered = remembered
        bed = await connected(unit)
        await choose(bed, "heat_level", "high")
        assert unit.heat == "high" and unit.pressed == ["H_12"] * (3 - remembered)


async def test_an_interrupted_heat_reset_still_switches_heat_off():
    with virtual_clock():
        bed = await connected()
        reply = bed.client.reply

        def stop(uuid, data):
            reply(uuid, data)
            if bed.unit.pressed == ["H_12"]:
                bed.owner.cancel_command.set()

        bed.client.reply = stop
        with pytest.raises(asyncio.CancelledError):
            await choose(bed, "heat_level", "low")
        assert bed.unit.pressed == ["H_12", "H_OFF"] and bed.unit.heat == "off"


@pytest.mark.parametrize("missing", [False, True])
async def test_the_heat_reset_never_waits_for_a_slow_reply(missing):
    """The remembered high level would start after one second."""
    with virtual_clock() as clock:
        unit = Unit()
        unit.remembered = 2
        bed = await connected(unit)
        reply, levels, original = bed.client.reply, [], unit._heat_time

        def watch(now_ms):
            original(now_ms)
            levels.append(unit.heat)

        def slow(uuid, data):
            if missing and unit.pressed == ["H_12"]:
                return
            if not missing and unit.pressed in (["H_12"], ["H_12", "H_OFF"]):
                asyncio.get_running_loop().call_later(3, reply, uuid, data)
            else:
                reply(uuid, data)

        unit._heat_time = watch
        bed.client.reply = slow
        # Late or lost, the setting is not confirmed, and heat is off.
        if missing:
            with pytest.raises(BedNotConnectedError):
                await choose(bed, "heat_level", "low")
            assert unit.pressed == ["H_12", "H_OFF"] and unit.heat == "off"
        else:
            await choose(bed, "heat_level", "low")
            assert unit.pressed == ["H_12", "H_OFF", "H_12"] and unit.heat == "low"
        assert "high" not in levels and clock is not None


@pytest.mark.parametrize("error", [BleakError("write failed"), TimeoutError()])
async def test_a_heat_start_that_fails_after_arriving_is_undone(error):
    with virtual_clock():
        bed = await connected()
        write = bed.client.write_gatt_char.side_effect

        async def fail(char, data, response):
            await write(char, data, response)
            if bed.unit.pressed == ["H_12"]:
                raise error

        bed.client.write_gatt_char.side_effect = fail
        with pytest.raises((BleakError, BedNotConnectedError)):
            await choose(bed, "heat_level", "low")
        assert bed.unit.pressed == ["H_12", "H_OFF"] and bed.unit.heat == "off"
        bed.client.disconnect.assert_awaited_once()


async def test_an_abandoned_poll_does_not_answer_the_next_request():
    bed = await connected()
    held = []
    reply = bed.client.reply
    bed.client.reply = lambda uuid, data: held.append((uuid, data))
    poll = asyncio.create_task(bed.ctrl.async_refresh_diagnostics())
    while not held:
        await asyncio.sleep(0)
    poll.cancel()
    with pytest.raises(asyncio.CancelledError):
        await poll
    command = asyncio.create_task(choose(bed, "tec_moon_program", "relax"))
    while len(held) < 2:
        await asyncio.sleep(0)
    # The unit was running when the poll asked, and is off by the time of the command.
    bed.client.notify(v.NOTIFY, b'{"STATUS":{"vbr":{"wave1":{"zd":0,"i":3,"s":2}}}}')
    await asyncio.sleep(0)
    assert not command.done()
    bed.client.reply = reply
    bed.client.notify(*held[1])
    await command
    assert bed.unit.pressed == ["V_MODE_WAVE1_LONG"]


async def test_silence_drops_the_link_and_the_shown_state():
    with virtual_clock():
        bed = await connected()
        bed.client.reply = lambda *_: None
        with pytest.raises(BedNotConnectedError) as raised:
            await bed.ctrl.async_refresh_diagnostics()
        assert raised.value.translation_key == "tec_moon_no_reply"
        bed.client.disconnect.assert_awaited_once()
        assert bed.ctrl.requires_connection_reset
        assert state(bed, "switch", "tec_moon_massage") is None
        # A link that would not close is not used again either, nor believed.
        bed.client.is_connected = True
        bed.client.notify(v.NOTIFY, b'{"STATUS":{"alarm":0,"warnings":0}}')
        assert state(bed, "switch", "tec_moon_massage") is None
        with pytest.raises(BedNotConnectedError):
            await bed.ctrl.async_refresh_diagnostics()
        assert len(bed.client.sent) == 1


async def test_a_failed_write_ends_the_session():
    """Its reply may never come, so no later request may wait behind it."""
    bed = await connected()
    bed.client.write_gatt_char.side_effect = BleakError("write failed")
    with pytest.raises(BleakError):
        await choose(bed, "tec_moon_program", "relax")
    bed.client.disconnect.assert_awaited_once()
    assert bed.ctrl.requires_connection_reset


async def test_a_refused_key_is_reported():
    bed = await connected()
    with patch.object(bed.unit, "_key", return_value=False), pytest.raises(HomeAssistantError) as raised:
        await choose(bed, "tec_moon_program", "relax")
    assert raised.value.translation_key == "tec_moon_refused"


async def test_a_lost_link_ends_the_wait():
    bed = await connected()
    bed.client.reply = lambda *_: bed.ctrl.on_disconnect()
    with pytest.raises(BedNotConnectedError):
        await choose(bed, "tec_moon_program", "relax")
    assert state(bed, "select", "tec_moon_program") is None


async def test_the_id_stays_out_of_every_report(hass):
    bed = await connected(start=False)
    seen = []
    bed.ctrl.set_raw_notify_callback(lambda _uuid, data: seen.append(data))
    await bed.ctrl.start_notify()
    bed.client.notify(v.NOTIFY, f'{{"GETID":{{"id":"{UNIT_ID}"}}}}'.encode())
    traces = [call.kwargs["payload"] for call in bed.owner.record_command_trace.call_args_list]
    assert len(traces) == 3 and seen
    for text in (repr(traces), repr(seen)):
        assert UNIT_ID not in text and UNIT_ID.encode().hex() not in text
    for redact in (redact_data, redact_bundle):
        assert redact({CONF_TEC_MOON_UNIT_ID: UNIT_ID}) == {CONF_TEC_MOON_UNIT_ID: REDACTED}
    assert UNIT_ID not in sanitize_log_message(f"{{'{CONF_TEC_MOON_UNIT_ID}': '{UNIT_ID}'}}")
    # A capture of an address that is not set up sees the pairing traffic too.
    runner = BLEDiagnosticRunner(hass, ADDRESS, capture_duration=0)
    await runner._handle_notification(v.NOTIFY, f'{{"GETID":{{"id":"{UNIT_ID}"}}}}'.encode())
    await runner._handle_notification(v.NOTIFY, b'{"STATUS":{"alarm":0,"warnings":0}}')
    assert runner._notifications[0].data_hex == REDACTED != runner._notifications[1].data_hex


def advertisement(name):
    info = _make_service_info(name, ADDRESS, [v.SERVICE])
    info.advertisement.local_name = name
    return info


async def start_setup(hass):
    manager = hass.config_entries.flow
    flow = (await manager.async_init(const.DOMAIN, context={"source": "user"}))["flow_id"]
    await manager.async_configure(flow, {CONF_ADDRESS: "select_by_app"})
    await manager.async_configure(flow, {const.CONF_BED_TYPE: "TEC MOON / Shindo"})
    form = await manager.async_configure(flow, {CONF_ADDRESS: ADDRESS})
    assert form["step_id"] == "finish_settings"
    return flow, await manager.async_configure(flow, {CONF_NAME: "Left side"})


async def test_setup_reads_the_id_and_explains_how_to_get_it(hass, enable_custom_integrations):
    unit = Unit()
    client = link(unit)
    manager = hass.config_entries.flow
    info = advertisement(NAME)
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=info))
        flow, result = await start_setup(hass)
        result = await finish_check(hass, result)
        # The unit has been powered for a while, so it answers with an error.
        assert [record["cmd"] for record in client.sent] == ["GETID"]
        assert "unplug the unit" in result["description_placeholders"]["capabilities"]
        assert set(result["data_schema"].schema["action"].config["options"]) == {"retry", "change_app"}
        unit.pairing = client.is_connected = True
        result = await finish_check(hass, await manager.async_configure(flow, {"action": "retry"}))
        assert result["step_id"] == "verify_connection" and not result["data_schema"].schema
        assert [record["cmd"] for record in client.sent[1:]] == ["GETID", "CHKID"]
        saved = await manager.async_configure(flow, {})
    assert saved["type"] == FlowResultType.CREATE_ENTRY
    assert saved["data"][CONF_TEC_MOON_UNIT_ID] == UNIT_ID
    assert saved["data"][const.CONF_BED_TYPE] == "tec_moon"
    assert establish.await_count == 2 and not unit.pressed


@pytest.mark.parametrize(("name", "reason"), [("OA-", "firmware update"), ("Other", "MC-")])
async def test_setup_never_connects_to_a_unit_in_update_mode(
    hass, enable_custom_integrations, name, reason
):
    client = link(Unit())
    info = advertisement(name)
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=info))
        flow, result = await start_setup(hass)
        result = await finish_check(hass, result)
        assert reason in result["description_placeholders"]["capabilities"]
        establish.assert_not_awaited()
        hass.config_entries.flow.async_abort(flow)


async def test_a_saved_unit_in_update_mode_is_left_alone(hass):
    entry = entry_for(hass, {const.CONF_BED_TYPE: "tec_moon", CONF_TEC_MOON_UNIT_ID: UNIT_ID})
    coordinator = AdjustableBedCoordinator(hass, entry)
    module = "custom_components.adjustable_bed.coordinator_connection."
    with (
        patch(module + "async_last_advertised_name", return_value=f"OA-{ADDRESS}"),
        patch(module + "select_adapter") as select,
    ):
        assert await coordinator.async_connect() is False
    select.assert_not_called()
    assert coordinator._not_connected_error().translation_key == "tec_moon_update_mode"
    await coordinator.async_shutdown()


async def test_each_side_of_a_double_mattress_keeps_its_own_id():
    assert per_side_profile("tec_moon", None).keys == {CONF_TEC_MOON_UNIT_ID}
    assert CONF_TEC_MOON_UNIT_ID in foreign_settings("neuma")
    assert CONF_TEC_MOON_UNIT_ID not in foreign_settings("tec_moon")
    sides = [
        {CONF_ADDRESS: address, const.CONF_BED_TYPE: "tec_moon", CONF_TEC_MOON_UNIT_ID: unit}
        for address, unit in zip((ADDRESS, "AA:BB:CC:DD:EE:FF"), v.IDS, strict=True)
    ]
    data = build_pair_entry_data(*sides, name="Double mattress")
    for side, unit in zip(("left", "right"), v.IDS, strict=True):
        child = effective_child_data(data, side, {})
        assert child[CONF_TEC_MOON_UNIT_ID] == unit
        owner = _FactoryCoordinator()
        owner.entry.data = child
        ctrl = await create_controller(owner, "tec_moon", None, None)
        assert ctrl._unit_id == unit
    assert UNIT_ID not in repr(redact_data(data))
    # A change made for the left side leaves the right side its own ID.
    flow = AdjustableBedConfigFlow()
    flow._pair_saved = {"left": sides[0], "right": sides[1]}
    assert flow._staged_right_side({**sides[0], CONF_NAME: "Left"}) == sides[1]
    other = {side: {**data, const.CONF_BED_TYPE: "neuma"} for side, data in flow._pair_saved.items()}
    for item in other.values():
        del item[CONF_TEC_MOON_UNIT_ID]
    flow._pair_saved = other
    assert CONF_TEC_MOON_UNIT_ID not in flow._staged_right_side(sides[0])


@pytest.mark.parametrize("saved", [True, False])
async def test_a_support_capture_leaves_a_unit_in_update_mode_alone(hass, saved):
    coordinator = Mock(bed_type="tec_moon", is_connected=False, connection_attempt_details=[])
    coordinator.async_ensure_connected = AsyncMock(return_value=False)
    runner = BLEDiagnosticRunner(
        hass, ADDRESS, capture_duration=0, coordinator=coordinator if saved else None
    )
    module = "custom_components.adjustable_bed.ble_diagnostics."
    lost = SimpleNamespace(source=None, rssi=None, connectable=True, available_sources=[], device=Mock())
    # The unit can enter update mode at once, or between the two attempts.
    for names, attempts in (([f"OA-{ADDRESS}"] * 2, 0), ([NAME, f"OA-{ADDRESS}"], 1)):
        with (
            patch(module + "async_last_advertised_name", side_effect=names),
            patch(module + "select_adapter", return_value=lost),
            patch(module + "establish_connection", side_effect=BleakError) as establish,
            pytest.raises(BedNotConnectedError) as raised,
        ):
            await runner._connect()
        assert raised.value.translation_key == "tec_moon_update_mode"
        assert establish.await_count == attempts


async def test_a_loaded_bed_controls_and_follows_the_mattress(
    hass, mock_coordinator_connected, enable_custom_integrations, monkeypatch
):
    unit = Unit()
    client = link(unit)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        AsyncMock(return_value=client),
    )
    monkeypatch.setattr(TecMoonController, "diagnostic_poll_interval", 0.02)
    entry = entry_for(
        hass,
        {
            const.CONF_BED_TYPE: "tec_moon", CONF_TEC_MOON_UNIT_ID: UNIT_ID,
            const.CONF_DISABLE_ANGLE_SENSING: True, CONF_NAME: "Mattress",
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    names = {
        hass.states.get(row.entity_id).name
        for row in er.async_entries_for_config_entry(registry, entry.entry_id)
        if hass.states.get(row.entity_id) is not None
    }
    # Massage, heat and the link itself, and nothing for a bed frame.
    assert {name.removeprefix("Mattress ") for name in names} == {
        "Massage", "Massage program", "Massage intensity", "Massage speed", "Heat level",
        *(f"Massage zone {n}" for n in range(1, 5)), *(f"Massage zone {n} level" for n in range(1, 5)),
        "Massage intensity up", "Massage intensity down",
        "Connect", "Disconnect", "BLE connection",
    }

    def entity(domain, key):
        found = registry.async_get_entity_id(
            domain, const.DOMAIN, f"{ADDRESS}_controller_{domain}_{key}"
        )
        assert found, key
        return found

    program = entity("select", "tec_moon_program")
    await hass.services.async_call(
        "select", "select_option", {"entity_id": program, "option": "relax"}, blocking=True
    )
    assert unit.program == "WAVE1" and hass.states.get(program).state == "relax"
    # The remote changes the program; the next poll shows it.
    unit.program = "PULSE"
    for _ in range(50):
        await asyncio.sleep(0.02)
        if hass.states.get(program).state == "muscle_release":
            break
    assert hass.states.get(program).state == "muscle_release"
    assert hass.states.get(entity("switch", "tec_moon_massage")).state == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
