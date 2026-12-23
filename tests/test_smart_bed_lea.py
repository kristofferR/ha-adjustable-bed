"""Smart Bed LEA 1.2 and Smart Bed 1.2 setup, status and controls. The app has no stop frame."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, services
from custom_components.adjustable_bed.beds.jiecang.lea import LeaController, select_receiver
from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.jiecang_vectors import LEA_VECTORS
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_duroflex_wave import receiver, wire
from tests.test_hold_lease_service import _timed
from tests.test_neomotion import admit, entity_id, mixed_receiver, service_wire
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_SMART_BED_LEA
W = LEA_VECTORS
TOUCH_UP = W["status_query"]
STATUS = "f2f20105010002000000007e"
# Bed type, massage page and light button.
MODELS = [
    ("ecstasy", True, True), ("opulence", True, False),
    ("base", False, False), ("base_massage", True, False), ("base_massage_lamp", True, True),
]


def report(client, channel, payload: str) -> None:
    client.callbacks[channel.handle](channel, bytearray.fromhex(payload))


def lea_receiver(status: str = "qualified"):
    """An FF12 receiver whose actuator query is answered, as the app needs before it opens."""
    client, write, data, name = receiver(status=status, replies=())
    name.properties = ["read", "write"]

    async def answer(_char, frame):
        if frame.hex() == W["actuator_status_query"] and data.handle in client.callbacks:
            report(client, data, STATUS)

    client.emit = answer
    return client, write, data, name


@pytest.fixture
async def live(request, hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection):
    model, massage, light = getattr(request, "param", MODELS[0])
    client, _, data, _ = lea_receiver()
    mock_establish_connection.side_effect = [client]
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED, const.CONF_PROTOCOL_VARIANT: model,
            const.CONF_MOTOR_COUNT: 2, const.CONF_MOTOR_PULSE_COUNT: 1, const.CONF_HAS_MASSAGE: massage,
            const.CONF_HAS_LIGHT: light,
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    with patch.object(LeaController, "_pause", return_value=False):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    client.emit = None
    try:
        yield client, data
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("key", "offered"), [("g1", True), ("g3", False)])
def test_only_the_ff12_service_offers_the_app(key, offered, mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "Receiver"
    info.service_uuids = [codec.TRANSPORTS[key].service_uuid]
    result = detect_bed_type_detailed(info)
    assert config_flow._confident_auto_detect(result) == const.BED_TYPE_JIECANG
    assert (BED in (result.ambiguous_types or ())) is offered


@pytest.mark.parametrize(("model", "massage", "light"), MODELS)
async def test_setup_asks_for_the_bed_type_and_checks_without_writing(
    hass, enable_custom_integrations, monkeypatch, model, massage, light,
):
    client, *_ = lea_receiver()
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(return_value=client))
    result = await _typed(hass, BED)
    assert result["step_id"] == "profile_questions"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {const.CONF_PROTOCOL_VARIANT: model})
    result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert (data[const.CONF_MOTOR_COUNT], data[const.CONF_HAS_MASSAGE], data[const.CONF_HAS_LIGHT]) == (2, massage, light)
    client.start_notify.assert_not_called()
    client.write_gatt_char.assert_not_called()


def test_other_services_are_ignored_and_a_bad_receiver_is_refused():
    client, *_ = mixed_receiver()
    assert select_receiver(client, ADDRESS).write.uuid == codec.TRANSPORTS["g1"].write_uuid
    for status, key in (("wrong_address", "lea_address"), ("bad_notify", "lea_gatt"), ("no_name", "lea_gatt")):
        with raises_key(key, BedNotConnectedError):
            select_receiver(lea_receiver(status)[0], ADDRESS)
    with raises_key("lea_gatt", BedNotConnectedError):
        select_receiver(receiver("g3")[0], ADDRESS)


async def make_controller(client, model="ecstasy"):
    from tests.test_avanti_motion import make_controller as build

    with patch("tests.test_avanti_motion.BED", BED):
        return await build(client, model)


@pytest.mark.parametrize(("model", "massage"), [("ecstasy", True), ("base", False)])
async def test_startup_queries_then_the_massage_page(model, massage):
    client, write, *_ = lea_receiver()
    _, controller = await make_controller(client, model)
    with virtual_clock() as clock:
        start = clock.time()
        await admit(controller)
    actuators, strength, timer = (
        W[key] for key in ("actuator_status_query", "massage_strength_query", "massage_timer_query")
    )
    page = [
        (200, actuators), (200, actuators), (250, strength), (350, strength), (450, strength),
        (500, timer), (700, timer),
    ]
    assert wire(client, start) == [
        (0, actuators), (100, actuators), (200, actuators), *(page if massage else ()),
    ]
    # The app keeps Android's default write type for the characteristic.
    assert all(char is write and not response for _, char, _, response in client.writes)
    assert controller.supports_motor_control


async def test_a_silent_bed_is_refused_after_the_app_timeout():
    client, *_ = receiver(replies=())
    _, controller = await make_controller(client)
    with virtual_clock() as clock:
        start = clock.time()
        with raises_key("lea_status_report", BedNotConnectedError):
            await admit(controller)
        assert round(clock.time() - start) == 8
        with raises_key("lea_status_report", BedNotConnectedError):
            await controller.move_back_up()


@pytest.mark.parametrize("live", MODELS, indirect=True, ids=[model for model, *_ in MODELS])
async def test_every_control_sends_the_app_frames(hass, live):
    client, _ = live
    data = hass.config_entries.async_entries(const.DOMAIN)[0].data
    massage_fitted, light_fitted = data[const.CONF_HAS_MASSAGE], data[const.CONF_HAS_LIGHT]

    async def press(key):
        return await service_wire(hass, client, "button", "press", {"entity_id": entity_id(hass, "button", key)})

    for key, vector in (("back", "back"), ("legs", "foot"), ("both", "back_and_foot")):
        target = {"entity_id": entity_id(hass, "cover", key)}
        for action, direction in (("open_cover", "up"), ("close_cover", "down")):
            assert await service_wire(hass, client, "cover", action, target) == [
                (0, W[f"{vector}_{direction}"]), (200, TOUCH_UP),
            ]
    for key, vector in (
        ("preset_flat", "flat"), ("preset_zero_g", "zero_gravity"), ("preset_anti_snore", "anti_snore"),
        ("preset_memory_1", "recall_memory_a"), ("preset_memory_2", "recall_memory_b"),
        ("preset_memory_3", "recall_memory_c"),
    ):
        assert await press(key) == [(0, TOUCH_UP), (0, W[vector])]
    if massage_fitted:
        for key, vector in (
            ("lea_massage_start", "massage_start"), ("massage_all_off", "massage_stop"),
            ("massage_mode_step", "massage_mode_step"),
        ):
            assert await press(key) == [(0, W[vector])]
        assert await press("lea_massage_timer") == [(0, W["massage_timer_step"]), (100, W["massage_timer_query"])]
        for zone in ("head", "foot"):
            target = {"entity_id": entity_id(hass, "number", f"massage_{zone}_intensity")}
            assert hass.states.get(target["entity_id"]).attributes["max"] == 7
            for level in range(8):
                assert await service_wire(hass, client, "number", "set_value", {**target, "value": level}) == [
                    (0, W[f"{zone}_massage_strength_{level}"]),
                ]
    device = {"device_id": er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id}
    for slot, memory in enumerate("abc", 1):
        assert await service_wire(hass, client, const.DOMAIN, "save_preset", {
            **device, "preset": slot, "confirmed": True,
        }) == [(0, W[f"save_memory_{memory}"]), (0, TOUCH_UP)]

    entries = er.async_get(hass).entities.values()
    assert any(entry.domain == "light" for entry in entries) is light_fitted
    assert any("massage" in entry.unique_id for entry in entries) is massage_fitted


@pytest.mark.parametrize("live", [MODELS[2]], indirect=True, ids=["base"])
async def test_a_base_bed_shows_positions_and_refuses_massage(hass, live):
    client, data = live
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    co = entry_runtime(hass, entry.entry_id)
    for payload in ("f2f20105040003000800007e", "f2f20205030000000800007e", "f2f20405020003000800007e"):
        report(client, data, payload)
    await hass.async_block_till_done()
    steps = [hass.states.get(entity_id(hass, "sensor", key)).state for key in ("lea_back_step", "lea_legs_step")]
    assert steps == ["4", "3"]
    assert not [key for key in co.controller_state if "massage" in key or "light" in key]
    client.writes.clear()
    for command in (
        co.controller.massage_off, co.controller.massage_mode_step,
        lambda: co.controller.set_massage_intensity("head", 3),
    ):
        with pytest.raises(ServiceValidationError):
            await command()
    assert not client.writes


@pytest.mark.parametrize("pushes", [True, False])
@pytest.mark.parametrize("reply_after", [0, 0.03])
async def test_a_repeated_light_command_never_flips_it_back(pushes, reply_after):
    """The touch-up before a toggle is a status query, so its reply still carries the old state."""
    client, _, data, _ = lea_receiver()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)
        lit = False

        async def bed(_char, frame):
            nonlocal lit
            toggled = frame.hex() == W["light_toggle"]
            lit ^= toggled
            if frame.hex() in (TOUCH_UP, W["actuator_status_query"]) or (toggled and pushes):
                state = "f2f201050100010008107e" if lit else "f2f201050100010000087e"
                asyncio.get_running_loop().call_later(reply_after, report, client, data, state)

        client.emit = bed

        async def sent(command):
            client.writes.clear()
            await command()
            return [frame for _, _, frame, _ in client.writes]

        query, toggle = W["actuator_status_query"], [TOUCH_UP, W["light_toggle"]]
        for command, on in ((controller.lights_on, True), (controller.lights_off, False)):
            assert await sent(command) == [query, *toggle]
            assert await sent(command) == []  # At once, while the old reply may still be on its way.
            await asyncio.sleep(0.5)
            assert (lit, co.controller_state["under_bed_lights_on"]) == (on, on)
            await asyncio.sleep(1)
            assert await sent(command) == [query]
            assert (lit, co.controller_state["under_bed_lights_on"]) == (on, on)


async def test_a_failed_toggle_write_asks_for_the_state_before_trying_again():
    client, _, data, _ = lea_receiver()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)
        lit = False

        async def bed(_char, frame):
            nonlocal lit
            if frame.hex() == W["light_toggle"]:
                lit = not lit
                raise BleakError("The bed got the toggle, but the write failed")
            # The reply to the touch-up still carries the old state when the retry asks.
            state = "f2f201050100010008107e" if lit else "f2f201050100010000087e"
            delay = 0.03 if frame.hex() == TOUCH_UP else 0.06
            asyncio.get_running_loop().call_later(delay, report, client, data, state)

        client.emit = bed
        with pytest.raises(BleakError):
            await controller.lights_on()
        assert co.controller_state["under_bed_lights_on"] is None
        client.writes.clear()
        await controller.lights_on()
        assert co.controller_state["under_bed_lights_on"] is True
    assert lit
    assert [frame for _, _, frame, _ in client.writes] == [W["actuator_status_query"]]


async def test_a_light_command_without_a_status_reply_sends_no_toggle(hass, live):
    client, _ = live
    client.writes.clear()
    with raises_key("neomotion_light_state"), virtual_clock():
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": entity_id(hass, "light", "under_bed_lights")}, blocking=True,
        )
    assert [frame for _, _, frame, _ in client.writes] == [W["actuator_status_query"]]


async def test_nothing_claims_to_stop_the_bed(hass, live, monkeypatch):
    client, _ = live
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_stop_all") is None
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    co = entry_runtime(hass, entry.entry_id)
    monkeypatch.setattr(services, "_resolve_sided_targets", lambda *_args, **_kwargs: ([(co, "both")], []))
    # An explicit stop with nothing held writes nothing.
    client.writes.clear()
    await hass.services.async_call("cover", "stop_cover", {"entity_id": entity_id(hass, "cover", "back")}, blocking=True)
    assert not client.writes
    # Letting go ends the refresh and writes the status query once.
    with virtual_clock() as clock:
        task = asyncio.create_task(_timed(hass, generation=1, duration_ms=5000))
        while not client.writes:
            await asyncio.sleep(0.01)
        start = client.writes[0][0]
        await asyncio.sleep(start + 0.45 - clock.time())
        await hass.services.async_call(const.DOMAIN, "stop_all", {
            "device_id": ["bed"], "hold_owner": "card", "hold_generation": 1, "hold_cancelled": False,
        }, blocking=True)
        await task
        await asyncio.sleep(1)
    up = W["back_up"]
    assert wire(client, start) == [(0, up), (200, up), (400, up), (450, TOUCH_UP)]


async def test_stopping_while_the_light_state_is_asked_sends_no_toggle():
    client, *_ = lea_receiver()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)
        client.writes.clear()

        async def stop(_char, _frame):
            co.cancel_command.set()

        client.emit = stop
        await controller.lights_on()
    assert [frame for _, _, frame, _ in client.writes] == [W["actuator_status_query"]]


async def test_status_reports_reach_their_entities(hass, live):
    client, data = live

    def state(domain, key):
        return hass.states.get(entity_id(hass, domain, key)).state

    report(client, data, "f2f20105040003000800007e")
    report(client, data, "f2f20205030000000800007e")
    report(client, data, "f2f204050a0003000800007e")
    await hass.async_block_till_done()
    assert [state("sensor", key) for key in ("lea_back_step", "lea_legs_step", "lea_massage_timer")] == ["4", "3", "30"]
    assert [float(state("number", f"massage_{zone}_intensity")) for zone in ("head", "foot")] == [7, 3]
    assert state("light", "under_bed_lights") == "on"

    # Unknown steps, strengths and short values leave every reading alone.
    report(client, data, "f2f20105000005000800007e")
    report(client, data, "f2f204050b0008000800007e")
    report(client, data, "f2f2010501000200077e")
    await hass.async_block_till_done()
    assert [state("sensor", key) for key in ("lea_back_step", "lea_legs_step")] == ["4", "3"]
    assert [float(state("number", f"massage_{zone}_intensity")) for zone in ("head", "foot")] == [7, 3]
    assert state("light", "under_bed_lights") == "on"


async def test_a_late_strength_report_does_not_undo_a_new_level():
    client, _, data, _ = lea_receiver()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)

        async def old_level(_char, _frame):
            report(client, data, "f2f20405020002000000007e")

        client.emit = old_level
        await controller.set_massage_intensity("head", 5)
        report(client, data, "f2f20405020002000000007e")
        levels = [co.controller_state[key] for key in ("massage_head_intensity", "massage_foot_intensity")]
        await asyncio.sleep(1)
        report(client, data, "f2f20405020002000000007e")
        settled = co.controller_state["massage_head_intensity"]
    assert levels == [5, 2]
    assert settled == 2


async def test_rename_is_one_bare_write_on_the_name_characteristic():
    client, _, _, name = lea_receiver()
    _, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)
        client.writes.clear()
        await controller.rename_device("My_Bed.1")
        with raises_key("lea_name"):
            await controller.rename_device("My bed")
        with raises_key("lea_name"):
            await controller.rename_device("x" * 29)
    assert [(char, frame) for _, char, frame, _ in client.writes] == [(name, "4d795f4265642e31")]
    assert controller._format_command_trace_payload(b"My_Bed.1")["redacted"]
