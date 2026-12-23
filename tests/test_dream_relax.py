"""Dream Relax 1.0.1 setup, reports and controls on the three beds the app offers."""

from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, services
from custom_components.adjustable_bed.beds.jiecang import accessories, dream_relax
from custom_components.adjustable_bed.beds.jiecang.dream_relax import (
    DreamRelaxController,
    select_receiver,
)
from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedModelMismatchError, BedNotConnectedError
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.jiecang_vectors import DREAM_RELAX, DREAM_RELAX_VECTORS
from tests.test_avanti_motion import make_controller as build
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_duroflex_wave import receiver, wire
from tests.test_hold_lease_service import _timed
from tests.test_neomotion import admit, entity_id, mixed_receiver, service_wire
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_DREAM_RELAX
W = DREAM_RELAX
RELEASE, RELEASE_2 = W["P1.release"], W["P1.release2"]
MIDDLE, NOT_MIDDLE = "f2f2110101137e", "f2f2110100127e"
READY, CLOCK_REQUEST = "f2f20f0100107e", "f2f25000507e"
# Bed, massage and light.
BEDS = [("sydney", False, True), ("vienna", True, True), ("middle_rail", False, False)]
SEQUENCES = {
    key: [(int(at), frame) for at, _, frame in (step.partition(":") for step in expected.split())]
    for key, _, expected in DREAM_RELAX_VECTORS
    if key.startswith("SEQ.") and "init" not in key
}


def vector(model: str, key: str) -> str:
    return W[f"{'P2' if model == 'middle_rail' else 'P1'}.{key}"]


def report(client, channel, payload: str) -> None:
    client.callbacks[channel.handle](channel, bytearray.fromhex(payload))


def bed(key="g1", *, middle_rail=False, light=False, silent=False):
    """A bed that says what it is, then that it is ready, as the app needs."""
    client, write, data, name = receiver(key, replies=())
    name.properties = ["write", "notify"]

    async def answer(_char, frame):
        if silent or data.handle not in client.callbacks:
            return
        if frame.hex() in (W["P1.query_40"], W["P2.query_40"]):
            report(client, data, MIDDLE if middle_rail else NOT_MIDDLE)
        elif frame.hex() == W["P1.query_08"]:
            report(client, data, READY)
            report(client, data, f"f2f2060502000400{'40' if light else '00'}")

    client.emit = answer
    return client, write, data, name


async def make_controller(client, model="vienna"):
    with patch("tests.test_avanti_motion.BED", BED):
        return await build(client, model)


def make_entry(model: str, massage: bool, light: bool) -> MockConfigEntry:
    return MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED, const.CONF_PROTOCOL_VARIANT: model,
            const.CONF_MOTOR_COUNT: 2, const.CONF_MOTOR_PULSE_COUNT: 1,
            const.CONF_HAS_MASSAGE: massage, const.CONF_HAS_LIGHT: light,
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_CONNECTION_MODE: "always",
        },
    )


