"""AHB MyBed: the Keeson base and the separate two-sided mattress pump."""

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.binary_sensor import AdjustableBedControllerStateBinarySensor
from custom_components.adjustable_bed.codec import ahb_mybed as wire
from custom_components.adjustable_bed.codec import keeson
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles import ahb_mybed as app
from custom_components.adjustable_bed.profiles import keeson as keeson_profiles
from custom_components.adjustable_bed.sensor import (
    MASSAGE_SENSOR_DESCRIPTIONS,
    AdjustableBedControllerStateSensor,
    AdjustableBedMassageSensor,
)
from scripts import wire_contract, wire_store
from scripts.wire_snapshot import FakeServices
from tests.ahb_mybed_vectors import (
    BASE,
    BASE_STATUS,
    BASE_STOP,
    BASE_UNSENT,
    PUMP_FIRMNESS,
    PUMP_STOP,
    PUMP_UNSENT,
)
from tests.entity_sends import _Runtime, layouts
from tests.hold_lease_wire import virtual_clock
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_okin_family_flow import ADDRESS, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

FFB0 = "0000ffb0-0000-1000-8000-00805f9b34fb"
FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
SIDES = ("left", "right")


@pytest.mark.parametrize(
    ("name", "services", "found"),
    [
        ("base-i4.00000301", [FFB0], "ahb_mybed"),
        ("My BASE-I4", [FFB0.upper()], "ahb_mybed"),
        ("base-i4.00000301", [FFE5], None),
        ("base-i5.00000301", [FFB0], None),
        ("2618", [FFE0], "ahb_mybed_pump"),
        ("AHB2618", [FFE0], "ahb_mybed_pump"),
        ("2618", [FFB0], None),
        ("2816", [FFE0], None),
    ],
)
def test_only_a_new_device_with_both_signals_is_offered_the_app(name, services, found):
    info = _make_service_info(name, service_uuids=services)

    def offered(result):
        return {result.bed_type, *(result.ambiguous_types or ())} & {"ahb_mybed", "ahb_mybed_pump"}

    assert offered(detect_new_bed(info)) == ({found} if found else set())
    # A bed already set up with another app is not asked to change.
    assert not offered(detect_bed_type_detailed(info))


def test_the_usual_keeson_suggestion_stays_first():
    result = detect_new_bed(_make_service_info("base-i4.00000301", service_uuids=[FFB0]))
    assert result.bed_type == const.BED_TYPE_KEESON and result.confidence == 0.9


