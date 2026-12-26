"""Avocado 2.0 setup, session gates and live alarm reports."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from probatio import Invalid
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.richmat import avocado_plus
from custom_components.adjustable_bed.beds.richmat.avocado_2 import Avocado2Controller
from custom_components.adjustable_bed.ble_diagnostics import (
    REDACTED,
    BLEDiagnosticRunner,
    CharacteristicInfo,
)
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.codec.richmat import record_20_len
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import avocado_2 as app
from custom_components.adjustable_bed.select import _select_entities_for
from custom_components.adjustable_bed.sensor import _sensor_entities_for
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.switch import _switch_entities_for
from tests.error_helpers import raises_key
from tests.form_helpers import suggested
from tests.hold_lease_wire import virtual_clock
from tests.test_atlas_lift import ADDRESS, client_on, frames, packet_info, session_for
from tests.test_avocado_plus import CLOCK, RECORD, emit, service
from tests.test_richmat_family_flow import answer, setup_flow

VECTORS = json.loads((Path(__file__).parent / "fixtures/avocado_2.json").read_text())


@pytest.mark.parametrize("model,count", [("UTRM", 2), ("URRM", 4), ("P4RN", 3)])
async def test_explicit_model(hass, model, count):
    flow = setup_flow(hass, "QRRM1234")
    form, _ = await answer(flow, "avocado_2")
    assert form["step_id"] == "profile_questions"
    assert suggested(form, const.CONF_PROTOCOL_VARIANT) is None
    for data in ({}, {"protocol_variant": "auto"}, {"protocol_variant": "GORM"}):
        with pytest.raises(Invalid):
            form["data_schema"](data)
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions(form["data_schema"]({"protocol_variant": model}))
    saved = finish.await_args.args[0]
    assert saved[const.CONF_MOTOR_COUNT] == count and saved[const.CONF_HAS_MASSAGE]
    assert resolve_profile_id(saved) == f"avocado_2:{model}"


def test_discovery_uses_only_case_sensitive_packet_substrings():
    for term in app.SCAN_TERMS:
        for packet, matches in ((f"x{term}y", True), (term.lower(), False), (None, False)):
            result = detect_bed_type_detailed(packet_info(term, packet))
            assert ("avocado_2" in {result.bed_type, *(result.ambiguous_types or ())}) == matches, (
                term
            )
            if result.bed_type == "avocado_2":
                assert result.confidence < 0.7


def controller(client, model="P4RN"):
    return Avocado2Controller(MagicMock(client=client, cancel_command=asyncio.Event(), position_started_at=None), model)


@pytest.mark.parametrize("model", ["UTRM", "URRM", "P4RN"])
@pytest.mark.parametrize("route", ["w1", "w2", "w3", "w4", "w5", "n1"])
async def test_probes_and_version_feedback(model, route, monkeypatch):
    monkeypatch.setattr(app, "PROBE_INTERVAL", 0)
    client = client_on(service(route))
    ctrl = controller(client, model)
    await ctrl.async_on_connect(session_for(ctrl, client))
    column = 4 if route == "n1" else 3
    expected = [row[column] for row in VECTORS[:17]]
    startup = [f.hex() for f in frames(client)]
    if model == "P4RN":
        assert startup[1].startswith("6e200c080201") and startup[2].startswith("6e200d080301")
        del startup[1:3]
    assert startup == expected[:10]
    client.write_gatt_char.reset_mock()
    emit(client, bytes.fromhex("6e900001ff"))
    await ctrl._queries
    assert [f.hex() for f in frames(client)] == expected[10:]
    with raises_key("avocado_2_version"):
        await ctrl.preset_memory(1)
    emit(client, bytes.fromhex("6e900002ff"))
    await ctrl.preset_memory(1)
    assert frames(client)[-1].hex() == VECTORS[36][column]
    assert ctrl.execution.declared == {"hold"}
    assert ctrl.execution.hold_for("head_up") == "stream"
    assert not ctrl.position_number_specs
    if model != "P4RN":
        emit(client, CLOCK + RECORD)
        assert not ctrl.supports_clock_sync and ctrl.alarm_capability is None
        assert not ctrl._records


def gatt_service():
    changed = SimpleNamespace(
        uuid="00002a05-0000-1000-8000-00805f9b34fb", properties=["indicate"], handle=1
    )
    return SimpleNamespace(uuid="00001801-0000-1000-8000-00805f9b34fb", characteristics=[changed])


async def test_service_changed_before_bed_notify_and_send_time_mode(monkeypatch):
    monkeypatch.setattr(app, "PROBE_INTERVAL", 0)
    gatt = gatt_service()
    first = service("w2", "write-without-response")
    first.characteristics[1].properties = ["indicate"]
    last = service("n1")
    last.characteristics[1].uuid = "first-notify"
    client = client_on(first, gatt, last)
    ctrl = controller(client)
    await ctrl.async_on_connect(session_for(ctrl, client))
    changed, notify = client.start_notify.await_args_list
    assert changed.args[0] is gatt.characteristics[0]
    assert notify.args[0] is last.characteristics[1]
    assert frames(client)[0] == b"\0"
    assert all(
        c.args[0] is first.characteristics[0] and not c.kwargs["response"]
        for c in client.write_gatt_char.await_args_list
    )
    emit(client, CLOCK + RECORD)
    identity = ctrl.record_identity(3)
    changed.args[1](changed.args[0], bytearray(4))
    assert len(frames(client)) == 12
    await ctrl.preset_flat()
    assert client.write_gatt_char.await_args.kwargs["response"]
    with raises_key("avocado_clock_missing"):
        await ctrl.change_alarm("delete", identity)
    ctrl.on_disconnect()
    await ctrl.async_on_connect(session_for(ctrl, client))
    assert not client.write_gatt_char.await_args.kwargs["response"]


async def test_first_service_cache_and_characteristic_instance(monkeypatch):
    monkeypatch.setattr(app, "PROBE_INTERVAL", 0)
    blank = service("w1")
    blank.characteristics = []
    twin = service("w1")
    twin.characteristics[0].properties = ["write-without-response"]
    second = service("w1", "write-without-response").characteristics[0]
    second.handle = 6
    twin.characteristics.append(second)
    client = client_on(blank, twin)
    ctrl = controller(client)
    with raises_key("avocado_2_gatt"):
        await ctrl.async_on_connect(session_for(ctrl, client))
    client.services = [twin]
    await ctrl.async_on_connect(session_for(ctrl, client))
    assert all(c.args[0] is second for c in client.write_gatt_char.await_args_list)


async def test_reset_before_selection_and_listener_before_enable(monkeypatch):
    monkeypatch.setattr(app, "PROBE_INTERVAL", 0)
    client = client_on(gatt_service(), service("w2"))
    ctrl = controller(client)
    client.start_notify.side_effect = lambda char, callback: callback(char, bytearray(4))
    with pytest.raises(BedNotConnectedError):
        await ctrl.async_on_connect(session_for(ctrl, client))
    assert not frames(client)
    ctrl.on_disconnect()
    client.services = [service("w2")]
    client.start_notify.side_effect = lambda char, callback: callback(
        char, bytearray(CLOCK + RECORD)
    )
    await ctrl.async_on_connect(session_for(ctrl, client))
    assert ctrl.record_identity(3)[0] == 3


async def test_no_startup_on_failed_subscription_or_superseded_session(monkeypatch):
    monkeypatch.setattr(app, "PROBE_INTERVAL", 0)
    for failed_at in (1, 2):
        client = client_on(gatt_service(), service("w4"))
        client.start_notify.side_effect = [None] * (failed_at - 1) + [BleakError("failed")]
        ctrl = controller(client)
        with pytest.raises(BleakError):
            await ctrl.async_on_connect(session_for(ctrl, client))
        assert not frames(client)
    client = client_on(service("w3"))
    ctrl = controller(client)
    session = session_for(ctrl, client)
    session.is_current = lambda: not client.start_notify.called
    with pytest.raises(BedNotConnectedError):
        await ctrl.async_on_connect(session)
    assert not frames(client)


async def test_writer_required_but_indications_do_not_become_bed_notifications(monkeypatch):
    monkeypatch.setattr(app, "PROBE_INTERVAL", 0)
    gatt = service("w5")
    gatt.characteristics[1].properties = ["indicate"]
    client = client_on(gatt)
    ctrl = controller(client, "UTRM")
    await ctrl.async_on_connect(session_for(ctrl, client))
    client.start_notify.assert_not_awaited()
    assert frames(client)[0].hex() == "6e02010071"
    ctrl.on_disconnect()
    gatt.characteristics[0].properties = ["write-without-response"]
    with raises_key("avocado_2_gatt"):
        await ctrl.async_on_connect(session_for(ctrl, client))


async def test_no_early_release_or_cross_link_cleanup():
    client = client_on(service("n1"))
    ctrl = controller(client, "URRM")
    with virtual_clock():
        await ctrl.async_on_connect(session_for(ctrl, client))
        client.write_gatt_char.reset_mock()
        await ctrl.hold_control("pillow_up", 90)
        assert not frames(client)
        await ctrl.hold_control("lumbar_up", 255)
        assert frames(client) == [b"A", b"A", b"\x6e"]


@pytest.fixture(params=("w1", "n1"))
async def plus(hass, mock_coordinator_connected, mock_bleak_client, request, monkeypatch):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Avocado",
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Avocado",
            const.CONF_BED_TYPE: "avocado_2",
            const.CONF_PROTOCOL_VARIANT: "P4RN",
            const.CONF_MOTOR_COUNT: 3,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    client = mock_bleak_client
    client.services = [service(request.param)]
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    monkeypatch.setattr(app, "PROBE_INTERVAL", 0)
    monkeypatch.setattr(avocado_plus, "_REPLY_TIMEOUT", 0)
    await async_register_services(hass)

    async def call(action, **fields):
        await hass.services.async_call(
            const.DOMAIN, action, {"device_id": ["bed"], **fields}, blocking=True
        )

    try:
        with patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(coordinator, "both")], []),
        ):
            assert await coordinator.async_connect()
            client.write_gatt_char.reset_mock()
            yield coordinator, client, call
    finally:
        await coordinator.async_shutdown()


async def test_alarm_eligibility_confirmation_and_no_list(plus):
    coord, client, call = plus
    request = {"slot": 3, "enabled": True, "time": "07:30", "wake_action": "tv"}
    emit(client, RECORD)
    with raises_key("avocado_clock_missing"):
        await call("set_alarm", **request, confirm_slot_overwrite=True)
    emit(client, CLOCK)
    with raises_key("avocado_alarm_record"):
        await call("avocado_alarm", operation="delete", slot=3, confirmed=True)
    with raises_key("avocado_2_confirm_slot"):
        await call("set_alarm", **request)
    with raises_key("avocado_2_no_list"):
        await call("avocado_alarm", operation="list")
    with raises_key("avocado_2_no_list"):
        await call("avocado_alarm", operation="delete_and_refresh", slot=3, confirmed=True)
    assert not frames(client)
    await call("set_alarm", **request, confirm_slot_overwrite=True)
    assert [f.hex() for f in frames(client)] == ["6e200d0501010300071e580123"]
    assert not coord.controller_state.get(avocado_plus.ALARMS)
    with raises_key("avocado_alarm_record"):
        await call("avocado_alarm", operation="disable", slot=3, confirmed=True)


async def test_unreported_changes_conflicts_and_subscription_replacement(plus):
    coord, client, call = plus
    ctrl = coord.controller
    update = record_20_len(5, 1, 3, (3, 1, 7, 31, 0xDE, 0x82))
    emit(client, CLOCK + update)
    assert not coord.controller_state.get(avocado_plus.ALARMS)
    emit(client, RECORD[:5])
    emit(client, RECORD[5:] + RECORD)
    old = ctrl.record_identity(3)
    emit(client, update)
    with raises_key("avocado_alarm_record"):
        await ctrl.change_alarm("delete", old)
    with raises_key("button_confirmation_required"):
        await call("avocado_alarm", operation="delete", slot=3)
    await call("avocado_alarm", operation="enable", slot=3, confirmed=True)
    assert frames(client) == [record_20_len(5, 1, 1, (3, 1, 7, 31, 0xDE, 0x83))]
    emit(client, RECORD)
    assert not coord.controller_state.get(avocado_plus.ALARMS)
    previous = client.start_notify.await_args.args
    await ctrl.stop_notify()
    await ctrl.start_notify()
    previous[1](previous[0], bytearray(CLOCK + RECORD))
    emit(client, RECORD)
    with raises_key("avocado_clock_missing"):
        await ctrl.change_alarm("delete", old)
    emit(client, CLOCK + RECORD + record_20_len(5, 1, 2, (3, 0, 8, 0, 0x58, 1)))
    with raises_key("avocado_alarm_record"):
        await call("avocado_alarm", operation="delete", slot=3, confirmed=True)
    assert len(frames(client)) == 1


async def test_diagnostic_control_and_feedback(hass, plus):
    coord, client, _ = plus
    buttons = _button_entities_for(hass, coord)
    assert not any("long_" in b.unique_id or "refresh_alarms" in b.unique_id for b in buttons)
    save = next(b for b in buttons if b.unique_id.endswith("avocado_save_tv"))
    with raises_key("button_confirmation_required"):
        await save.async_press()
    switch = next(
        s for s in _switch_entities_for(hass, coord) if s.unique_id.endswith("avocado_detection")
    )
    assert not switch.available
    emit(client, bytes.fromhex("6e90c101c0"))
    assert switch.available and switch.is_on is False
    await switch.async_turn_on()
    assert switch.is_on is True
    await switch.async_turn_off()
    assert switch.is_on is False
    await switch.async_turn_on()
    emit(client, bytes.fromhex("6e90c210d06e90c354156e90c622006e90c220e0"))
    sensor = next(
        s for s in _sensor_entities_for(hass, coord) if s.unique_id.endswith("avocado_check")
    )
    assert sensor.native_value == "stop"
    assert sensor.extra_state_attributes["avocado_results"] == {
        "motor_5": "notPluggedIn",
        "usb": "controlBoxMalfunction",
    }
    assert switch.is_on is False
    emit(client, bytes.fromhex("6e90c230006e90c24000"))
    assert sensor.native_value == "repeat" and switch.is_on is False
    emit(client, bytes.fromhex("6e9039255c6e90a29c3c6e90b1a04f"))
    private = record_20_len(6, 3, 2, b"\x00private")
    emit(client, private[:7])
    assert coord.controller.capture_filter()[1].feed(private[7:])
    emit(client, private[7:])
    reports = coord.controller.protocol_diagnostics
    assert reports["motors"][2]["angle"] == 37
    assert reports["massage1"] == 2 and reports["massage3"] == 4
    assert reports["usb"] and reports["ble"] and reports["playing"]
    assert "name_bytes" not in str(reports)


async def test_disabled_schedule_requires_confirmed_wake_and_target(plus):
    _, client, call = plus
    emit(client, CLOCK)
    schedule = {"enabled": False, "time": "22:15", "slot": 7, "confirm_slot_overwrite": True}
    with raises_key("alarm_wake_action_required"):
        await call("set_alarm", **schedule)
    with raises_key("alarm_confirmation_required"):
        await call("set_alarm", **schedule, wake_action="memory_1")
    await call("set_alarm", **schedule, wake_action="memory_1", confirm_custom_position=True)
    assert frames(client) == [record_20_len(5, 1, 1, (7, 0, 22, 15, 0x2E, 0))]


async def test_no_checksum_or_fallback_as_reported_data(plus):
    coord, client, _ = plus
    emit(client, CLOCK + record_20_len(5, 1, 2, (3, 0, 7, 30, 0x58)))
    assert not coord.controller_state.get(avocado_plus.ALARMS)
    emit(client, record_20_len(9, 3, 2, (1,)))
    assert "ble" not in coord.controller.protocol_diagnostics
    emit(client, record_20_len(1, 2, 2, (1, 0, 75, 3)))
    assert coord.controller.protocol_diagnostics["report_1_2"] == {"height": 7.5, "type": 3}
    emit(client, record_20_len(9, 3, 2, (0, 1)) + record_20_len(9, 4, 2, (0, 0)))
    reports = coord.controller.protocol_diagnostics
    assert reports["ble"] and not reports["usb"]


@pytest.mark.parametrize("disconnect", [False, True])
async def test_cancellation_settles_motion_and_never_stops_a_replacement_link(disconnect):
    client = client_on(service("n1"))
    replacement = client_on(service("n1"))
    ctrl = controller(client, "UTRM")
    entered, finish = asyncio.Event(), asyncio.Event()

    async def send(_char, data, *, response):
        if data == b"\x24":
            entered.set()
            await finish.wait()

    with virtual_clock():
        await ctrl.async_on_connect(session_for(ctrl, client))
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = send
        move = asyncio.create_task(ctrl.hold_control("head_up", 1000))
        await entered.wait()
        move.cancel()
        await asyncio.sleep(0)
        assert not move.done() and frames(client) == [b"\x24"]
        if disconnect:
            ctrl.on_disconnect()
            ctrl._coordinator.client = replacement
        finish.set()
        with pytest.raises((asyncio.CancelledError, BedNotConnectedError)):
            await move
    assert frames(client) == ([b"\x24"] if disconnect else [b"\x24", b"\x6e"])
    assert not frames(replacement)


async def test_self_test_stop_during_start_wins_over_commanded_state(hass, plus):
    coord, client, _ = plus
    switch = next(
        s for s in _switch_entities_for(hass, coord) if s.unique_id.endswith("avocado_detection")
    )
    emit(client, bytes.fromhex("6e90c101c0"))
    client.write_gatt_char.side_effect = lambda *_args, **_kwargs: emit(
        client, bytes.fromhex("6e90c220e0")
    )
    await switch.async_turn_on()
    assert switch.is_on is False


async def test_version_one_gates_normal_controls_but_keeps_stop_test_and_alarms(hass, plus):
    coord, client, call = plus
    buttons = _button_entities_for(hass, coord)
    stop = next(b for b in buttons if b.unique_id.endswith("_stop"))
    ordinary = [
        b
        for b in buttons
        if b.unique_id.endswith(
            (
                "_preset_flat",
                "_program_memory_1",
                "_toggle_light",
                "_massage_all_off",
                "_avocado_save_tv",
            )
        )
    ]
    assert len(ordinary) == 5
    covers = _cover_entities_for(hass, coord)
    timer = next(
        s for s in _select_entities_for(hass, coord) if s.unique_id.endswith("massage_timer")
    )
    controls = [*ordinary, *covers, timer]
    assert len(covers) == 3 and all(entity.available for entity in controls)
    emit(client, bytes.fromhex("6e900001ff6e90c101c0") + CLOCK + RECORD)
    await coord.controller._queries
    client.write_gatt_char.reset_mock()
    assert not any(entity.available for entity in controls)
    with raises_key("avocado_2_version"):
        await call("goto_preset", preset=1)
    with raises_key("avocado_2_version"):
        coord.controller.validate_hold_control("head_up", 500)
    with raises_key("avocado_2_version"):
        coord.controller.validate_timed_movement("back", "up", 500)
    assert not frames(client)
    assert stop.available
    await stop.async_press()
    switch = next(
        s for s in _switch_entities_for(hass, coord) if s.unique_id.endswith("avocado_detection")
    )
    assert switch.available
    await switch.async_turn_on()
    await call("avocado_alarm", operation="delete", slot=3, confirmed=True)
    assert len(frames(client)) == 3
    emit(client, bytes.fromhex("6e900002ff"))
    assert all(entity.available for entity in controls)


@pytest.mark.parametrize("fail_first", [False, True])
async def test_each_version_one_batch_survives_later_version_until_subscription_ends(
    plus, fail_first
):
    coord, client, _ = plus
    if fail_first:
        client.write_gatt_char.side_effect = [BleakError("probe failed"), *([None] * 13)]
    emit(client, bytes.fromhex("6e900001ff6e900001ff6e900002ff"))
    await coord.controller._queries
    column = 4 if coord.controller._link.single else 3
    assert [f.hex() for f in frames(client)] == [row[column] for row in VECTORS[10:17]] * 2
    client.write_gatt_char.reset_mock()
    emit(client, bytes.fromhex("6e900001ff"))
    query = coord.controller._queries
    await coord.controller.stop_notify()
    with pytest.raises(asyncio.CancelledError):
        await query
    assert not frames(client)


@pytest.mark.parametrize("route", ["w1", "n1"])
async def test_service_changed_cancels_probes_even_if_inflight_write_fails(route, monkeypatch):
    monkeypatch.setattr(app, "PROBE_INTERVAL", 0)
    client = client_on(gatt_service(), service(route))
    ctrl = controller(client)
    await ctrl.async_on_connect(session_for(ctrl, client))
    char, changed = client.start_notify.await_args_list[0].args
    client.write_gatt_char.reset_mock()

    async def fail_after_reset(*args, **kwargs):
        await asyncio.sleep(0)
        changed(char, bytearray(4))
        client.write_gatt_char.side_effect = None
        await asyncio.sleep(0)
        raise BleakError("probe failed after reset")

    client.write_gatt_char.side_effect = fail_after_reset
    emit(client, bytes.fromhex("6e900001ff6e900001ff"))
    query = ctrl._queries
    await asyncio.gather(query, return_exceptions=True)
    assert len(frames(client)) == 1
    assert query.cancelled()


async def test_alarm_change_passively_waits_for_its_row_after_clock(plus, monkeypatch):
    coord, client, call = plus
    monkeypatch.setattr(avocado_plus, "_REPLY_TIMEOUT", 2)
    emit(client, CLOCK)
    waiting = asyncio.Event()
    original = coord.controller._reported.wait

    async def wait():
        waiting.set()
        return await original()

    monkeypatch.setattr(coord.controller._reported, "wait", wait)
    task = asyncio.create_task(call("avocado_alarm", operation="delete", slot=3, confirmed=True))
    await asyncio.wait_for(waiting.wait(), timeout=1)
    assert not frames(client)
    emit(client, RECORD)
    await task
    assert frames(client) == [bytes.fromhex("6e200805020103a1")]


@pytest.mark.parametrize("configured", [False, True])
async def test_readable_notification_values_redact_private_records(hass, plus, configured):
    coord, client, _ = plus
    capture = BLEDiagnosticRunner(hass, ADDRESS, coordinator=coord if configured else None)
    capture._client = client
    capture._using_coordinator_connection = configured
    char = client.services[0].characteristics[1]
    char.properties.append("read")
    info = CharacteristicInfo(uuid=char.uuid, handle=char.handle, properties=char.properties)
    for message in (RECORD, record_20_len(6, 3, 2, b"\x00Private")):
        client.read_gatt_char = AsyncMock(return_value=bytearray(message))
        assert await capture._read_characteristic(char, info, client)
        assert info.read_result == {"hex": REDACTED, "length": len(message), "ascii_preview": None}
    client.read_gatt_char = AsyncMock(return_value=bytearray(CLOCK))
    assert await capture._read_characteristic(char, info, client)
    assert info.read_result["hex"] == CLOCK.hex()


@pytest.mark.parametrize("plus", ["w4"], indirect=True)
async def test_w4_capture_only_shows_public_replies_on_the_configured_link(hass, plus):
    coord, client, _ = plus
    char = client.services[0].characteristics[1]
    char.properties.append("read")
    info = CharacteristicInfo(uuid=char.uuid, handle=char.handle, properties=char.properties)
    capture = BLEDiagnosticRunner(hass, ADDRESS, coordinator=coord)
    capture._client = client
    capture._using_coordinator_connection = True

    async def check(payload, expected):
        client.read_gatt_char = AsyncMock(return_value=bytearray(payload))
        assert await capture._read_characteristic(char, info, client)
        assert info.read_error is None
        assert info.read_result["hex"] == expected
        await capture._handle_notification(char.uuid, payload)
        assert capture._notifications[-1].data_hex == expected

    version = bytes.fromhex("6e900001ff")
    await check(CLOCK, CLOCK.hex())
    await check(version, version.hex())
    await check(version[:-1] + b"\x00", REDACTED)
    await check(RECORD, REDACTED)
    await check(b"continuation", REDACTED)
    private = record_20_len(6, 3, 2, b"\x00" + CLOCK)
    await check(private[:-6], REDACTED)
    await check(CLOCK, REDACTED)
    await check(private[-1:], REDACTED)
    await check(CLOCK, CLOCK.hex())
    capture._using_coordinator_connection = False
    await check(CLOCK, REDACTED)
    capture = BLEDiagnosticRunner(hass, "AA:BB:CC:DD:EE:31", coordinator=coord)
    capture._client = client
    capture._using_coordinator_connection = True
    await check(CLOCK, REDACTED)
    capture = BLEDiagnosticRunner(hass, ADDRESS)
    capture._client = client
    await check(version, REDACTED)


@pytest.mark.parametrize("plus", ["w4"], indirect=True)
async def test_w4_read_requires_the_selected_notifier(hass, plus):
    coord, client, _ = plus
    service = client.services[0]
    selected = service.characteristics[1]
    selected.properties.append("read")
    duplicate = SimpleNamespace(uuid=selected.uuid, handle=4, properties=["read"])
    service.characteristics.append(duplicate)
    capture = BLEDiagnosticRunner(hass, ADDRESS, coordinator=coord)
    capture._client = client
    capture._using_coordinator_connection = True
    client.read_gatt_char = AsyncMock(return_value=bytearray(CLOCK))

    (result,) = await capture._enumerate_services()
    _, public, private = result.characteristics
    assert public.read_result["hex"] == CLOCK.hex()
    assert private.read_result == {"hex": REDACTED, "length": len(CLOCK), "ascii_preview": None}


@pytest.mark.parametrize("plus", ["w4"], indirect=True)
@pytest.mark.parametrize("begin_during_read", [False, True])
@pytest.mark.parametrize("finish_during_read", [False, True])
async def test_w4_read_preserves_notifier_privacy(
    hass, plus, begin_during_read, finish_during_read
):
    coord, client, _ = plus
    char = client.services[0].characteristics[1]
    char.properties.append("read")
    private = record_20_len(6, 3, 2, b"\x00" + CLOCK)
    if not begin_during_read:
        emit(client, private[:-6])
    capture = BLEDiagnosticRunner(hass, ADDRESS, coordinator=coord)
    capture._client = client
    capture._using_coordinator_connection = True

    async def read(target):
        assert target is char
        if begin_during_read:
            emit(client, private[:-6])
        if finish_during_read:
            emit(client, private[-6:])
        return bytearray(CLOCK)

    client.read_gatt_char = AsyncMock(side_effect=read)
    info = CharacteristicInfo(uuid=char.uuid, handle=char.handle, properties=char.properties)
    assert await capture._read_characteristic(char, info, client)
    assert info.read_result == {"hex": REDACTED, "length": len(CLOCK), "ascii_preview": None}
    if not finish_during_read:
        framing = coord.controller.capture_filter()[1]
        assert framing.feed(CLOCK) and framing.feed(private[-1:])
        emit(client, private[-6:])
    client.read_gatt_char = AsyncMock(return_value=bytearray(CLOCK))
    assert await capture._read_characteristic(char, info, client)
    assert info.read_result["hex"] == CLOCK.hex()