@pytest.fixture
async def live(request, hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection):
    model, massage, light = getattr(request, "param", BEDS[1])
    client, _, data, _ = bed(middle_rail=model == "middle_rail")
    mock_establish_connection.side_effect = [client]
    entry = make_entry(model, massage, light)
    entry.add_to_hass(hass)
    with patch.object(DreamRelaxController, "_pause", return_value=False):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    try:
        yield client, data, model
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("key", ["g1", "g3"])
def test_the_shared_services_only_suggest_the_app(key, mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "Receiver"
    info.service_uuids = [codec.TRANSPORTS[key].service_uuid]
    result = detect_bed_type_detailed(info)
    assert config_flow._confident_auto_detect(result) == const.BED_TYPE_JIECANG
    assert BED in (result.ambiguous_types or ())


@pytest.mark.parametrize(("model", "massage", "light"), BEDS)
async def test_setup_asks_for_the_bed_and_checks_without_writing(
    hass, enable_custom_integrations, monkeypatch, model, massage, light,
):
    client, *_ = bed("g3")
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


def test_the_last_service_takes_the_commands_and_8812_needs_another_one():
    client, write, data, name = mixed_receiver()
    selected = select_receiver(client, ADDRESS)
    assert (selected.write, selected.data, selected.name) == (write, data, name)

    client, _, _, name = receiver()
    shared, *_ = receiver(status="peilin_only")
    char = shared.services[0].characteristics[0]
    client.services.append(shared.services[0])
    selected = select_receiver(client, ADDRESS)
    assert (selected.write, selected.data, selected.name) == (char, char, name)

    with raises_key("dream_relax_gatt", BedNotConnectedError):
        select_receiver(shared, ADDRESS)
    for status, key in (("wrong_address", "dream_relax_address"), ("bad_notify", "dream_relax_gatt"), ("no_name", "dream_relax_gatt")):
        with raises_key(key, BedNotConnectedError):
            select_receiver(receiver(status=status)[0], ADDRESS)


@pytest.mark.parametrize(("model", "key", "sequence"), [
    ("vienna", "g1", "SEQ.init_P1_ff12"), ("sydney", "g3", "SEQ.init_P1_ff12"), ("middle_rail", "g3", "SEQ.init_P2_fe60"),
])
async def test_startup_queries_end_with_the_clock(monkeypatch, model, key, sequence):
    client, write, data, name = bed(key, middle_rail=model == "middle_rail")
    monkeypatch.setattr(dream_relax.dt_util, "now", lambda: datetime(2026, 12, 23, 7, 5, 9))
    clock_frame = {key: frame for key, _, frame in DREAM_RELAX_VECTORS}["P1.clock_a"]
    _, controller = await make_controller(client, model)
    with virtual_clock() as clock:
        start = clock.time()
        await admit(controller)
    expected = next(expected for key, _, expected in DREAM_RELAX_VECTORS if key == sequence)
    steps = [step for step in expected.replace("fe63 = 0100", "").split() if "cccd" not in step]
    # The app subscribes 1000 ms after service discovery and counts from there.
    assert wire(client, start) == [
        (1000 + int(at), clock_frame if frame == "clock" else frame)
        for at, _, frame in (step.partition(":") for step in steps)
    ]
    assert all(char is write and response is (key == "g3") for _, char, _, response in client.writes)
    assert [(round((at - start) * 1000), uuid) for at, uuid in client.notifications] == [
        (1000, data.uuid), *([(4000, name.uuid)] if key == "g3" else []),
    ]


@pytest.mark.parametrize(("model", "reports", "error"), [
    # Sydney and Vienna refuse a Middle Rail at once, even one that is already ready.
    ("sydney", (MIDDLE,), "dream_relax_is_middle_rail"),
    ("vienna", (READY, MIDDLE), "dream_relax_is_middle_rail"),
    # A Middle Rail has to say so before it is ready.
    ("middle_rail", (READY,), "dream_relax_not_middle_rail"),
    ("middle_rail", (NOT_MIDDLE, READY), "dream_relax_not_middle_rail"),
    ("middle_rail", (READY, MIDDLE), "dream_relax_not_middle_rail"),
    ("middle_rail", (MIDDLE, NOT_MIDDLE, READY), "dream_relax_not_middle_rail"),
    ("middle_rail", (MIDDLE, READY, NOT_MIDDLE), "dream_relax_not_middle_rail"),
])
async def test_the_wrong_bed_is_refused_before_any_control(model, reports, error):
    client, _, data, _ = bed(silent=True)
    _, controller = await make_controller(client, model)

    async def answer(_char, frame):
        if frame.hex() == W["P1.query_08"]:
            for payload in reports:
                report(client, data, payload)

    client.emit = answer
    with virtual_clock():
        with raises_key(error, BedModelMismatchError):
            await admit(controller)
        client.writes.clear()
        for command in (controller.move_back_up, controller.preset_flat, lambda: controller.program_memory_confirmed(1)):
            with pytest.raises(BedNotConnectedError):
                await command()
    assert not controller.supports_motor_control
    assert not client.writes


@pytest.mark.parametrize(("model", "reports"), [("sydney", (READY,)), ("middle_rail", (MIDDLE, READY))])
async def test_the_right_bed_is_accepted(model, reports):
    client, _, data, _ = bed(silent=True)
    _, controller = await make_controller(client, model)

    async def answer(_char, frame):
        if frame.hex() == W["P1.query_08"]:
            for payload in reports:
                report(client, data, payload)

    client.emit = answer
    with virtual_clock():
        await admit(controller)
    assert controller.supports_motor_control


async def test_a_late_mismatch_ends_the_movement_and_releases_it():
    client, _, data, _ = bed()
    _, controller = await make_controller(client)
    with virtual_clock() as clock:
        await admit(controller)
        client.writes.clear()
        start = clock.time()
        asyncio.get_running_loop().call_later(0.25, report, client, data, MIDDLE)
        await controller.hold_control("flat", 2000)
        # The next refresh is refused, and the release follows from there.
        assert wire(client, start) == [(0, W["P1.flat"]), (200, W["P1.flat"]), (500, RELEASE)]
        with raises_key("dream_relax_is_middle_rail", BedModelMismatchError):
            await controller.move_back_up()


@pytest.mark.parametrize("ready_after", [4.5, None])
async def test_the_startup_clock_does_not_wait_for_a_slow_or_silent_bed(ready_after):
    client, _, data, _ = bed(silent=True)
    _, controller = await make_controller(client)
    with virtual_clock() as clock:
        start = clock.time()
        if ready_after is None:
            with raises_key("dream_relax_ready_report", BedNotConnectedError):
                await admit(controller)
        else:
            asyncio.get_running_loop().call_later(ready_after, report, client, data, READY)
            await admit(controller)
    assert controller.supports_motor_control is (ready_after is not None)
    clocks = [at for at, frame in wire(client, start) if frame.startswith("f1f15007")]
    assert clocks == [4000, 4100]


async def test_the_wrong_choice_is_named_on_the_entry_without_retrying(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
):
    client, *_ = bed(middle_rail=True)
    mock_establish_connection.side_effect = [client]
    entry = make_entry("sydney", False, True)
    entry.add_to_hass(hass)
    with patch.object(DreamRelaxController, "_pause", return_value=False):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert "says it is a Middle Rail. Open Reconfigure and choose Middle Rail. " in (entry.reason or "")
    assert mock_establish_connection.call_count == 1
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("live", BEDS, indirect=True, ids=[model for model, *_ in BEDS])
async def test_every_bed_reaches_exactly_its_controls(hass, live):
    client, _, model = live
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    massage, light = entry.data[const.CONF_HAS_MASSAGE], entry.data[const.CONF_HAS_LIGHT]
    entities = er.async_get(hass).entities.values()
    assert {e.unique_id.removeprefix(f"{ADDRESS}_") for e in entities if e.domain == "cover"} == {"back", "legs"}

    for key, name in (("back", "back"), ("legs", "leg")):
        for action, direction in (("open_cover", "up"), ("close_cover", "down")):
            assert await service_wire(hass, client, "cover", action, {"entity_id": entity_id(hass, "cover", key)}) == [
                (0, vector(model, f"{name}_{direction}")), (100, RELEASE),
            ]
    # Flat and the memories only move while held, so one press holds for five seconds.
    for key, name in (("preset_flat", "flat"), ("preset_memory_1", "mem1"), ("preset_memory_2", "mem2")):
        assert await service_wire(hass, client, "button", "press", {"entity_id": entity_id(hass, "button", key)}) == [
            *((at, vector(model, name)) for at in range(0, 5000, 200)), (5100, RELEASE),
        ]
    keys = {e.unique_id.removeprefix(f"{ADDRESS}_") for e in entities}
    assert not keys & {"preset_zero_g", "preset_anti_snore", "preset_yoga", "preset_memory_3"}
    assert {key for key in keys if "massage" in key} == ({
        "massage_head_intensity", "massage_foot_intensity", "massage_mode_step", "massage_all_off",
    } if massage else set())
    assert any(e.domain == "light" for e in entities) is light
    if light:
        toggle = {"entity_id": entity_id(hass, "light", "under_bed_lights")}
        assert await service_wire(hass, client, "light", "toggle", toggle) == SEQUENCES["SEQ.light"]
        assert hass.states.get(toggle["entity_id"]).state == "on"
    if massage:
        for zone, name in (("head", "back"), ("foot", "leg")):
            number = {"entity_id": entity_id(hass, "number", f"massage_{zone}_intensity")}
            for level, wire_level in enumerate((0, 2, 3, 4)):
                assert await service_wire(hass, client, "number", "set_value", {**number, "value": level}) == [
                    (0, W[f"P1.massage_{name}_{wire_level}"]),
                ]
        assert await service_wire(hass, client, "button", "press", {
            "entity_id": entity_id(hass, "button", "massage_all_off"),
        }) == [(0, W["P1.massage_stop"])]
        assert await service_wire(hass, client, "button", "press", {
            "entity_id": entity_id(hass, "button", "massage_mode_step"),
        }) == SEQUENCES["SEQ.massage_mode"]


@pytest.mark.parametrize("live", BEDS, indirect=True, ids=[model for model, *_ in BEDS])
async def test_saving_and_resetting_need_confirmation(hass, live):
    client, _, model = live
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    controller = entry_runtime(hass, entry.entry_id).controller
    device = {"device_id": er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id}
    assert controller.memory_programming_requires_confirmation
    client.writes.clear()
    for slot in (1, 2):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(const.DOMAIN, "save_preset", {**device, "preset": slot}, blocking=True)
        with raises_key("button_confirmation_required"):
            await controller.program_memory(slot)
    reset = next(spec for spec in controller.controller_button_specs if spec.key == "dream_relax_factory_reset")
    assert reset.enforce_confirmation and not reset.entity_registry_enabled_default
    with raises_key("button_confirmation_required"):
        await reset.press_fn(controller)
    assert not client.writes

    for slot in (1, 2):
        assert await service_wire(hass, client, const.DOMAIN, "save_preset", {
            **device, "preset": slot, "confirmed": True,
        }) == [(at, vector(model, f"mem{slot}_save")) for at in (0, 30, 60)]
    client.writes.clear()
    assert reset.confirmed_press_fn is not None
    await reset.confirmed_press_fn(controller)
    assert [frame for _, _, frame, _ in client.writes] == [W["P1.reset"]]


@pytest.mark.parametrize(("live", "control", "sequence"), [
    (BEDS[1], "memory_1", "SEQ.memory_hold"), (BEDS[2], "flat", "SEQ.flat_hold_middle"),
], indirect=["live"])
async def test_hold_control_repeats_the_app_frames(hass, live, control, sequence):
    client, *_ = live
    device = er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id
    held = next(inputs["held_ms"] for key, inputs, _ in DREAM_RELAX_VECTORS if key == sequence)
    assert await service_wire(hass, client, const.DOMAIN, "hold_control", {
        "device_id": device, "control": control, "duration": held / 1000,
    }) == SEQUENCES[sequence]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(const.DOMAIN, "hold_control", {
            "device_id": device, "control": "zero_g", "duration": held / 1000,
        }, blocking=True)


@pytest.mark.parametrize("cancelled", [False, True])
async def test_letting_go_and_a_cancelled_touch_both_release(hass, live, monkeypatch, cancelled):
    client, *_ = live
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    co = entry_runtime(hass, entry.entry_id)
    monkeypatch.setattr(services, "_resolve_sided_targets", lambda *_args, **_kwargs: ([(co, "both")], []))
    client.writes.clear()
    with virtual_clock() as clock:
        task = asyncio.create_task(_timed(hass, generation=1, duration_ms=5000))
        while not client.writes:
            await asyncio.sleep(0.01)
        start = client.writes[0][0]
        await asyncio.sleep(start + 0.25 - clock.time())
        await hass.services.async_call(const.DOMAIN, "stop_all", {
            "device_id": ["bed"], "hold_owner": "card", "hold_generation": 1, "hold_cancelled": cancelled,
        }, blocking=True)
        await task
        await asyncio.sleep(1)
    up = W["P1.back_up"]
    # The app adds one frame as the finger lifts, and never releases a cancelled touch.
    last = [] if cancelled else [(250, up)]
    assert wire(client, start) == [(0, up), (100, up), (200, up), *last, (350, RELEASE)]


async def test_a_stop_during_massage_mode_releases_at_once():
    client, *_ = bed()
    co, controller = await make_controller(client)
    with virtual_clock() as clock:
        await admit(controller)
        client.writes.clear()
        start = clock.time()
        asyncio.get_running_loop().call_later(0.2, co.cancel_command.set)
        await controller.massage_mode_step()
    assert wire(client, start) == [(0, W["P1.massage_mode"]), (200, RELEASE_2), (300, RELEASE)]


async def test_reports_reach_the_entities(hass, live):
    client, data, _ = live

    def state(domain, key):
        return hass.states.get(entity_id(hass, domain, key)).state

    assert state("light", "under_bed_lights") == "off"
    assert [float(state("number", f"massage_{zone}_intensity")) for zone in ("head", "foot")] == [1, 3]
    by_id = {key: str(inputs["bytes"]) for key, inputs, _ in DREAM_RELAX_VECTORS if key.startswith("PARSE.")}
    report(client, data, by_id["PARSE.state_06"])
    await hass.async_block_till_done()
    assert state("light", "under_bed_lights") == "on"
    assert [float(state("number", f"massage_{zone}_intensity")) for zone in ("head", "foot")] == [2, 3]
    # 05 carries the light alone. The app ignores massage level 1.
    report(client, data, by_id["PARSE.state_05"])
    report(client, data, "f2f206050100010000")
    await hass.async_block_till_done()
    assert state("light", "under_bed_lights") == "off"
    assert [float(state("number", f"massage_{zone}_intensity")) for zone in ("head", "foot")] == [2, 3]


async def test_light_on_and_off_ask_for_an_unknown_state_first():
    client, _, data, _ = bed(silent=True)
    co, controller = await make_controller(client)

    async def answer(_char, frame):
        if frame.hex() == W["P1.query_08"]:
            report(client, data, READY)
            if controller.supports_motor_control:
                report(client, data, "f2f205050000000040")

    client.emit = answer
    with virtual_clock():
        await admit(controller)
        client.writes.clear()
        await controller.lights_on()
        assert [frame for _, _, frame, _ in client.writes] == [W["P1.query_08"]]
        client.writes.clear()
        await controller.lights_off()
        assert [frame for _, _, frame, _ in client.writes] == [frame for _, frame in SEQUENCES["SEQ.light"]]
        assert co.controller_state["under_bed_lights_on"] is False
        # Without an answer, on and off refuse to guess; the toggle still works.
        client.emit = None
        controller._session.light = None
        client.writes.clear()
        with raises_key("neomotion_light_state"):
            await controller.lights_on()
        assert [frame for _, _, frame, _ in client.writes] == [W["P1.query_08"]]
        await controller.lights_toggle()
        assert co.controller_state["under_bed_lights_on"] is None


async def test_a_lost_release_keeps_the_reported_light_state():
    client, _, data, _ = bed()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)

        async def lit_then_lost(_char, frame):
            if frame.hex() == W["P1.light"]:
                report(client, data, "f2f205050000000040")
            else:
                raise BleakError("release failed")

        client.emit = lit_then_lost
        with pytest.raises(BleakError):
            await controller.lights_toggle()
    assert co.controller_state["under_bed_lights_on"] is True