@pytest.mark.parametrize("bed_type", ["ahb_mybed", "ahb_mybed_pump"])
async def test_setup_by_app_name(hass, enable_custom_integrations, bed_type):
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices(layouts()[bed_type]),
        write_gatt_char=AsyncMock(),
        read_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        disconnect=AsyncMock(side_effect=lambda: setattr(client, "is_connected", False)),
    )
    label = "adjustable base" if bed_type == "ahb_mybed" else "mattress pump"
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, client)
        flow = (await manager.async_init(const.DOMAIN, context={"source": "user"}))["flow_id"]
        await manager.async_configure(flow, {CONF_ADDRESS: "select_by_app"})
        await manager.async_configure(flow, {const.CONF_BED_TYPE: f"AHB MyBed app ({label})"})
        result = await manager.async_configure(flow, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "finish_settings"
        result = await finish_check(hass, await manager.async_configure(flow, {CONF_NAME: "Bed"}))
        assert result["step_id"] == "verify_connection"
        client.write_gatt_char.assert_not_awaited()
        saved = await manager.async_configure(flow, {})
    assert saved["type"] == FlowResultType.CREATE_ENTRY
    data = saved["data"]
    assert data[const.CONF_BED_TYPE] == bed_type
    assert data[const.CONF_HAS_MASSAGE] is (bed_type == "ahb_mybed")
    if bed_type == "ahb_mybed":
        assert (data[const.CONF_MOTOR_COUNT], data[const.CONF_MOTOR_PULSE_DELAY_MS]) == (2, 200)


async def test_discovery_names_the_app_for_each_device(hass, enable_custom_integrations):
    manager = hass.config_entries.flow

    async def discover(name, service, address):
        info = _make_service_info(name, address, [service])
        return await manager.async_init(const.DOMAIN, context={"source": "bluetooth"}, data=info)

    def offered(result, field="choice"):
        selector = result["data_schema"].schema[field]
        return [option["value"] for option in selector.config["options"]]

    # Every base-i4 bed gets the Keeson question, which lists the app.
    result = await discover("base-i4.00000301", FFB0, ADDRESS)
    assert result["step_id"] == "keeson_family"
    result = await manager.async_configure(result["flow_id"], {"choice": "purple_base_json"})
    assert "ahb_mybed" in offered(result)
    result = await manager.async_configure(result["flow_id"], {"choice": "ahb_mybed"})
    assert result["step_id"] == "finish_settings"

    result = await discover("2618", FFE0, "AA:BB:CC:DD:EE:02")
    assert result["step_id"] == "bluetooth_disambiguate"
    assert "ahb_mybed_pump" in offered(result, "bed_type_choice")
    result = await manager.async_configure(
        result["flow_id"], {"bed_type_choice": "ahb_mybed_pump"}
    )
    assert result["step_id"] == "bluetooth_confirm"
    result = await manager.async_configure(
        result["flow_id"], {const.CONF_BED_TYPE: "ahb_mybed_pump"}
    )
    assert result["step_id"] == "finish_settings"


def test_two_bases_combine_and_a_pump_stays_alone():
    def side(bed_type, last):
        return {CONF_ADDRESS: f"AA:BB:CC:DD:EE:0{last}", const.CONF_BED_TYPE: bed_type}

    pair = build_pair_entry_data(side("ahb_mybed", 1), side("ahb_mybed", 2), name="Split king")
    assert pair[const.CONF_BED_TYPE] == "ahb_mybed"
    with pytest.raises(ValueError, match="AHB MyBed mattress pump"):
        build_pair_entry_data(side("ahb_mybed_pump", 1), side("ahb_mybed_pump", 2), name="Pumps")


def test_every_frozen_frame_and_status():
    for word, literal in (*BASE.values(), BASE_STOP, *BASE_UNSENT.values()):
        assert keeson_profiles.encode(app.BASE, word) == keeson.frame(word) == bytes.fromhex(literal)
    for side in SIDES:
        assert wire.stop(side) == PUMP_STOP[side]
        assert [wire.set_firmness(side, value) for value in range(0, 41, 2)] == [
            frame + b"\n" for frame in PUMP_FIRMNESS[side]
        ]
    for value in (-1, 1000):
        with pytest.raises(ValueError):
            wire.set_firmness("left", value)
    for raw, fields in BASE_STATUS:
        data = bytes.fromhex(raw)
        status = wire.parse_base_status(data)
        assert status is not None
        assert (
            status.head, status.foot, status.head_level, status.foot_level,
            status.timer, status.flags, status.timer_option, status.body_level,
        ) == fields
        assert wire.parse_base_status(data[:-1]) is wire.parse_base_status(data + b"\0") is None


def test_pump_reports_split_joined_and_rejected():
    stream = wire.PumpStream()
    chunks = (b"\r\nEX0200", b"180300", b"250101xxEX000040000000", b"0202")
    first, second = (report for chunk in chunks for report in stream.feed(chunk))
    assert (first.memory, first.pressure) == ({"left": 20, "right": 30}, {"left": 18, "right": 25})
    assert [first.adjusting(side) for side in SIDES] == [True, False]
    assert (second.memory, second.pressure) == ({"left": 0, "right": 0}, {"left": 40, "right": 0})
    assert [second.adjusting(side) for side in SIDES] == [False, True]
    assert not list(wire.PumpStream().feed(b"EX0200180300250A01"))
    # Checking or adapting a side moves no air.
    (idle,) = wire.PumpStream().feed(b"EX020018030025035c")
    assert not idle.running and not any(idle.adjusting(side) for side in SIDES)


def test_firmness_bands_and_dial_stops():
    names = [app.PUMP.band(value) for value in range(41)]
    assert names == [
        *["plush"] * 8, *["medium_plush"] * 8, *["medium"] * 8, *["medium_firm"] * 8, *["firm"] * 9,
    ]
    assert app.PUMP.band(41) is app.PUMP.snap(41) is None
    assert [app.PUMP.snap(value) for value in (0, 1, 2, 19, 40)] == [0, 2, 2, 20, 40]


async def connected(bed_type):
    """The controller the factory builds, connected, with a client that records its writes."""
    owner = _FactoryCoordinator()
    owner.bed_type = bed_type
    owner.entry.data.update(bed_type=bed_type)
    owner.position_data = {}
    owner.position_started_at = None
    owner.record_command_trace = Mock()
    owner.resume_disconnect_timer = Mock()
    owner.motor_pulse_count, owner.motor_pulse_delay_ms = 5, 200
    client = owner.client = SimpleNamespace(
        address=owner.address,
        is_connected=True,
        services=FakeServices(layouts()[bed_type]),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
    )
    ctrl = owner.controller = await create_controller(owner, bed_type, None, client)
    runtime = _Runtime(ctrl)
    await ctrl.start_notify()
    uuid, receive = client.start_notify.await_args.args
    assert uuid == (FFE4 if bed_type == "ahb_mybed" else wire.PUMP_CHAR)

    def value(entity_type, specs):
        return {str(spec.key): entity_type(runtime, spec) for spec in specs}

    return SimpleNamespace(
        ctrl=ctrl,
        owner=owner,
        client=client,
        report=lambda data: receive(SimpleNamespace(uuid=uuid), bytearray(data)),
        sent=lambda: [call.args[1] for call in client.write_gatt_char.await_args_list],
        numbers=value(AdjustableBedControllerNumber, ctrl.controller_number_specs),
        sensors=value(AdjustableBedControllerStateSensor, ctrl.controller_state_sensor_specs)
        | value(
            lambda _, spec: AdjustableBedMassageSensor(runtime, spec),
            MASSAGE_SENSOR_DESCRIPTIONS if ctrl.reports_massage_state else (),
        ),
        flags=value(
            AdjustableBedControllerStateBinarySensor, ctrl.controller_state_binary_sensor_specs
        ),
    )


async def test_base_status_reaches_the_massage_sensors():
    bed = await connected("ahb_mybed")

    def shown():
        return [
            bed.sensors[key].native_value
            for key in (
                "massage_head_level", "massage_foot_level",
                "ahb_mybed_body_massage_level", "massage_timer_mode",
            )
        ]

    status = bytearray.fromhex(BASE_STATUS[0][0])
    bed.report(status)
    assert shown() == [4, 2, "medium", 20]
    assert bed.ctrl.protocol_diagnostics == {
        "head_count": 0x1234, "foot_count": 0x0678, "massage_timer_count": 10000,
        "activity_flags": 1,
    }
    for levels, option, body, minutes in (
        ((0, 1), 0, "off", 0), ((1, 1), 1, "low", 10), ((6, 6), 3, "high", 30),
        ((3, 2), 0xFF, "low", 0), ((3, 2), 4, "low", None),
    ):
        status[7:9], status[14] = levels, option
        bed.report(status)
        assert shown() == [*levels, body, minutes]
    bed.report(status[:-1])
    assert shown() == [3, 2, "low", None]
    bed.ctrl.on_disconnect()
    assert shown() == [None] * 4


@pytest.mark.parametrize(
    ("move", "name"),
    [
        ("move_head_up", "head_up"), ("move_head_down", "head_down"),
        ("move_feet_up", "foot_up"), ("move_feet_down", "foot_down"),
    ],
)
async def test_a_movement_ends_without_a_release_frame(move, name):
    frame = bytes.fromhex(BASE[name][1])
    bed = await connected("ahb_mybed")
    with virtual_clock() as clock:
        start = clock.time()
        await getattr(bed.ctrl, move)()
        assert clock.time() - start == pytest.approx(0.8)
        assert bed.sent() == [frame] * 5
        await bed.ctrl.stop_all()
        assert bed.sent() == [frame] * 5 + [bytes.fromhex(BASE_STOP[1])]
    call = bed.client.write_gatt_char.await_args
    assert call.args[0] == FFE9 and call.kwargs == {"response": True}
    assert bed.ctrl.supports_stop_all


@pytest.mark.parametrize("end", ["stop", "new_link"])
async def test_a_hold_never_outlives_its_stop_or_its_link(end):
    bed = await connected("ahb_mybed")
    other = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock())

    async def interrupt(*_args, **_kwargs):
        if len(bed.sent()) == 2:
            if end == "stop":
                bed.owner.cancel_command.set()
            else:
                bed.owner.client = other

    bed.client.write_gatt_char.side_effect = interrupt
    with virtual_clock():
        if end == "stop":
            await bed.ctrl.move_head_up()
        else:
            with pytest.raises(ConnectionError):
                await bed.ctrl.move_head_up()
    assert len(bed.sent()) == 2
    other.write_gatt_char.assert_not_awaited()


