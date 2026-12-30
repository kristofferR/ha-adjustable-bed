"""Taly fixtures and Home Assistant's public Taly command paths."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.taly.controller import TalyController
from custom_components.adjustable_bed.beds.taly.temperature import TemperatureAction
from custom_components.adjustable_bed.codec import taly as wire
from custom_components.adjustable_bed.const import (
    BED_TYPE_TALY,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
)
from custom_components.adjustable_bed.errors import BedGattAccessDeniedError, BedNotConnectedError
from custom_components.adjustable_bed.profiles import taly
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from custom_components.adjustable_bed.state_keys import (
    LIGHT_TIMER_OPTION,
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
)
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock

ADDRESS = "AA:BB:CC:DD:EE:FF"
SCOPE = bytes.fromhex("A1 23 45 67")
F = wire.Family
FIXTURE = json.loads((Path(__file__).parent / "fixtures/taly_vectors.json").read_text())
TX = {row["id"]: bytes.fromhex(row["expected"]) for row in FIXTURE["frames"]}
RX = {row["id"]: bytes.fromhex(row["payload"]) for row in FIXTURE["parser"]}
MASSAGE_ALARM = bytes.fromhex("FFFFFFFF01000213010715008200020101B504")


def test_frozen_writes() -> None:
    def air(operation, opcode, data=b""):
        return wire.airbag(SCOPE, operation, opcode, data)

    def move(opcode, argument=0, scope=SCOPE):
        return wire.bed_move(scope, opcode, argument)

    assert {
        "back-raise": move(3),
        "back-lower": move(4),
        "stop": move(0),
        "flat": move(8, scope=wire.BROADCAST),
        "tv-recall": move(5, 0x51, wire.BROADCAST),
        "tv-save": move(5, 0x5F, wire.BROADCAST),
        "memory1-save": move(0x0A, 0xA0),
        "features": wire.bed_query(SCOPE, 0x2A),
        "light-memory": wire.bed_query(SCOPE, 0x1C, b"\x02"),
        "observer-presence": wire.bed_query(wire.BROADCAST, 0x0C, b"\x0f", length=11),
        "pair-inventory": wire.bed_query(wire.BROADCAST, 0x26, b"\x01"),
        "airbag-a3": air(1, 0x10, b"\0"),
        "airbag-features": air(2, 9, bytes(10)),
        "sealy-inflate": wire.airbag_jog(SCOPE, 10, 0x10),
        "sealy-deflate": wire.airbag_jog(SCOPE, 10, 1),
        "sealy-stop": wire.airbag_jog(SCOPE, 10, 0),
        "sealy-pressure": wire.airbag_pressure(SCOPE, 10, 50),
        "sealy-sequence-read": air(2, 1, b"\0"),
        "sealy-sequence-save": wire.airbag_sequence(SCOPE, ((10, 32, 45),)),
        "sealy-sequence-run": air(1, 2),
        "temp-v2-save-schedule": wire.TemperatureSchedule(2, 0x10, 10, 2, 45, 3, 1, 2).encode(),
        "temp-v2-save-alarm-time": wire.temperature_alarm(21, 45, 2, 10, 2),
        "temp-v2-slave-on": wire.temperature(0x13, b"\0\0\x11", length=20),
        "temp-v2-super-cold": wire.temperature_execution(2, 10, 1, boost=True),
        "temp-info": wire.temperature(0),
        "autofit-a3-save": wire.airbag_pressures(SCOPE, (1, 2, 3)),
        "autofit-a6-save": wire.airbag_pressures(SCOPE, (1, 2, 3, 4, 5, 6)),
        "trimix-pump-count": air(1, 0x20, b"\x04"),
    } == TX


def test_frozen_decoder_shapes() -> None:
    parsed = {name: wire.notification(data) for name, data in RX.items()}
    assert parsed.pop("truncated-drop") is None
    assert all(parsed.values())
    for name in ("sequence-query-reply", "sequence-save-reply"):
        assert (reply := parsed[name]) is not None
        assert wire.airbag_sequence_reply(reply) == ((10, 32, 45),)
    assert (slot := parsed["left-slot"]) is not None
    assert wire.slot_report(slot) == wire.SlotReport(2, 1, 0, SCOPE, 8)
    assert (schedule := parsed["temp-schedule-reply"]) is not None
    assert wire.temperature_schedule(schedule) == wire.TemperatureSchedule(
        2,
        0x11,
        10,
        2,
        45,
        3,
        1,
        2,
    )


def gatt(*, chunk_limit=20):
    write = SimpleNamespace(
        uuid=wire.WRITE,
        handle=1,
        descriptors=[],
        properties=["write-without-response"],
        max_write_without_response_size=chunk_limit,
    )
    notify = SimpleNamespace(uuid=wire.NOTIFY, handle=2, descriptors=[], properties=["notify"])
    chars = {c.uuid: c for c in (write, notify)}
    return [
        SimpleNamespace(
            uuid=wire.SERVICE, characteristics=(write, notify), get_characteristic=chars.get
        )
    ]


def frames(client):
    return [bytes(call.args[1]) for call in client.write_gatt_char.call_args_list]


async def transport(key: str, scope=SCOPE, *, chunk_limit=20):
    c = MagicMock(is_connected=True, address=ADDRESS, services=gatt(chunk_limit=chunk_limit))
    c.start_notify = AsyncMock()
    c.write_gatt_char = AsyncMock()
    co = MagicMock(client=c, address=ADDRESS, cancel_command=asyncio.Event())
    co.entry.data = {}
    controller = TalyController(co, taly.PROFILES[key], scope)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    return controller, co, c


def emit(client, frame, sender=None):
    char, callback = client.start_notify.call_args.args
    callback(char if sender is None else sender, bytearray(frame))


@pytest.mark.parametrize(
    "alternate", ["temp-schedule-reply", "temp-schedule-toggle-reply", "saved"]
)
async def test_schedule_transaction_only_accepts_current_target(alternate):
    controller, _co, client = await transport(taly.STEREO)
    reply = RX["temp-schedule-reply"] if alternate == "saved" else RX[alternate]
    if alternate == "saved":
        reply = reply[:7] + b"\x12" + reply[8:]

    async def write(_uuid, data, **_kwargs):
        if data == TX["temp-v2-save-schedule"]:
            emit(client, b"\x01\x02\x03\x04" + reply[4:])
            emit(client, reply, sender=object())
            assert frames(client) == [TX["temp-v2-save-schedule"]]
            asyncio.get_running_loop().call_later(0.01, emit, client, reply)

    client.write_gatt_char.side_effect = write
    action = TemperatureAction(
        "save_schedule",
        subordinate=True,
        enabled=False,
        hour=21,
        minute=45,
        cold_slave=2,
        hot_slave=3,
        hot_gear=45,
        hot_duration=2,
    )
    with virtual_clock():
        await action.execute(controller)
    assert frames(client) == [
        TX["temp-v2-save-schedule"],
        TX["temp-v2-save-alarm-time"],
        TX["temp-info"],
    ]


async def test_schedule_rejects_wrong_scope_on_every_retry():
    controller, _co, client = await transport(taly.STEREO)
    unrelated = b"\x01\x02\x03\x04" + RX["temp-schedule-toggle-reply"][4:]
    client.write_gatt_char.side_effect = lambda *_a, **_kw: emit(client, unrelated)
    with virtual_clock(), pytest.raises(TimeoutError):
        await TemperatureAction("save_schedule").execute(controller)
    assert len(frames(client)) == 6
    assert all(frame[7] == 0x12 for frame in frames(client))


async def test_sealy_release_and_chunk_boundaries():
    controller, co, client = await transport(taly.SEALY)
    with virtual_clock():
        await controller.hold_control("inflate_chamber_11", 300)
    assert frames(client) == [TX["sealy-inflate"], TX["sealy-stop"]]

    client.write_gatt_char.reset_mock()

    async def replace_link(*_args, **_kw):
        asyncio.get_running_loop().call_later(0.35, controller.on_disconnect)

    client.write_gatt_char.side_effect = replace_link
    with virtual_clock():
        await controller.hold_control("inflate_chamber_11", 300)
    assert frames(client) == [TX["sealy-inflate"]]
    assert co.client is client


@pytest.mark.parametrize("chunk_limit, lengths", [(20, [20, 20, 20, 12]), (18, [18] * 4)])
async def test_sealy_sequence_chunks(chunk_limit, lengths):
    from custom_components.adjustable_bed.beds.taly.airbag import AirbagAction

    controller, _co, client = await transport(taly.SEALY, chunk_limit=chunk_limit)

    async def reply(*_args, **_kw):
        if sum(map(len, frames(client))) == 72:
            emit(client, RX["sequence-save-reply"])

    client.write_gatt_char.side_effect = reply
    with virtual_clock():
        await AirbagAction("save_sequence", steps=((10, 32, 45),)).execute(controller)
    assert list(map(len, frames(client))) == lengths
    assert b"".join(frames(client)) == TX["sealy-sequence-save"]


@pytest.mark.parametrize("answer", [0xAA, 0x00, None])
async def test_only_a_wrong_password_answer_stops_startup(answer):
    controller, co, client = await transport(taly.BEDSTEAD)
    co.entry.data = {taly.CONF_TALY_PIN: "123456"}
    if answer is not None:
        reply = SCOPE + bytes.fromhex("01 00 2B 14 AF 00 00 00 00 00 00") + bytes((answer, 0, 0, 0, 0))
        client.write_gatt_char.side_effect = lambda *_a, **_kw: emit(client, reply)
    with virtual_clock():
        await controller._admit(controller.live())


async def test_a_bed_that_never_says_what_it_holds_has_nothing_saved():
    controller, _co, client = await transport(taly.BEDSTEAD)

    async def pressed(press):
        client.write_gatt_char.reset_mock()
        with virtual_clock():
            await press
        return frames(client)[-1]

    # Its built-in positions, as after "restore".
    assert await pressed(controller.preset_tv()) == wire.bed_move(SCOPE, 5)
    assert await pressed(controller.preset_zero_g()) == wire.bed_move(SCOPE, 9)
    assert await pressed(controller.preset_anti_snore()) == wire.bed_move(SCOPE, 0x0F)
    with pytest.raises(TimeoutError):  # A memory has none.
        await pressed(controller.preset_memory(1))


async def test_explicit_password_rejection_stops_startup():
    controller, _co, client = await transport(taly.BEDSTEAD)
    rejection = SCOPE + bytes.fromhex("01 00 2B 14 AF 00 00 00 00 00 00 BB 00 00 00 00")
    client.write_gatt_char.side_effect = lambda *_a, **_kw: emit(client, rejection)
    with pytest.raises(BedGattAccessDeniedError), virtual_clock():
        await controller._admit(controller.live())
    assert len(frames(client)) == 1
    assert controller._format_command_trace_payload(frames(client)[0]) is None


def _gatt_reply(client, name, *, features_on_setup=True):
    route = taly.identify(name)
    assert route is not None
    profile, scope = route
    auth_header = {
        F.BED: b"\x01\0\x2b\x14\xaf",
        F.AIRBAG: b"\xff\x14\x02\x11\0",
        F.TEMPERATURE: b"\xfe\x14\0\x0b\0",
        F.HUB: b"\xfd\x14\x02\x06\0",
    }[profile.family]

    async def send(_characteristic, data, **_kwargs):
        data = bytes(data)
        if data[4:9] == auth_header or data[4:8] == auth_header[:4]:
            emit(client, scope + auth_header + bytes(6) + b"\xaa" + bytes(4))
        elif features_on_setup and data[4:7] == b"\x01\0\x2a":
            emit(client, data[:4] + RX["features"][4:])
        elif data[4:9] == b"\x01\0\x26\x14\x01":
            emit(client, bytes.fromhex("FFFFFFFF01002714110400000000000000000000"))
        elif data[4:9] == b"\x01\0\x26\x14\x02":
            slots = (
                "FFFFFFFF010027141200010304674523A1080000",
                "FFFFFFFF010027141201110304684523A1080000",
                "FFFFFFFF010027141202020304694523A1080000",
                "FFFFFFFF010027141203130304704523A1080000",
            )
            emit(client, bytes.fromhex(slots[data[9]]))
        elif data[4:8] == b"\xfe\x10\0\x05":
            emit(client, scope + bytes.fromhex("FE10000500000A0000000000"))
        elif len(data) == 11 and data[4:7] == b"\x05\0\0" and data[7] in (0xA0, 0xAF):
            emit(client, data)
        elif data[4:8] == b"\xfe\x14\0\x12":
            emit(client, scope + RX["temp-schedule-toggle-reply"][4:])
        elif data[4:8] == b"\xfe\x10\0\0":
            emit(client, scope + RX["temp-info-reply"][4:])

    return send


@pytest.mark.parametrize(
    "name",
    [
        "TL-B-A1234567",
        "TL-A-A0123456",
        "C1-2-B0212345",
        "TL-W-B0112345",
        "TL-Q-3-F1312345",
    ],
)
async def test_home_assistant_entrypoints(
    hass,
    name,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    mock_async_ble_device_from_address,
):
    client = mock_bleak_client
    mock_async_ble_device_from_address.return_value.name = name
    client.address = ADDRESS
    client.services = gatt()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=_gatt_reply(client, name))
    data = {
        CONF_ADDRESS: ADDRESS,
        CONF_NAME: "Taly",
        CONF_BED_TYPE: BED_TYPE_TALY,
        CONF_BLE_DEVICE_NAME: name,
    }
    profile = setup_profile_for(data)
    assert profile is not None
    data.update(profile.settled(data))
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data=data, title="Taly")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime.controller, TalyController)
    reg = er.async_get(hass)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        if data[CONF_PROTOCOL_VARIANT] == taly.BEDSTEAD:
            cover = reg.async_get_entity_id("cover", DOMAIN, f"{ADDRESS}_back")
            assert cover
            await hass.services.async_call(
                "cover", "open_cover", {"entity_id": cover}, blocking=True
            )
            assert frames(client) == [TX["back-raise"], TX["stop"]]
            await hass.services.async_call(
                DOMAIN,
                "goto_preset",
                {"device_id": device.id, "preset": 1},
                blocking=True,
            )
            assert frames(client)[-1] == wire.bed_move(SCOPE, 0x0A, 0xA1)
            with raises_key("button_confirmation_required"):
                await hass.services.async_call(
                    DOMAIN,
                    "save_preset",
                    {"device_id": device.id, "preset": 1},
                    blocking=True,
                )
            assert frames(client)[-1] == wire.bed_move(SCOPE, 0x0A, 0xA1)
            await hass.services.async_call(
                DOMAIN,
                "save_preset",
                {"device_id": device.id, "preset": 1, "confirmed": True},
                blocking=True,
            )
            assert frames(client)[-2:] == [wire.bed_move(SCOPE, 0x0A, 0xAF), TX["memory1-save"]]

        elif data[CONF_PROTOCOL_VARIANT] == taly.SEALY:
            await hass.services.async_call(
                DOMAIN,
                "taly_airbag",
                {
                    "device_id": device.id,
                    "operation": "target_pressure",
                    "chamber": 11,
                    "pressure": 50,
                },
                blocking=True,
            )
            assert frames(client) == [wire.airbag_pressure(bytes.fromhex("A0123456"), 10, 50)]
        elif data[CONF_PROTOCOL_VARIANT] == taly.MONO_V1:
            await hass.services.async_call(
                DOMAIN,
                "taly_temperature",
                {
                    "device_id": device.id,
                    "operation": "run",
                    "mode": "cool",
                    "gear": 10,
                },
                blocking=True,
            )
            assert frames(client) == [wire.temperature_execution(2, 10, 1)]
        elif data[CONF_PROTOCOL_VARIANT] == "hub-a3":
            await hass.services.async_call(
                DOMAIN,
                "hold_control",
                {
                    "device_id": device.id,
                    "control": "right_back_up",
                    "duration": 0.2,
                },
                blocking=True,
            )
            assert frames(client) == [
                wire.bed_move(bytes.fromhex("A1234568"), opcode) for opcode in (3, 0)
            ]
            client.write_gatt_char.reset_mock()
            await hass.services.async_call(
                DOMAIN,
                "taly_airbag",
                {
                    "device_id": device.id,
                    "operation": "pumps",
                    "slot": "left",
                    "pumps": 2,
                },
                blocking=True,
            )
            assert frames(client) == [wire.airbag(bytes.fromhex("A1234569"), 1, 0x20, b"\x02")]
            client.write_gatt_char.reset_mock()
            with pytest.raises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN,
                    "taly_airbag",
                    {
                        "device_id": device.id,
                        "operation": "pumps",
                        "slot": "right",
                        "pumps": 2,
                    },
                    blocking=True,
                )
            assert not frames(client)
        else:
            await hass.services.async_call(
                DOMAIN,
                "taly_temperature",
                {
                    "device_id": device.id,
                    "operation": "save_schedule",
                    "mode": "cool",
                    "hour": 21,
                    "minute": 45,
                    "enabled": False,
                    "subordinate": True,
                    "cold_slave": 2,
                    "hot_gear": 45,
                    "hot_slave": 3,
                    "hot_duration": 2,
                },
                blocking=True,
            )
            assert frames(client) == [
                TX["temp-v2-save-schedule"],
                TX["temp-v2-save-alarm-time"],
                TX["temp-info"],
            ]
    assert await hass.config_entries.async_unload(entry.entry_id)


def test_clock_layouts_use_monday_to_sunday_numbering() -> None:
    from datetime import datetime

    sunday = datetime(2026, 12, 6, 7, 8, 9)
    assert wire.clock_fields(sunday, date_first=False) == bytes.fromhex("07 08 09 07 26 12 06")
    assert wire.clock_fields(sunday, date_first=True) == bytes.fromhex("26 12 06 07 08 09 07")


async def test_v1_can_disable_an_idle_alarm_without_saved_execution():
    controller, _co, client = await transport(taly.MONO_V1)
    idle = RX["temp-info-reply"][:9] + b"\x00" + RX["temp-info-reply"][10:]
    disabled = SCOPE + bytes.fromhex("FE 10 00 03 00 00 00 00 00 00 00 00")
    alarm_off = wire.temperature(3)

    async def reply(_uuid, data, **_kw):
        if data == TX["temp-info"]:
            emit(client, idle)
        elif data == alarm_off:
            emit(client, disabled)

    client.write_gatt_char.side_effect = reply
    with virtual_clock():
        await TemperatureAction("save_alarm", enabled=False).execute(controller)
    assert frames(client) == [TX["temp-info"], alarm_off]


async def test_sealy_release_uses_original_scope_after_selection_changes():
    controller, _co, client = await transport(taly.SEALY)

    async def change_scope(_uuid, data, **_kwargs):
        if data == TX["sealy-inflate"]:
            asyncio.get_running_loop().call_later(
                0.35,
                setattr,
                controller,
                "scope",
                bytes.fromhex("A0123456"),
            )

    client.write_gatt_char.side_effect = change_scope
    with virtual_clock():
        await controller.hold_control("inflate_chamber_11", 300)
    assert frames(client) == [TX["sealy-inflate"], TX["sealy-stop"]]


def test_discovery_requires_an_ordinary_taly_name():
    from custom_components.adjustable_bed.detection import (
        detect_bed_type_detailed,
        get_bed_type_options,
    )

    service_info = SimpleNamespace(
        address=ADDRESS,
        name="TL-Q-3-?1312345",
        service_uuids=[wire.SERVICE],
        manufacturer_data={},
        service_data={},
        advertisement=None,
        rssi=-45,
    )
    result = detect_bed_type_detailed(service_info)
    assert result.bed_type == BED_TYPE_TALY
    assert any(row["value"] == BED_TYPE_TALY for row in get_bed_type_options())
    service_info.name = "TL-A-11-A0112345"
    assert detect_bed_type_detailed(service_info).bed_type != BED_TYPE_TALY


async def test_frozen_airbag_and_temperature_notifications_publish_feedback():
    trial, _co, client = await transport(taly.SEALY)
    emit(client, RX["airbag-pressure"])
    emit(client, RX["sequence-query-reply"])
    state = trial.feedback(trial.target(F.AIRBAG))
    assert state["pressures"] == [5.1, 36.7]
    assert state["sequence"] == [{"chamber": 11, "inflate": 3.2, "deflate": 4.5}]

    temperature, _co, client = await transport(taly.STEREO)
    target = temperature.target(F.TEMPERATURE)
    for name in ("temp-info-reply", "temp-schedule-reply", "temp-slave-0d-reply"):
        emit(client, RX[name])
    state = temperature.feedback(target)
    assert state["water_temperature"] == 23.5
    assert state["state"] == 2
    assert state["subordinate_gear"] == 3
    assert state["enabled"] is True
    assert state["subordinate_enabled"] is True

    emit(client, RX["temp-state-reply"])
    emit(client, RX["temp-slave-10-reply"])
    emit(client, RX["truncated-drop"])
    state = temperature.feedback(target)
    assert state["state"] == 0x32
    assert state["subordinate_gear"] == 2


async def test_bed_reports_keep_instant_settings_separate_from_saved_settings():
    controller, _co, client = await transport(taly.BEDSTEAD)
    target = controller.target(F.BED)

    emit(client, RX["features"])
    emit(client, bytes.fromhex("A123456701001C14020007020000000000000000"))
    emit(client, bytes.fromhex("A123456701001C14040102030100000000000000"))
    state = controller.feedback(target)
    assert state["light_memory"] == [7, 2]
    assert state["light_level"] is None
    assert state["massage_memory"] == [1, 2, 3, 2]
    assert state["massage_settings"] == {"back": 1, "legs": 2, "frequency": 3, "timer": 2}

    emit(client, bytes.fromhex("A123456705000005230000"))
    emit(client, bytes.fromhex("A123456705000001200000"))
    emit(client, bytes.fromhex("A123456705000002230000"))
    emit(client, bytes.fromhex("A123456705000003270000"))
    state = controller.feedback(target)
    assert state["light_level"] == 5
    assert state["massage_settings"] == {"back": 3, "legs": 3, "frequency": 4, "timer": 2}
    assert state["massage_memory"] == [1, 2, 3, 2]

    emit(client, bytes.fromhex("A1234567050000011C0000"))
    assert controller.feedback(target)["light_level"] == 0
    assert controller.feedback(target)["light_timer"] == 0
    assert controller.feedback(target)["light_on"] is True

    emit(client, bytes.fromhex("A1234567050000001C0000"))
    state = controller.feedback(target)
    assert state["massage_running"] is False
    assert state["massage_settings"] == {"back": 0, "legs": 0, "frequency": 0, "timer": 0}


async def test_alarm_support_reports_replace_previous_alarm_values():
    controller, _co, client = await transport(taly.BEDSTEAD)
    target = controller.target(F.BED)
    emit(client, bytes.fromhex("A1234567010004132F07150082000201010000"))
    assert controller.feedback(target)["alarm"] == {
        "kind": "speaker", "enabled": True, "time": "07:15", "weekdays": [0, 6],
        "wake_action": "memory_1", "massage": True, "ring": True,
    }
    emit(client, bytes.fromhex("123456780100031300"))
    assert controller.feedback(target)["alarm"]["enabled"] is True
    emit(client, bytes.fromhex("A12345670100031300"))
    assert controller.feedback(target)["alarm"] == {
        "kind": "standard", "enabled": False, "time": "00:00", "weekdays": [],
        "wake_action": "none", "massage": False, "ring": False,
    }


async def test_airbag_autofit_schedule_query_report_and_disabled_defaults():
    controller, _co, client = await transport(taly.SEALY)
    target = controller.target(F.AIRBAG)
    emit(client, bytes.fromhex("A1234567FF14020C000123450600820100000000"))
    feedback = controller.feedback(target)
    assert feedback["autofit_enabled"] is True
    assert (feedback["autofit_start"], feedback["autofit_end"]) == ("23:45", "06:00")
    assert feedback["autofit_weekdays"] == [0, 6]
    emit(client, bytes.fromhex("A1234567FF1403100001"))
    emit(client, bytes.fromhex("12345678FF14031000A1"))
    assert controller.feedback(target) == feedback
    emit(client, bytes.fromhex("A1234567FF14031000A1"))
    feedback = controller.feedback(target)
    assert feedback["autofit_enabled"] is False
    assert (feedback["autofit_start"], feedback["autofit_end"]) == ("00:00", "00:00")
    assert feedback["autofit_weekdays"] == []
    emit(client, bytes.fromhex("A1234567FF14020F0018FCFFFF00000000000000"))
    assert controller.feedback(target)["autofit_interval_seconds"] == -1


async def test_partial_temperature_reports_preserve_measurement_and_schedule_fields():
    controller, _co, client = await transport(taly.STEREO)
    target = controller.target(F.TEMPERATURE)
    emit(client, RX["temp-info-reply"])
    emit(client, RX["temp-schedule-reply"])
    emit(client, SCOPE + bytes.fromhex("FE140011000000"))
    assert controller.feedback(target)["subordinate_enabled"] is True
    emit(client, bytes.fromhex("12345678FE1000040000250000000000"))
    assert controller.feedback(target)["state"] == 2
    for packet, state, gear in (
        ("FE1000040000250000000000", 1, 37),
        ("FE10000500000A0000000000", 2, 10),
        ("FE1000060000000000000000", 0, 0),
    ):
        emit(client, SCOPE + bytes.fromhex(packet))
        feedback = controller.feedback(target)
        assert (feedback["state"], feedback["gear"]) == (state, gear)
        assert feedback["water_temperature"] == 23.5
        assert (feedback["alarm_hour"], feedback["alarm_minute"]) == (21, 45)
    emit(client, SCOPE + bytes.fromhex("FE140013000001000000000000000000"))
    feedback = controller.feedback(target)
    assert feedback["enabled"] is True and feedback["subordinate_enabled"] is False
    assert feedback["schedule"] == {
        "mode": 2, "flags": 1, "cold": 10, "cold_slave": 2, "hot": 45,
        "hot_slave": 3, "cold_duration": 1, "hot_duration": 2,
    }


async def _load_taly_action_entry(hass, client, name, address, *, features_on_setup=True):
    client.address = address
    client.services = gatt()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(
        side_effect=_gatt_reply(client, name, features_on_setup=features_on_setup)
    )
    data = {
        CONF_ADDRESS: address,
        CONF_NAME: "Taly",
        CONF_BED_TYPE: BED_TYPE_TALY,
        CONF_BLE_DEVICE_NAME: name,
    }
    profile = setup_profile_for(data)
    assert profile is not None
    data.update(profile.settled(data))
    entry = MockConfigEntry(domain=DOMAIN, unique_id=address, data=data, title="Taly")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, address), entry.entry_id)
    assert device is not None
    client.write_gatt_char.reset_mock()
    return entry, device.id


@pytest.fixture
async def taly_action_device(
    request,
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    mock_async_ble_device_from_address,
):
    name, features_on_setup = (
        request.param if isinstance(request.param, tuple) else (request.param, True)
    )
    mock_async_ble_device_from_address.return_value.name = name
    client = mock_bleak_client
    entry, device_id = await _load_taly_action_entry(
        hass, client, name, ADDRESS, features_on_setup=features_on_setup
    )
    identified = taly.identify(name)
    assert identified is not None

    async def call(service, operation, **settings):
        with virtual_clock():
            results = await hass.services.async_call(
                DOMAIN,
                service,
                {"device_id": device_id, "operation": operation, **settings},
                blocking=True,
                return_response=True,
            )
        assert results is not None
        return results[entry.entry_id]

    yield client, identified[1], call
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "taly_action_device, domain, key, scope",
    [
        (("TL-B-A1234567", False), "select", "massage_timer", SCOPE),
        (("TL-Q-3-F1312345", False), "button", "left_save_massage_memory", SCOPE),
    ],
    indirect=["taly_action_device"],
)
async def test_late_features_add_massage_entities(hass, taly_action_device, domain, key, scope):
    client, _, _ = taly_action_device
    registry = er.async_get(hass)
    assert registry.async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}") is None
    emit(client, scope + RX["features"][4:])
    await hass.async_block_till_done()
    assert registry.async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}") is not None


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize(
    "key, opcode, argument, off_opcode",
    [("light_timer", 0x19, 0, 0x4B), ("massage_timer", 0x16, 1, 0x1C)],
)
async def test_repeated_timer_selection_remains_on(
    hass, taly_action_device, key, opcode, argument, off_opcode
):
    client, scope, _ = taly_action_device
    timer = er.async_get(hass).async_get_entity_id("select", DOMAIN, f"{ADDRESS}_{key}")
    assert timer is not None
    with virtual_clock():
        for option in ("10 min", "10 min", "Off"):
            await hass.services.async_call(
                "select", "select_option", {"entity_id": timer, "option": option}, blocking=True
            )
    assert frames(client) == [wire.bed_move(scope, opcode, argument)] * 2 + [
        wire.bed_move(scope, off_opcode, 0)
    ]


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize(
    ("choice", "newer_report", "running"),
    [(0, False, False), (1, False, True), (0, True, True)],
)
async def test_massage_timer_updates_running_state(hass, taly_action_device, choice, newer_report, running):
    client, scope, call = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    features = bytearray(RX["features"])
    features[12] = int(choice == 0)
    emit(client, features)
    assert coordinator.controller_state.get(MASSAGE_ACTIVE) is (choice == 0)

    timer_frame = wire.bed_move(scope, 0x1C, 0) if choice == 0 else wire.bed_move(scope, 0x16, 1)

    async def reply(_uuid, data, **_kwargs):
        if newer_report and data == timer_frame:
            emit(client, features)

    client.write_gatt_char.side_effect = reply
    await call("taly_bed_comfort", "massage_timer", timer=choice)
    assert coordinator.controller_state.get(MASSAGE_ACTIVE) is running
    assert coordinator.controller_state.get(MASSAGE_TIMER_MINUTES) == choice * 10
    timer = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_massage_timer_mode")
    assert timer is not None
    assert hass.states.get(timer).state == str(choice * 10)
    emit(client, scope + bytes.fromhex("01001C14020007020000000000000000"))
    assert coordinator.controller_state.get(MASSAGE_ACTIVE) is running

    toggle = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{ADDRESS}_massage_all_toggle")
    assert toggle is not None
    with virtual_clock():
        await hass.services.async_call("button", "press", {"entity_id": toggle}, blocking=True)
    assert frames(client) == [timer_frame, wire.bed_move(scope, 0x1C, int(not running))]


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize("report", [None, "features", "timer"])
async def test_massage_power_preserves_newer_receiver_state(hass, taly_action_device, report):
    client, scope, call = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    features = bytearray(RX["features"])
    features[12] = 0
    emit(client, features)
    assert coordinator.controller_state.get(MASSAGE_ACTIVE) is False
    start = wire.bed_move(scope, 0x1C, 1)

    async def reply(_uuid, data, **_kwargs):
        if data == start:
            if report == "features":
                emit(client, features)
            elif report == "timer":
                emit(client, wire.bed_move(scope, 0x1C, 0))

    client.write_gatt_char.side_effect = reply
    await call("taly_bed_comfort", "massage_power", enabled=True)
    assert frames(client) == [start]
    running = report is None
    assert coordinator.controller_state.get(MASSAGE_ACTIVE) is running
    emit(client, scope + bytes.fromhex("01001C14020007020000000000000000"))
    assert coordinator.controller_state.get(MASSAGE_ACTIVE) is running

    toggle = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{ADDRESS}_massage_all_toggle")
    assert toggle is not None
    client.write_gatt_char.side_effect = None
    with virtual_clock():
        await hass.services.async_call("button", "press", {"entity_id": toggle}, blocking=True)
    assert frames(client) == [start, wire.bed_move(scope, 0x1C, int(not running))]
    assert coordinator.controller_state.get(MASSAGE_ACTIVE) is (not running)


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize("report", [None, "power", "timer"])
async def test_light_timer_off_clears_power_but_preserves_newer_reports(
    hass, taly_action_device, report
):
    client, scope, call = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    features = bytearray(RX["features"])
    features[11] = 1
    emit(client, features)
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
    off_frame = wire.bed_move(scope, 0x4B)

    async def reply(_uuid, data, **_kwargs):
        if data != off_frame:
            return
        if report == "power":
            emit(client, features)
        elif report == "timer":
            emit(client, wire.bed_move(scope, 0x1A))

    client.write_gatt_char.side_effect = reply
    await call("taly_bed_comfort", "light_timer", timer=0)
    assert frames(client) == [off_frame]
    expected_timer = "8 hours" if report == "timer" else "Off"
    expected_power = report == "power"
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is expected_power
    assert coordinator.controller_state.get(LIGHT_TIMER_OPTION) == expected_timer
    emit(client, scope + bytes.fromhex("01001C14020007020000000000000000"))
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is expected_power
    assert coordinator.controller_state.get(LIGHT_TIMER_OPTION) == expected_timer


@pytest.mark.parametrize("taly_action_device", ["TL-W-B0112345"], indirect=True)
async def test_super_cool_uses_cooling_gear_when_last_run_was_heat(hass, taly_action_device):
    client, scope, _ = taly_action_device
    entity = er.async_get(hass).async_get_entity_id(
        "button", DOMAIN, f"{ADDRESS}_temperature_super_cool"
    )
    assert entity is not None

    async def reply(_uuid, data, **_kwargs):
        if data[7] == 0x0A:
            emit(client, scope + bytes.fromhex("FE10000A00010C011C020000"))
        elif data[7] == 5:
            emit(client, scope + bytes.fromhex("FE10000500000C0000000000"))

    client.write_gatt_char.side_effect = reply
    with virtual_clock():
        await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
    assert frames(client) == [wire.temperature(0x0A), wire.temperature_execution(2, 12, 1, boost=True)]


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
async def test_save_massage_preflights_every_target(
    hass, taly_action_device, mock_establish_connection, mock_async_ble_device_from_address
):
    first, scope, _ = taly_action_device
    (first_entry,) = hass.config_entries.async_entries(DOMAIN)
    first_device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, ADDRESS), first_entry.entry_id
    )
    assert first_device is not None
    address = "AA:BB:CC:DD:EE:01"
    name = "TL-B-A1234568"
    second = MagicMock(is_connected=True, disconnect=AsyncMock())
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = second
    mock_async_ble_device_from_address.return_value = SimpleNamespace(
        address=address, name=name, details={"source": "local"}
    )
    entry, second_id = await _load_taly_action_entry(
        hass, second, name, address, features_on_setup=False
    )
    try:
        unsupported = bytearray(RX["features"])
        unsupported[:4] = bytes.fromhex("A1234568")
        unsupported[10] = 0
        emit(second, unsupported)

        async def acknowledge_save(_uuid, data, **_kwargs):
            assert data[4:9] == bytes.fromhex("01001C1401")
            emit(first, scope + bytes.fromhex("01001C1401"))

        first.write_gatt_char.side_effect = acknowledge_save
        with pytest.raises(ServiceValidationError), virtual_clock():
            await hass.services.async_call(
                DOMAIN,
                "taly_bed_comfort",
                {
                    "device_id": [first_device.id, second_id],
                    "operation": "save_massage",
                    "confirmed": True,
                },
                blocking=True,
            )
        assert not frames(first)
        assert not frames(second)
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize("operation", ["save_massage", "confirmed_button", "massage_power"])
async def test_massage_action_reconnects_and_reads_delayed_capability(
    hass, taly_action_device, mock_establish_connection, operation
):
    client, scope, call = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    await coordinator.async_disconnect()
    mock_establish_connection.reset_mock()
    startup = _gatt_reply(client, "TL-B-A1234567", features_on_setup=False)
    feature_queries = 0

    async def reply(uuid, data, **kwargs):
        if bytes(data[4:7]) == b"\x01\0\x2a":
            nonlocal feature_queries
            feature_queries += 1
            if feature_queries > 1:
                emit(client, RX["features"])
        elif bytes(data[4:9]) == bytes.fromhex("01001C1401"):
            emit(client, scope + bytes.fromhex("01001C1401"))
        else:
            await startup(uuid, data, **kwargs)

    client.write_gatt_char.side_effect = reply
    if operation == "confirmed_button":
        button = er.async_get(hass).async_get_entity_id(
            "button", DOMAIN, f"{ADDRESS}_save_massage_memory"
        )
        assert button is not None
        with raises_key("button_confirmation_required"):
            await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
        assert not frames(client)
        with virtual_clock():
            await hass.services.async_call(
                DOMAIN, "press_confirmed", {"entity_id": button, "confirmed": True}, blocking=True
            )
    elif operation == "save_massage":
        await call("taly_bed_comfort", "save_massage", confirmed=True)
    else:
        await call("taly_bed_comfort", "massage_power", enabled=True)
    mock_establish_connection.assert_awaited_once()
    assert feature_queries == 2
    if operation == "massage_power":
        assert frames(client)[-1] == wire.bed_move(scope, 0x1C, 1)
    else:
        assert frames(client)[-1][4:9] == bytes.fromhex("01001C1401")


async def _set_massage_alarm(hass, device_id, **options):
    await hass.services.async_call(
        DOMAIN,
        "set_alarm",
        {
            "device_id": device_id,
            "enabled": True,
            "time": "07:15",
            "weekdays": ["monday", "sunday"],
            "wake_action": "memory_1",
            "massage": True,
            "sound": "alarm",
            **options,
        },
        blocking=True,
    )


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
async def test_shared_massage_alarm_reconnects_and_reads_delayed_capability(
    hass, taly_action_device, mock_establish_connection
):
    client, scope, _ = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None
    await coordinator.async_disconnect("idle_timeout")
    mock_establish_connection.reset_mock()
    startup = _gatt_reply(client, "TL-B-A1234567", features_on_setup=False)
    feature_queries = 0

    async def reply(uuid, data, **kwargs):
        nonlocal feature_queries
        if data == TX["features"]:
            feature_queries += 1
            if feature_queries == 2:
                asyncio.get_running_loop().call_later(0.01, emit, client, RX["features"])
        elif data == MASSAGE_ALARM:
            emit(client, scope + bytes.fromhex("010004130F07150082000201010000"))
        else:
            await startup(uuid, data, **kwargs)

    client.write_gatt_char.side_effect = reply
    with virtual_clock():
        await _set_massage_alarm(hass, device.id)

    mock_establish_connection.assert_awaited_once()
    assert feature_queries == 2
    assert frames(client)[-2:] == [TX["features"], MASSAGE_ALARM]


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize("replace_link", [False, True])
async def test_shared_massage_alarm_rejects_entire_batch_before_writing(
    hass, taly_action_device, mock_establish_connection, mock_async_ble_device_from_address,
    monkeypatch, replace_link,
):
    first, _, _ = taly_action_device
    (first_entry,) = hass.config_entries.async_entries(DOMAIN)
    first_coordinator = entry_runtime(hass, first_entry.entry_id)
    first_device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, ADDRESS), first_entry.entry_id
    )
    assert first_device is not None
    address = "AA:BB:CC:DD:EE:01"
    name = "TL-B-A1234568"
    second = MagicMock(is_connected=True, disconnect=AsyncMock())
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = second
    mock_async_ble_device_from_address.return_value = SimpleNamespace(
        address=address, name=name, details={"source": "local"}
    )
    entry, second_id = await _load_taly_action_entry(
        hass, second, name, address, features_on_setup=False
    )
    try:
        second_features = bytearray(bytes.fromhex("A1234568") + RX["features"][4:])
        second_features[10] = int(replace_link)

        async def second_reply(_uuid, data, **_kwargs):
            if data[4:7] == b"\x01\0\x2a":
                emit(second, second_features)

        second.write_gatt_char.side_effect = second_reply
        if replace_link:
            missing_massage = bytearray(RX["features"])
            missing_massage[10] = 0
            startup = _gatt_reply(first, "TL-B-A1234567", features_on_setup=False)

            async def first_reply(uuid, data, **kwargs):
                if data == TX["features"]:
                    emit(first, missing_massage)
                else:
                    await startup(uuid, data, **kwargs)

            execute = first_coordinator.async_execute_controller_command
            dispatch = False

            async def replace_before_write(*args, **kwargs):
                nonlocal dispatch
                if dispatch:
                    await first_coordinator.async_disconnect("idle_timeout")
                    first.is_connected = True
                dispatch = True
                return await execute(*args, **kwargs)

            first.write_gatt_char.side_effect = first_reply
            mock_establish_connection.return_value = first
            monkeypatch.setattr(
                first_coordinator, "async_execute_controller_command", replace_before_write
            )
            # The first target reconnects after both targets passed their live check.
            mock_async_ble_device_from_address.return_value = SimpleNamespace(
                address=ADDRESS, name="TL-B-A1234567", details={"source": "local"}
            )

        with virtual_clock(), pytest.raises(ServiceValidationError) as raised:
            await _set_massage_alarm(hass, [first_device.id, second_id])

        assert raised.value.translation_key == (
            "bed_changed" if replace_link else "alarm_option_not_supported"
        )
        assert (TX["features"] in frames(first)) == replace_link
        assert frames(second) == [wire.bed_query(bytes.fromhex("A1234568"), 0x2A)]
        assert not any(frame[4:7] == b"\x01\0\x02" for frame in frames(first))
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("taly_action_device", [("TL-B-A1234567", False)], indirect=True)
async def test_stop_cancels_shared_massage_alarm_during_feature_read(hass, taly_action_device):
    client, _, _ = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None
    reading = asyncio.Event()

    async def reply(_uuid, data, **_kwargs):
        if data == TX["features"]:
            reading.set()

    client.write_gatt_char.side_effect = reply
    alarm = asyncio.create_task(_set_massage_alarm(hass, device.id))
    try:
        await asyncio.wait_for(reading.wait(), 1)
        await hass.services.async_call(DOMAIN, "stop_all", {"device_id": device.id}, blocking=True)
    finally:
        await alarm

    assert frames(client) == [TX["features"], TX["stop"]]


@pytest.mark.parametrize("taly_action_device", [("TL-B-A1234567", False)], indirect=True)
async def test_shared_massage_alarm_validates_static_options_before_reading(
    hass, taly_action_device
):
    client, _, _ = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None

    with virtual_clock(), pytest.raises(ServiceValidationError) as raised:
        await _set_massage_alarm(hass, device.id, slot=2)

    assert raised.value.translation_key == "alarm_option_not_supported"
    assert raised.value.translation_placeholders["option"] == "slot"
    assert frames(client) == []


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize("disconnect", [False, True])
async def test_shared_massage_alarm_checks_peers_under_the_gatt_lock(
    hass, taly_action_device, mock_establish_connection, mock_async_ble_device_from_address,
    monkeypatch, disconnect,
):
    first, scope, _ = taly_action_device
    (first_entry,) = hass.config_entries.async_entries(DOMAIN)
    first_runtime = entry_runtime(hass, first_entry.entry_id)
    controller = first_runtime.controller
    assert isinstance(controller, TalyController)
    first_device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, ADDRESS), first_entry.entry_id
    )
    assert first_device is not None
    address = "AA:BB:CC:DD:EE:01"
    name = "TL-B-A1234568"
    second = MagicMock(is_connected=True, disconnect=AsyncMock())
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = second
    mock_async_ble_device_from_address.return_value = SimpleNamespace(
        address=address, name=name, details={"source": "local"}
    )
    entry, second_id = await _load_taly_action_entry(hass, second, name, address)
    pending_write = asyncio.Event()
    write_gatt = controller._write_gatt_with_retry

    async def close_link():
        second.is_connected = False

    second.disconnect.side_effect = close_link

    async def queue_alarm(*args, **kwargs):
        pending_write.set()
        await write_gatt(*args, **kwargs)

    async def reply(_uuid, data, **_kwargs):
        if data == MASSAGE_ALARM:
            emit(first, scope + bytes.fromhex("010004130F07150082000201010000"))

    monkeypatch.setattr(controller, "_write_gatt_with_retry", queue_alarm)
    first.write_gatt_char.side_effect = reply
    try:
        with virtual_clock():
            async with controller.ble_lock:
                alarm = asyncio.create_task(_set_massage_alarm(hass, [first_device.id, second_id]))
                await asyncio.wait_for(pending_write.wait(), 1)
                if disconnect:
                    assert await entry_runtime(hass, entry.entry_id).async_disconnect("idle_timeout")
                else:
                    await hass.services.async_call(
                        DOMAIN, "stop_all", {"device_id": second_id}, blocking=True
                    )

            if disconnect:
                with pytest.raises(ServiceValidationError) as raised:
                    await alarm
                assert raised.value.translation_key == "bed_changed"
            else:
                await alarm
        assert frames(first) == []
        second_stop = wire.bed_move(bytes.fromhex("A1234568"), 0)
        assert frames(second) == ([] if disconnect else [second_stop])
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("taly_action_device", ["TL-Q-3-F1312345"], indirect=True)
async def test_hub_uses_broadcast_clock_observer_and_alarm_for_a_single_frame(
    hass, taly_action_device
):
    client, scope, _ = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    controller = coordinator.controller
    assert isinstance(controller, TalyController)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None

    with virtual_clock(), raises_key("alarm_not_supported"):
        await _set_massage_alarm(hass, device.id)
    assert not frames(client)

    # The right frame is no longer bound. The single left frame is now the
    # intended destination of the hub's unaddressed alarm and observer traffic.
    emit(client, bytes.fromhex("FFFFFFFF010027141201110304684523A1000000"))
    target = controller.target(F.BED, "left")

    async def reply(_uuid, data, **_kwargs):
        if data == TX["observer-presence"]:
            emit(client, scope + bytes.fromhex("01000C0B010000"))
        elif data == MASSAGE_ALARM:
            emit(client, target.scope + bytes.fromhex("010004130F07150082000201010000"))

    client.write_gatt_char.side_effect = reply
    with virtual_clock():
        async with controller.transaction() as link:
            await controller._refresh(link, target, startup=True)
        await _set_massage_alarm(hass, device.id)

    assert frames(client)[0][:8] == bytes.fromhex("FFFFFFFF01000111")
    assert frames(client)[1] == TX["observer-presence"]
    assert frames(client)[-1] == MASSAGE_ALARM
    assert controller.feedback(target)["observer"] is True
    assert controller.feedback(target)["observer_type"] == "gw"
    assert controller.feedback(target)["alarm"]["enabled"] is True


@pytest.mark.parametrize("taly_action_device", ["TL-Q-3-F1312345"], indirect=True)
async def test_hub_preset_and_pairing_reports_stay_with_their_receivers(hass, taly_action_device):
    client, scope, _ = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    controller = entry_runtime(hass, entry.entry_id).controller
    assert isinstance(controller, TalyController)
    left = controller.target(F.BED, "left")
    right = controller.target(F.BED, "right")

    emit(client, left.scope + bytes.fromhex("03060A090000"))
    emit(client, right.scope + bytes.fromhex("03120AAB0000"))
    left_state = controller.feedback(left)["presets_saved"]
    right_state = controller.feedback(right)["presets_saved"]
    assert left_state["zero_gravity"] is True and left_state["memory_2"] is False
    assert right_state["zero_gravity"] is False and right_state["memory_2"] is True

    emit(client, left.scope + bytes.fromhex("FD0D02050000030000"))
    assert controller.protocol_diagnostics["remote_pairing"] is None
    for packet, state in (
        ("FD0D02050000030000", "pairing"),
        ("FD0D03050000010000", "cancelled"),
        ("FD0D03050000020000", "completed"),
    ):
        emit(client, scope + bytes.fromhex(packet))
        assert controller.protocol_diagnostics["remote_pairing"] == state


@pytest.mark.parametrize("taly_action_device", ["TL-Q-3-F1312345"], indirect=True)
async def test_hub_refresh_skips_broadcasts_when_a_second_frame_binds_while_queued(
    hass, taly_action_device, monkeypatch
):
    client, _, _ = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    controller = entry_runtime(hass, entry.entry_id).controller
    assert isinstance(controller, TalyController)
    unbound = bytes.fromhex("FFFFFFFF010027141201110304684523A1000000")
    bound = bytes.fromhex("FFFFFFFF010027141201110304684523A1080000")
    emit(client, unbound)
    left = controller.target(F.BED, "left")
    queued = asyncio.Event()
    writer = controller._write_gatt_with_retry
    skipped = MagicMock()
    monkeypatch.setattr("custom_components.adjustable_bed.beds.taly.transport.note_frame_skipped", skipped)

    async def queue_write(uuid, frame, **kwargs):
        if frame[:8] == bytes.fromhex("FFFFFFFF01000111"):
            queued.set()
        await writer(uuid, frame, **kwargs)

    monkeypatch.setattr(controller, "_write_gatt_with_retry", queue_write)

    async def refresh():
        async with controller.transaction() as link:
            await controller._refresh(link, left)

    with virtual_clock():
        async with controller.ble_lock:
            pending = asyncio.create_task(refresh())
            await asyncio.wait_for(queued.wait(), 1)
            emit(client, bound)
        await pending

    assert skipped.call_count == 2
    assert frames(client) == [
        TX["features"],
        TX["light-memory"],
        wire.bed_query(SCOPE, 0x1C, b"\x04"),
    ]


@pytest.mark.parametrize("taly_action_device", ["TL-Q-3-F1312345"], indirect=True)
async def test_hub_temperature_schedule_uses_broadcast_on_the_hub(taly_action_device):
    client, _, call = taly_action_device

    async def reply(_uuid, data, **_kwargs):
        if data[7] == 0x12:
            emit(client, wire.BROADCAST + RX["temp-schedule-toggle-reply"][4:])

    client.write_gatt_char.side_effect = reply
    await call("taly_temperature", "save_schedule", slot="right", hour=21, minute=45)
    assert frames(client) == [
        wire.TemperatureSchedule(2, 1, 10, 0, 28, 0, 1, 1).encode(),
        wire.temperature_alarm(21, 45, 2, 10, 0),
        TX["temp-info"],
    ]
    assert all(frame[:4] == wire.BROADCAST for frame in frames(client))


@pytest.mark.parametrize("taly_action_device", ["TL-Q-3-F1312345"], indirect=True)
async def test_taly_hub_service_reconnects_and_resolves_slot(
    hass, taly_action_device, mock_establish_connection
):
    client, _, call = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    await entry_runtime(hass, entry.entry_id).async_disconnect()
    mock_establish_connection.reset_mock()
    client.write_gatt_char.reset_mock()

    await call("taly_airbag", "pumps", slot="left", pumps=2)

    mock_establish_connection.assert_awaited_once()
    assert frames(client)[-1] == wire.airbag(bytes.fromhex("A1234569"), 1, 0x20, b"\x02")


@pytest.mark.parametrize("taly_action_device", ["TL-Q-3-F1312345"], indirect=True)
async def test_taly_hub_hold_control_reconnects_after_idle_disconnect(
    hass, taly_action_device, mock_establish_connection
):
    client, _, _ = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None
    await coordinator.async_disconnect("idle_timeout")
    mock_establish_connection.reset_mock()
    client.write_gatt_char.reset_mock()

    with virtual_clock():
        await hass.services.async_call(
            DOMAIN,
            "hold_control",
            {"device_id": device.id, "control": "right_back_up", "duration": 0.2},
            blocking=True,
        )

    mock_establish_connection.assert_awaited_once()
    right_scope = bytes.fromhex("A1234568")
    assert frames(client)[-2:] == [wire.bed_move(right_scope, opcode) for opcode in (3, 0)]


@pytest.mark.parametrize("taly_action_device", ["TL-Q-3-F1312345"], indirect=True)
async def test_taly_connected_hub_hold_replaces_active_motion(hass, taly_action_device):
    client, _, _ = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None
    right_scope = bytes.fromhex("A1234568")
    started = asyncio.Event()

    async def after_write(_uuid, data, **_kwargs):
        if data == wire.bed_move(right_scope, 3):
            started.set()

    async def hold(control: str, duration: float) -> None:
        await hass.services.async_call(
            DOMAIN, "hold_control",
            {"device_id": device.id, "control": control, "duration": duration},
            blocking=True,
        )

    client.write_gatt_char.side_effect = after_write
    with virtual_clock():
        first = asyncio.create_task(hold("right_back_up", 30))
        try:
            async with asyncio.timeout(2):
                await started.wait()
                await hold("right_back_down", 0.2)
                await first
        finally:
            if not first.done():
                first.cancel()
                await asyncio.gather(first, return_exceptions=True)
    assert frames(client) == [wire.bed_move(right_scope, opcode) for opcode in (3, 0, 4, 0)]


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize(
    ("operation", "settings", "opcode"),
    [
        ("massage_power", {"enabled": True}, 0x1C),
        ("massage_timer", {"timer": 1}, 0x16),
        ("massage_back_up", {}, 0x10),
    ],
)
async def test_massage_action_rechecks_capability_after_preflight_reconnect(
    hass, taly_action_device, mock_establish_connection, monkeypatch, operation, settings, opcode
):
    client, scope, call = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    execute = coordinator.async_execute_controller_command
    startup = _gatt_reply(client, "TL-B-A1234567", features_on_setup=False)
    feature_queries = 0

    async def reply(uuid, data, **kwargs):
        nonlocal feature_queries
        if data == wire.bed_query(scope, 0x2A):
            feature_queries += 1
            if feature_queries == 2:
                emit(client, RX["features"])
        else:
            await startup(uuid, data, **kwargs)

    async def execute_after_disconnect(*args, **kwargs):
        if kwargs["resource"] is None:
            await coordinator.async_disconnect()
        return await execute(*args, **kwargs)

    client.write_gatt_char.side_effect = reply
    mock_establish_connection.reset_mock()
    monkeypatch.setattr(coordinator, "async_execute_controller_command", execute_after_disconnect)

    await call("taly_bed_comfort", operation, **settings)

    mock_establish_connection.assert_awaited_once()
    assert feature_queries == 2
    assert frames(client)[-2:] == [wire.bed_query(scope, 0x2A), wire.bed_move(scope, opcode, 1)]


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
async def test_stop_cancels_massage_save_preflight_without_bed_changed(hass, taly_action_device):
    client, _, _ = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    await coordinator.async_disconnect()
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None
    startup = _gatt_reply(client, "TL-B-A1234567", features_on_setup=False)
    feature_queries = 0
    stop = None

    async def reply(uuid, data, **kwargs):
        nonlocal feature_queries, stop
        if bytes(data[4:7]) == b"\x01\0\x2a":
            feature_queries += 1
            if feature_queries == 2:
                stop = asyncio.create_task(
                    hass.services.async_call(
                        DOMAIN, "stop_all", {"device_id": device.id}, blocking=True
                    )
                )
        else:
            await startup(uuid, data, **kwargs)

    client.write_gatt_char.side_effect = reply
    try:
        result = await hass.services.async_call(
            DOMAIN,
            "taly_bed_comfort",
            {"device_id": device.id, "operation": "save_massage", "confirmed": True},
            blocking=True,
            return_response=True,
        )
    finally:
        if stop is not None:
            await stop
    assert stop is not None
    assert result == {}
    assert TX["stop"] in frames(client)
    assert not any(frame[4:9] == bytes.fromhex("01001C1401") for frame in frames(client))


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
async def test_save_massage_reports_link_loss_while_waiting_for_reply(hass, taly_action_device):
    client, _, call = taly_action_device
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    controller = entry_runtime(hass, entry.entry_id).controller
    assert isinstance(controller, TalyController)

    def disconnect(*_args, **_kwargs):
        asyncio.get_running_loop().call_soon(controller.on_disconnect)

    client.write_gatt_char.side_effect = disconnect
    with pytest.raises(BedNotConnectedError):
        await call("taly_bed_comfort", "save_massage", confirmed=True)


@pytest.mark.parametrize("taly_action_device", ["TL-Q-3-F1312345"], indirect=True)
async def test_empty_hub_inventory_removes_previously_discovered_slot_buttons(hass, taly_action_device):
    client, _, _ = taly_action_device
    registry = er.async_get(hass)
    unique_id = f"{ADDRESS}_left_save_massage_memory"
    button = registry.async_get_entity_id("button", DOMAIN, unique_id)
    assert button is not None
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    await coordinator.async_disconnect()
    startup = _gatt_reply(client, "TL-Q-3-F1312345")

    async def reply(uuid, data, **kwargs):
        if bytes(data[4:9]) == b"\x01\0\x26\x14\x01":
            emit(client, bytes.fromhex("FFFFFFFF01002714110000000000000000000000"))
        else:
            await startup(uuid, data, **kwargs)

    client.write_gatt_char.side_effect = reply
    with virtual_clock():
        assert await coordinator.async_connect()
    await hass.async_block_till_done()
    assert registry.async_get_entity_id("button", DOMAIN, unique_id) is None
    assert hass.states.get(button) is None


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
async def test_massage_timer_entity_survives_delayed_features_on_reconnect(hass, taly_action_device):
    client, scope, _ = taly_action_device
    registry = er.async_get(hass)
    timer = registry.async_get_entity_id("select", DOMAIN, f"{ADDRESS}_massage_timer")
    assert timer is not None
    level = registry.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_massage_head_level")
    assert level is not None
    assert hass.states.get(level).state == "0"
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    await coordinator.async_disconnect()
    assert hass.states.get(level).state == "unknown"
    client.write_gatt_char.side_effect = _gatt_reply(
        client, "TL-B-A1234567", features_on_setup=False
    )
    with virtual_clock():
        assert await coordinator.async_connect()
    assert hass.states.get(level).state == "0"
    emit(client, scope + bytes.fromhex("01001C14020007020000000000000000"))
    await hass.async_block_till_done()
    assert registry.async_get_entity_id("select", DOMAIN, f"{ADDRESS}_massage_timer") == timer
    assert hass.states.get(timer) is not None
    emit(client, RX["features"])
    await hass.async_block_till_done()
    assert registry.async_get_entity_id("select", DOMAIN, f"{ADDRESS}_massage_timer") == timer


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize("operation", ["save_light", "save_massage"])
async def test_comfort_save_uses_memory_values_and_stock_ack(taly_action_device, operation):
    client, scope, call = taly_action_device
    light_reply = bytes.fromhex("01001C14020007020000000000000000")

    async def reply(_uuid, data, **_kwargs):
        match bytes(data[4:9]):
            case b"\x01\x00\x1c\x14\x02":
                emit(client, scope + light_reply)
            case b"\x01\x00\x1c\x14\x03":
                emit(client, scope + bytes.fromhex("01001C14030007020000000000000000"))
            case b"\x01\x00\x1c\x14\x01":
                emit(client, scope + bytes.fromhex("01001C1401"))
    client.write_gatt_char.side_effect = reply
    with raises_key("button_confirmation_required"):
        await call("taly_bed_comfort", operation)
    assert not frames(client)
    result = await call("taly_bed_comfort", operation, confirmed=True)
    writes = frames(client)
    if operation == "save_massage":
        assert [data[4:9] for data in writes] == [bytes.fromhex("01001C1401")]
        return
    assert result["light_memory"] == [7, 2]
    assert [data[4:9] for data in writes] == [bytes.fromhex("01001C1402"), bytes.fromhex("01001C1403")]
    assert writes[-1][10:12] == bytes((7, 2))


@pytest.mark.parametrize("taly_action_device", ["TL-A-3-A1312345"], indirect=True)
@pytest.mark.parametrize("operation", ["timer", "save_pressures", "save_pressure_rows"])
async def test_airbag_action_accepts_json_lists(taly_action_device, operation):
    client, scope, call = taly_action_device

    async def reply(_uuid, data, **_kwargs):
        if data[7] == 0x10:
            emit(client, scope + bytes.fromhex("FF140310000123450600820100000000"))
        elif data[7] == 5:
            emit(client, scope + bytes.fromhex("FF14030500010A00011400011E000000"))

    client.write_gatt_char.side_effect = reply
    if operation == "timer":
        result = await call(
            "taly_airbag",
            operation,
            hour=23,
            minute=45,
            end_hour=6,
            end_minute=0,
            weekdays=["0", "0", "6"],
        )
        assert frames(client)[0][4:16] == bytes.fromhex("FF1403100001234506008201")
        assert result["autofit_enabled"] is True
        assert (result["autofit_start"], result["autofit_end"]) == ("23:45", "06:00")
        assert result["autofit_weekdays"] == [0, 6]
    else:
        pressures = [1, 2, 3] if operation == "save_pressures" else [
            {"pressure": 1}, {"pressure": 2}, {"pressure": 3}
        ]
        await call("taly_airbag", "save_pressures", pressures=pressures)
        assert frames(client) == [wire.airbag_pressures(scope, (1, 2, 3))]


@pytest.mark.parametrize("taly_action_device", ["C1-1-B0112345"], indirect=True)
async def test_temperature_switch_uses_stock_start_stop_and_live_feedback(hass, taly_action_device):
    client, scope, _ = taly_action_device
    temperature = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_water_temperature")
    assert temperature is not None
    power = er.async_get(hass).async_get_entity_id(
        "switch", DOMAIN, f"{ADDRESS}_controller_switch_temperature_power"
    )
    assert power is not None
    running = False

    async def write(_uuid, data, **_kwargs):
        nonlocal running
        if data[7] == 0x13:
            running = bool(data[10] & 1)
        if data[7] == 0:
            report = bytearray(scope + RX["temp-info-reply"][4:])
            report[9] = 2 if running else 0
            report[15] = 24 if running else 23
            emit(client, report)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        for enabled in (True, False):
            await hass.services.async_call(
                "switch", "turn_on" if enabled else "turn_off", {"entity_id": power}, blocking=True
            )
            assert hass.states.get(power).state == ("on" if enabled else "off")
            assert hass.states.get(temperature).state == ("24.5" if enabled else "23.5")
    assert frames(client) == [
        wire.temperature(0x13, b"\0\0\1", length=20),
        wire.temperature(0),
        wire.temperature(0x13, b"\0\0\0", length=20),
        wire.temperature(0),
    ]


@pytest.mark.parametrize("taly_action_device", ["TL-W-B0112345"], indirect=True)
async def test_temperature_v1_idle_history_resumes_the_saved_cooling_settings(taly_action_device):
    client, scope, call = taly_action_device

    async def reply(_uuid, data, **_kwargs):
        if data[7] == 0x0A:
            emit(client, scope + bytes.fromhex("FE10000A00000C021C010000"))
        elif data[7] == 5:
            emit(client, scope + bytes.fromhex("FE10000500000C0000000000"))

    client.write_gatt_char.side_effect = reply
    result = await call("taly_temperature", "run")
    assert frames(client) == [
        wire.temperature(0x0A),
        wire.temperature_execution(2, 12, 2),
    ]
    assert (result["state"], result["gear"]) == (2, 12)


@pytest.mark.parametrize("taly_action_device", ["TL-W-B0112345"], indirect=True)
async def test_fault_state_does_not_resume_temperature_on_alarm_disable(taly_action_device):
    client, scope, call = taly_action_device

    async def reply(_uuid, data, **_kwargs):
        if data[7] == 0:
            emit(client, scope + bytes.fromhex("FE14000100120A152D01251705000000"))
        elif data[7] == 3:
            emit(client, scope + bytes.fromhex("FE1000030000000000000000"))

    client.write_gatt_char.side_effect = reply
    result = await call("taly_temperature", "save_alarm", enabled=False)
    assert [data[7] for data in frames(client)] == [0, 3]
    assert result["state"] == 0x12


@pytest.mark.parametrize("taly_action_device", ["TL-W-B0112345"], indirect=True)
@pytest.mark.parametrize(
    "fault_at", ["info", "history", "history_timeout", "disable", "resume_wait", None]
)
async def test_temperature_alarm_disable_uses_latest_state(taly_action_device, fault_at):
    client, scope, call = taly_action_device
    fault = scope + bytes.fromhex("FE14000100100A152D01251705000000")

    async def reply(_uuid, data, **_kwargs):
        match data[7]:
            case 0:
                emit(client, scope + RX["temp-info-reply"][4:])
                if fault_at == "info":
                    emit(client, fault)
            case 0x0A:
                if fault_at != "history_timeout":
                    emit(client, scope + bytes.fromhex("FE10000A00020A011C020000"))
                if fault_at in ("history", "history_timeout"):
                    emit(client, fault)
            case 3:
                emit(client, scope + bytes.fromhex("FE1000030000000000000000"))
                if fault_at == "disable":
                    emit(client, fault)
            case 5:
                if fault_at == "resume_wait":
                    emit(client, fault)
                else:
                    emit(client, scope + bytes.fromhex("FE10000500000A0000000000"))

    client.write_gatt_char.side_effect = reply
    result = await call("taly_temperature", "save_alarm", enabled=False)
    expected = [0, 3] if fault_at == "info" else [0, 0x0A, 3]
    if fault_at in ("resume_wait", None):
        expected.append(5)
    assert [data[7] for data in frames(client)] == expected
    assert result["state"] == (2 if fault_at is None else 0x10)
    assert result["alarm_enabled"] is False


@pytest.mark.parametrize("taly_action_device", ["TL-W-B0112345", "C1-2-B0212345"], indirect=True)
async def test_temperature_refresh_returns_settings_without_writes_to_settings(taly_action_device):
    client, scope, call = taly_action_device
    stereo = scope.startswith(b"\xb0\x21")

    async def reply(_uuid, data, **_kwargs):
        match data[7]:
            case 0:
                emit(client, scope + bytes.fromhex("FE14000000120A152D01251705000000"))
            case 0x0A:
                emit(client, scope + bytes.fromhex("FE10000A00020A011C020000"))
            case 0x10:
                emit(client, scope + RX["temp-slave-10-reply"][4:])
            case 0x11:
                emit(client, scope + RX["temp-schedule-reply"][4:])

    client.write_gatt_char.side_effect = reply
    result = await call("taly_temperature", "refresh")
    assert result["alarm_enabled"] is True
    assert result["subordinate_alarm_enabled"] is False
    assert (result["alarm_hour"], result["alarm_minute"]) == (21, 45)
    assert (result["alarm_mode"], result["alarm_gear"]) == (1, 37)
    if stereo:
        assert [data[7] for data in frames(client)] == [0, 0x10, 0x11]
        assert result["subordinate_gear"] == 2
        assert result["schedule"]["cold"] == 10
    else:
        assert [data[7] for data in frames(client)] == [0, 0x0A]
        assert result["last_execution"]["cold_duration"] == 1


@pytest.mark.parametrize("taly_action_device", ["TL-W-B0112345", "C1-2-B0212345"], indirect=True)
@pytest.mark.parametrize("has_info", [True, False])
async def test_temperature_refresh_requires_current_alarm_info(taly_action_device, has_info):
    client, scope, call = taly_action_device
    stereo = scope.startswith(b"\xb0\x21")
    queries = 0

    async def reply(_uuid, data, **_kwargs):
        nonlocal queries
        match data[7]:
            case 0:
                queries += 1
                emit(client, scope + RX["temp-state-reply"][4:])
                if has_info and queries == 2:
                    emit(client, scope + bytes.fromhex("FE14000000220A071401251705000000"))
                    emit(client, scope + RX["temp-state-reply"][4:])
            case 0x0A:
                emit(client, scope + bytes.fromhex("FE10000A00020A011C020000"))
            case 0x10:
                emit(client, scope + RX["temp-slave-10-reply"][4:])
            case 0x11:
                emit(client, scope + RX["temp-schedule-reply"][4:])

    client.write_gatt_char.side_effect = reply
    if not has_info:
        with pytest.raises(TimeoutError):
            await call("taly_temperature", "refresh")
        assert [data[7] for data in frames(client)] == [0] * 6
        return
    result = await call("taly_temperature", "refresh")
    assert (result["alarm_hour"], result["alarm_minute"]) == (7, 20)
    assert result["alarm_enabled"] is False
    assert result["subordinate_alarm_enabled"] is True
    assert result["state"] == 0x32
    assert [data[7] for data in frames(client)] == ([0, 0, 0x10, 0x11] if stereo else [0, 0, 0x0A])


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
async def test_light_save_rejects_readback_from_another_receiver(taly_action_device):
    client, scope, call = taly_action_device

    async def reply(_uuid, data, **_kwargs):
        if data[4:9] == bytes.fromhex("01001C1402"):
            emit(client, bytes.fromhex("A123456801001C14020007020000000000000000"))

    client.write_gatt_char.side_effect = reply
    with pytest.raises(TimeoutError):
        await call("taly_bed_comfort", "save_light", confirmed=True)
    assert frames(client) == [wire.bed_query(scope, 0x1C, b"\x02")] * 3


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
async def test_light_save_preserves_reported_zero_and_reads_missing_timer(taly_action_device):
    client, scope, call = taly_action_device
    emit(client, scope + bytes.fromhex("05000000230000"))

    async def reply(_uuid, data, **_kwargs):
        if data[8] == 2:
            emit(client, scope + bytes.fromhex("01001C14020007020000000000000000"))
        elif data[8] == 3:
            emit(client, scope + bytes.fromhex("01001C14030000020000000000000000"))

    client.write_gatt_char.side_effect = reply
    result = await call("taly_bed_comfort", "save_light", confirmed=True)
    assert frames(client)[1][10:12] == bytes((0, 2))
    assert result["light_memory"] == [0, 2]


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize(("enabled", "newer_report"), [(True, False), (False, False), (True, True)])
async def test_light_power_survives_memory_reply_and_preserves_newer_report(
    hass, taly_action_device, enabled, newer_report
):
    client, scope, call = taly_action_device
    features = bytearray(RX["features"])
    features[11] = int(not enabled)
    emit(client, features)
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    coordinator = entry_runtime(hass, entry.entry_id)
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is (not enabled)

    async def reply(_uuid, data, **_kwargs):
        if data == wire.bed_move(scope, 0x4A if enabled else 0x4B):
            if newer_report:
                emit(client, features)
        elif data[8] == 2:
            emit(client, scope + bytes.fromhex("01001C14020007020000000000000000"))
        elif data[8] == 3:
            emit(client, scope + b"\x01\x00\x1c\x14\x03\x00" + data[10:12] + bytes(8))

    client.write_gatt_char.side_effect = reply
    expected = not enabled if newer_report else enabled
    power = await call("taly_bed_comfort", "light_power", enabled=enabled)
    assert power["light_on"] is expected
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is expected
    saved = await call("taly_bed_comfort", "save_light", confirmed=True)
    assert saved["light_memory"] == [7, 2]
    assert saved["light_on"] is expected
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is expected


@pytest.mark.parametrize("taly_action_device", ["TL-B-A1234567"], indirect=True)
@pytest.mark.parametrize(("level", "report"), [(9, None), (10, None), (10, 4)])
async def test_light_save_uses_accepted_level_and_prefers_current_report(
    taly_action_device, level, report
):
    client, scope, call = taly_action_device

    async def reply(_uuid, data, **_kwargs):
        if data[4:7] == b"\x05\0\0":
            emit(client, bytes.fromhex("A123456805000003230000"))
            if report is not None:
                emit(client, scope + bytes((5, 0, 0, report, 0x23, 0, 0)))
        elif data[8] == 2:
            emit(client, scope + bytes.fromhex("01001C14020007020000000000000000"))
        elif data[8] == 3:
            emit(client, scope + b"\x01\x00\x1c\x14\x03\x00" + data[10:12] + bytes(8))

    client.write_gatt_char.side_effect = reply
    await call("taly_bed_comfort", "light_level", light_level=level)
    result = await call("taly_bed_comfort", "save_light", confirmed=True)
    applied = level if report is None else report
    assert frames(client) == [
        wire.bed_move(scope, 0x23, wire.bcd(level)),
        wire.bed_query(scope, 0x1C, b"\x02"),
        wire.bed_query(scope, 0x1C, bytes((3, 0, applied, 2))),
    ]
    assert result["light_memory"] == [applied, 2]


@pytest.mark.parametrize("interruption", ["failed", "cancelled", "replaced"])
async def test_light_level_cache_requires_completed_write_on_current_link(interruption):
    controller, coordinator, client = await transport(taly.BEDSTEAD)
    target = controller.target(F.BED)
    await controller.set_light_level(7)

    async def write(*_args, **_kwargs):
        match interruption:
            case "failed":
                raise BleakError("Rejected write")
            case "cancelled":
                coordinator.cancel_command.set()
            case "replaced":
                await controller.async_discover_capabilities()
                await controller.start_notify()

    client.write_gatt_char.side_effect = write
    if interruption == "failed":
        with pytest.raises(BleakError):
            await controller.set_light_level(10)
    elif interruption == "replaced":
        with pytest.raises(BedNotConnectedError):
            await controller.set_light_level(10)
    else:
        await controller.set_light_level(10)
    assert controller.feedback(target).get("light_level") == (
        None if interruption == "replaced" else 7
    )