async def test_a_light_report_right_after_the_toggle_write_wins():
    client, _, data, _ = bed()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)

        async def still_off(_char, frame):
            if frame.hex() == W["P1.light"]:
                await asyncio.sleep(0.01)
                # Lands once the write is done, before the toggle publishes its result.
                asyncio.get_running_loop().call_soon(report, client, data, "f2f205050000000000")

        client.emit = still_off
        await controller.lights_toggle()
    assert co.controller_state["under_bed_lights_on"] is False


async def test_a_light_report_during_the_toggle_write_wins():
    client, _, data, _ = bed()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)

        async def still_off(_char, frame):
            if frame.hex() == W["P1.light"]:
                report(client, data, "f2f205050000000000")

        client.emit = still_off
        await controller.lights_toggle()
        assert co.controller_state["under_bed_lights_on"] is False
        client.writes.clear()
        await controller.lights_off()
    assert not client.writes


async def test_reports_on_the_name_channel_are_read():
    client, _, _, name = bed("g3")
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)
        report(client, name, "f2f205050000000040")
    assert co.controller_state["under_bed_lights_on"] is True


async def test_each_clock_request_is_answered(hass, live, monkeypatch):
    client, data, _ = live
    client.writes.clear()
    monkeypatch.setattr(accessories.dt_util, "now", lambda: datetime(2028, 10, 29, 23, 59, 58))
    clock_b = {key: frame for key, _, frame in DREAM_RELAX_VECTORS}["P1.clock_b"]
    for _ in range(2):
        report(client, data, CLOCK_REQUEST)
        await hass.async_block_till_done()
    assert [frame for _, _, frame, _ in client.writes] == [clock_b, clock_b]
    device = er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id
    assert [frame for _, frame in await service_wire(hass, client, const.DOMAIN, "sync_clock", {"device_id": device})] == [clock_b]


@pytest.mark.parametrize("key", ["g1", "g3"])
async def test_rename_is_one_write_in_the_form_of_the_service(key):
    client, _, _, name = bed(key)
    _, controller = await make_controller(client)
    expected = {key: frame for key, _, frame in DREAM_RELAX_VECTORS}
    with virtual_clock():
        await admit(controller)
        client.writes.clear()
        await controller.rename_device("Bed1")
        assert [(char, frame) for _, char, frame, _ in client.writes] == [
            (name, expected["P1.rename_ff12" if key == "g1" else "P1.rename_fe60"]),
        ]
        # Unlike Dream Motion 2, this app sends every length on FE60.
        await controller.rename_device("Bedroom1234")
        for bad in ("", "My bed", "x" * 21):
            with raises_key("neomotion_name"):
                await controller.rename_device(bad)
    assert controller._format_command_trace_payload(b"Bed1")["redacted"]