def pump_report(left, right, state):
    return f"EX000{left:03d}000{right:03d}{state:04x}".encode()


@pytest.mark.parametrize("side", SIDES)
async def test_every_target_on_an_idle_pump_is_one_frame(side):
    bed = await connected("ahb_mybed_pump")
    bed.report(pump_report(20, 20, 0))
    number = bed.numbers[f"ahb_mybed_{side}_firmness"]
    for value, frame in zip(range(0, 41, 2), PUMP_FIRMNESS[side], strict=True):
        await number._spec.set_fn(bed.ctrl, float(value))
        assert bed.sent()[-1] == frame + b"\n"
    assert len(bed.sent()) == 21
    call = bed.client.write_gatt_char.await_args
    assert call.args[0] == wire.PUMP_CHAR and call.kwargs == {"response": True}
    for value in (-2, 7, 7.5, 42):
        with pytest.raises(ServiceValidationError):
            await bed.ctrl.set_firmness(side, value)
    assert len(bed.sent()) == 21


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("state", [0x101, 0x202])
async def test_a_running_pump_is_stopped_before_the_new_target(side, state):
    bed = await connected("ahb_mybed_pump")
    bed.report(pump_report(10, 20, state))
    await bed.ctrl.set_firmness(side, 6)
    assert bed.sent() == [PUMP_STOP[side], PUMP_FIRMNESS[side][3] + b"\n"]
    # Cancelled after the stop: the old run is over and no new one starts.
    bed.client.write_gatt_char.reset_mock()
    bed.client.write_gatt_char.side_effect = lambda *_a, **_k: bed.owner.cancel_command.set()
    await bed.ctrl.set_firmness(side, 8)
    assert bed.sent() == [PUMP_STOP[side]]


async def test_a_new_link_waits_for_the_first_report():
    with virtual_clock() as clock:
        bed = await connected("ahb_mybed_pump")
        task = asyncio.create_task(bed.ctrl.set_firmness("left", 40))
        await asyncio.sleep(0.5)
        assert not bed.sent()
        bed.report(pump_report(30, 20, 0x102))
        await task
        assert bed.sent() == [PUMP_STOP["left"], b"SLb040\n"]
        # A silent pump gets the target alone, as the app sends it.
        bed = await connected("ahb_mybed_pump")
        start = clock.time()
        await bed.ctrl.set_firmness("left", 40)
        assert bed.sent() == [b"SLb040\n"] and clock.time() - start == pytest.approx(2, abs=0.1)


async def test_target_pressure_and_activity_per_side():
    with virtual_clock():
        bed = await connected("ahb_mybed_pump")

        def shown(side):
            prefix = f"ahb_mybed_{side}_"
            return (
                bed.numbers[prefix + "firmness"].native_value,
                bed.sensors[prefix + "pressure"].native_value,
                bed.sensors[prefix + "firmness_level"].native_value,
                bed.flags[prefix + "adjusting"].is_on,
            )

        bed.report(pump_report(9, 32, 0))
        assert shown("left") == (10, 9, "medium_plush", False)
        assert shown("right") == (32, 32, "firm", False)
        bed.owner.resume_disconnect_timer.assert_not_called()

        await bed.ctrl.set_firmness("left", 20)
        bed.report(pump_report(9, 32, 0))
        assert shown("left") == (20, 9, "medium_plush", False)
        bed.report(pump_report(14, 32, 0x101))
        assert shown("left") == (20, 14, "medium_plush", True)
        assert shown("right") == (32, 32, "firm", False)
        # The app keeps the link while air moves, and so knows when to stop first.
        bed.owner.resume_disconnect_timer.assert_called_once()

        bed.report(pump_report(18, 32, 0))
        assert shown("left") == (20, 18, "medium", False)
        await asyncio.sleep(3)
        bed.report(pump_report(24, 32, 0))
        assert shown("left") == (24, 24, "medium_firm", False)

        bed.ctrl.on_disconnect()
        assert shown("left") == shown("right") == (None, None, None, None)


async def test_stop_reaches_both_sides():
    bed = await connected("ahb_mybed_pump")
    bed.owner.cancel_command.set()
    await bed.ctrl.stop_all()
    assert bed.ctrl.supports_stop_all and bed.sent() == [*PUMP_STOP.values()]


@pytest.mark.parametrize("instant", [0, 1])
def test_full_user_wire_sends_only_the_app_frames(instant):
    data = wire_store.load(family="ahb_mybed")
    expected = {
        "ahb_mybed": (FFE9, {bytes.fromhex(frame) for _, frame in (*BASE.values(), BASE_STOP)}),
        "ahb_mybed_pump": (
            wire.PUMP_CHAR,
            {*PUMP_STOP.values(), *(f + b"\n" for side in SIDES for f in PUMP_FIRMNESS[side])},
        ),
    }
    unsent = {*PUMP_UNSENT, *(bytes.fromhex(frame) for _, frame in BASE_UNSENT.values())}
    for name, case in data["scenarios"].items():
        wire_store.require_full(case)
        timeline = wire_contract.timeline(case, data["chars"], instant)
        assert timeline.device and timeline.published
        writes = [op for op in timeline.operations if op.kind is None or type(op.kind) is bool]
        char, frames = expected[name]
        assert all(op.characteristic == char and op.kind is True for op in writes)
        assert {op.payload for op in writes} <= frames and frames.isdisjoint(unsent)
        assert not any(op.command == "connect" for op in writes)
        if name == "ahb_mybed":
            assert {op.payload for op in writes} == frames
            *held, stop = [op for op in writes if op.command == "lease:stop"]
            assert stop.payload == bytes.fromhex(BASE_STOP[1])
            assert len(held) == 7 and {op.payload for op in held} == {held[0].payload}
            assert [op.at_ms - held[0].at_ms for op in held] == list(range(0, 1400, 200))
