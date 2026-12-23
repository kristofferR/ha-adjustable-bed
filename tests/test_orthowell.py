"""Ortho-Well and OrthoWell Smart: lines, reports, moves, stops, setup and discovery."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds import orthowell as module
from custom_components.adjustable_bed.binary_sensor import AdjustableBedControllerStateBinarySensor
from custom_components.adjustable_bed.codec import ahb_mybed, smart_air_bed, smart_zone_bed
from custom_components.adjustable_bed.codec import orthowell as wire
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles import orthowell as app
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from custom_components.adjustable_bed.setup_questions import SETUP_PROFILES, FlowContext
from scripts import wire_contract, wire_store
from scripts.wire_beds.orthowell import ChannelPump, LetterPump
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import _Runtime, layouts
from tests.hold_lease_wire import virtual_clock
from tests.orthowell_vectors import (
    ORTHO_WELL,
    ORTHO_WELL_REPORTS,
    ORTHO_WELL_SEQUENCES,
    ORTHO_WELL_TARGETS,
    SMART_MOVES,
    SMART_QUERIES,
    SMART_REPLIES,
    SMART_TARGETS,
    lines,
)
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_okin_family_flow import ADDRESS, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

ZONES = const.BED_TYPE_ORTHO_WELL
SIDES = const.BED_TYPE_ORTHOWELL_SMART
FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
NAMES = {"dg_plus": "DG+A1B2C3D4E5F6", "dg_minus": "DG-A1B2C3D4E5F6", "factory": "2618BL-1234"}


def layout(variant):
    return layouts()["orthowell_channels" if variant == "dg_plus" else "orthowell_letters"]


ROUTES = [(ZONES, None), (SIDES, "dg_plus"), (SIDES, "dg_minus")]


# Lines


def test_every_frozen_line_is_built_by_the_shared_codecs():
    sides = {"shoulder": "left", "pelvic": "right"}
    built = {"end": wire.END}
    for zone, side in sides.items():
        built[f"stop_{zone}"] = wire.letter_stop(side)
        built[f"raise_{zone}"] = wire.letter_run(side, up=True)
        built[f"lower_{zone}"] = wire.letter_run(side, up=False)
    assert built == ORTHO_WELL
    for (zone, value), line in ORTHO_WELL_TARGETS.items():
        assert wire.letter_target(sides[zone], value) == line
    for side, value, channel_line, letter_line in SMART_TARGETS:
        number = ("left", "right").index(side)
        assert wire.channel_target(side, value) == channel_line
        assert smart_air_bed.pressure(number, value) == channel_line
        assert wire.letter_target(side, value) == letter_line
        assert ahb_mybed.set_firmness(side, value) == letter_line
    letters = tuple(map(wire.letter_stop, ("right", "left")))
    channels = tuple(map(wire.channel_query, ("right", "left")))
    assert letters == SMART_QUERIES["dg_minus"]
    assert (*channels, wire.STATUS) == SMART_QUERIES["dg_plus"]
    assert wire.STATUS == smart_zone_bed.STATUS_QUERY


def test_targets_stay_on_the_apps_scale():
    assert wire.letter_target("left", 71) == b"SLb060\n"
    assert wire.channel_target("right", -3) == b"C>SETP>1>0\n"


@pytest.mark.parametrize(("data", "pressure", "moving"), ORTHO_WELL_REPORTS)
def test_ortho_well_reports(data, pressure, moving):
    report = wire.parse_zones(data)
    assert report == (None if pressure is None else wire.Report(pressure, moving))


@pytest.mark.parametrize(("dialect", "line", "expected"), SMART_REPLIES)
def test_orthowell_smart_reports(dialect, line, expected):
    parse = wire.parse_channel_line if dialect == "dg_plus" else wire.parse_letter_line
    if expected is not None:
        left, right, moving = expected
        expected = wire.Report({"left": left, "right": right}, moving)
    assert parse(line) == expected


def test_lines_split_and_joined_over_notifications():
    stream = wire.LineStream()
    chunks = (b"RET>SP>000", b"0001419\r\n\nEX00", b"002")
    assert [line for chunk in chunks for line in stream.feed(chunk)] == ["RET>SP>0000001419"]
    assert list(stream.feed(b"\n")) == ["EX00002"]


# Setup and discovery


@pytest.mark.parametrize(
    ("name", "services", "offered"),
    [
        ("DG+A1B2C3D4E5F6", [], [SIDES]),
        ("DG+A1B2C3D4E5F6", [FFE0], [SIDES]),
        ("DG-A1B2C3D4E5F6", [], [ZONES, SIDES]),
        ("DG-A1B2C3D4E5F6", [FFE0], [ZONES, SIDES]),
        ("2618BL-1234", [], [SIDES]),
        ("dg-A1B2C3D4E5F6", [FFE0], []),
        ("DGA1B2C3D4E5F6", [FFE0], []),
        ("MY DG-1", [FFE0], []),
        ("2618", [FFE0], []),
    ],
)
def test_only_a_new_pump_with_the_exact_prefix_is_offered_the_apps(name, services, offered):
    def apps(result):
        found = (result.bed_type, *(result.ambiguous_types or ()))
        return [bed_type for bed_type in found if bed_type in (ZONES, SIDES)]

    info = _make_service_info(name, service_uuids=services)
    result = detect_new_bed(info)
    assert apps(result) == offered
    if name.startswith(("DG+", "DG-")):
        assert result.bed_type == offered[0] and result.confidence < 0.7
    # A bed already set up with another app is not asked to change.
    assert not apps(detect_bed_type_detailed(info))


def test_a_factory_name_keeps_the_other_apps_first():
    info = _make_service_info("2618BL-1234", service_uuids=[FFE0])
    info.advertisement.local_name = info.name
    before, after = detect_bed_type_detailed(info), detect_new_bed(info)
    found = (after.bed_type, *(after.ambiguous_types or ()))
    assert after.bed_type == before.bed_type and found[-1] == SIDES
    assert "ahb_mybed_pump" in found


async def test_discovery_asks_which_app_a_shared_name_uses(hass, enable_custom_integrations):
    manager = hass.config_entries.flow
    info = _make_service_info(NAMES["dg_minus"], ADDRESS, [FFE0])
    result = await manager.async_init(const.DOMAIN, context={"source": "bluetooth"}, data=info)
    assert result["step_id"] == "bluetooth_disambiguate"
    options = result["data_schema"].schema["bed_type_choice"].config["options"]
    labels = {option["value"]: option["label"] for option in options}
    assert "shoulder and pelvic" in labels[ZONES] and "left and right" in labels[SIDES]


@pytest.mark.parametrize(("bed_type", "variant"), ROUTES)
async def test_setup_by_app_name(hass, enable_custom_integrations, bed_type, variant):
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices(layout(variant)),
        write_gatt_char=AsyncMock(),
        read_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        disconnect=AsyncMock(side_effect=lambda: setattr(client, "is_connected", False)),
    )
    label = {ZONES: "Ortho-Well app (shoulder and pelvic zones)",
             SIDES: "OrthoWell Smart app (left and right sides)"}[bed_type]
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, client)
        flow = (await manager.async_init(const.DOMAIN, context={"source": "user"}))["flow_id"]
        await manager.async_configure(flow, {CONF_ADDRESS: "select_by_app"})
        await manager.async_configure(flow, {const.CONF_BED_TYPE: label})
        result = await manager.async_configure(flow, {CONF_ADDRESS: ADDRESS})
        if variant:
            assert result["step_id"] == "profile_questions"
            result = await manager.async_configure(flow, {const.CONF_PROTOCOL_VARIANT: variant})
        assert result["step_id"] == "finish_settings"
        result = await finish_check(hass, await manager.async_configure(flow, {CONF_NAME: "Bed"}))
        assert result["step_id"] == "verify_connection"
        # Setup may read the pressures, never set one.
        sent = {call.args[1] for call in client.write_gatt_char.await_args_list}
        assert sent <= {*SMART_QUERIES["dg_plus"], *SMART_QUERIES["dg_minus"]}
        saved = await manager.async_configure(flow, {})
    assert saved["type"] == FlowResultType.CREATE_ENTRY
    assert saved["data"][const.CONF_BED_TYPE] == bed_type
    assert saved["data"].get(const.CONF_PROTOCOL_VARIANT, "auto") == (variant or "auto")
    assert saved["data"][const.CONF_HAS_MASSAGE] is False
    assert bed_traits(bed_type, variant).kind is DeviceKind.MATTRESS


async def test_setup_reads_the_dialect_and_stops_at_a_factory_name(
    hass, enable_custom_integrations
):
    manager = hass.config_entries.flow

    async def questions(name, address):
        info = _make_service_info(name, address)
        info.advertisement.local_name = name
        flow = await manager.async_init(const.DOMAIN, context={"source": "bluetooth"}, data=info)
        if flow["step_id"] == "bluetooth_disambiguate":
            flow = await manager.async_configure(flow["flow_id"], {"bed_type_choice": SIDES})
        return await manager.async_configure(flow["flow_id"], {const.CONF_BED_TYPE: SIDES})

    form = await questions(NAMES["dg_plus"], ADDRESS)
    assert form["step_id"] == "profile_questions"
    (field,) = form["data_schema"].schema
    assert field.default() == "dg_plus"

    form = await questions(NAMES["factory"], "AA:BB:CC:DD:EE:02")
    # Home Assistant can know the name without the last packet carrying it.
    known = _make_service_info(NAMES["factory"], "AA:BB:CC:DD:EE:02")
    known.advertisement.local_name, known.time = None, 1
    with patch(
        "homeassistant.components.bluetooth.async_last_service_info", return_value=known
    ):
        form = await manager.async_configure(
            form["flow_id"], {const.CONF_PROTOCOL_VARIANT: "dg_plus"}
        )
    assert form["errors"] == {const.CONF_PROTOCOL_VARIANT: "orthowell_factory_name"}


def test_a_renamed_pump_is_not_held_to_its_cached_name(hass):
    def seen(name, when, cached):
        info = _make_service_info(cached, ADDRESS)
        info.advertisement.local_name, info.time = name, when
        return info

    old = seen(NAMES["factory"], 1, NAMES["factory"])
    new = seen(NAMES["dg_plus"], 2, NAMES["factory"])
    check = SETUP_PROFILES[SIDES].check
    assert check
    with patch(
        "homeassistant.components.bluetooth.async_last_service_info",
        side_effect=lambda *_, connectable: old if connectable else new,
    ):
        assert check(FlowContext(hass), {CONF_ADDRESS: ADDRESS}) == {}


def test_a_pump_stays_alone():
    def side(last):
        return {CONF_ADDRESS: f"AA:BB:CC:DD:EE:0{last}", const.CONF_BED_TYPE: ZONES}

    with pytest.raises(ValueError, match="Ortho-Well mattress"):
        build_pair_entry_data(side(1), side(2), name="Pumps")


# The connected pump


async def connected(bed_type, variant=None, *, start=(30, 20), name=None, pump=None):
    """The controller the factory builds, on a simulated pump that records its lines."""
    owner = _FactoryCoordinator()
    owner.bed_type = bed_type
    owner.entry.data = {const.CONF_BED_TYPE: bed_type, const.CONF_PROTOCOL_VARIANT: variant}
    owner.position_data = {}
    owner.connection_generation = 1
    owner.record_command_trace = Mock()
    owner.save_app_state = Mock()
    loop = asyncio.get_running_loop()
    pump = pump or (ChannelPump() if variant == "dg_plus" else LetterPump())
    pump.pressure = list(start)
    listeners = {}
    sent = []

    def notify(uuid, data):
        if client.is_connected:
            listeners[uuid](SimpleNamespace(uuid=uuid), bytearray(data))

    async def subscribe(char, callback):
        listeners[char.uuid] = callback

    async def write(char, data, **kwargs):
        sent.append((round(loop.time() - origin, 1), bytes(data)))
        bed.responses.add((char.uuid, kwargs["response"]))
        pump.respond("write", char.uuid, bytes(data), round(loop.time() * 1000), notify)

    client = owner.client = SimpleNamespace(
        address=owner.address,
        is_connected=True,
        services=FakeServices(layout(variant)),
        write_gatt_char=write,
        start_notify=subscribe,
    )
    ctrl = await create_controller(
        owner, bed_type, variant, client, device_name=name or NAMES[variant or "dg_minus"]
    )
    owner.controller = ctrl
    runtime = _Runtime(ctrl)
    origin = loop.time()

    def entities(entity_type, specs):
        return {str(spec.key): entity_type(runtime, spec) for spec in specs}

    bed = SimpleNamespace(
        ctrl=ctrl, owner=owner, client=client, pump=pump, sent=sent, responses=set(),
        buttons={spec.key: spec for spec in ctrl.controller_button_specs},
        numbers=entities(AdjustableBedControllerNumber, ctrl.controller_number_specs),
        sensors=entities(AdjustableBedControllerStateSensor, ctrl.controller_state_sensor_specs),
        moving=entities(
            AdjustableBedControllerStateBinarySensor, ctrl.controller_state_binary_sensor_specs
        )["orthowell_moving"],
        listeners=listeners,
    )
    await ctrl.start_notify()
    await ctrl.async_after_connect(SimpleNamespace())
    await asyncio.sleep(0)
    bed.connected = [line for _, line in sent]
    sent.clear()

    async def press(key):
        await bed.buttons[key].press_fn(ctrl)

    async def set_to(zone, value):
        await bed.numbers[f"orthowell_{zone}_target"]._spec.set_fn(ctrl, float(value))

    bed.press, bed.set = press, set_to
    bed.lines = lambda: [line for _, line in sent]
    bed.shown = lambda zone: (
        bed.numbers[f"orthowell_{zone}_target"].native_value,
        bed.sensors[f"orthowell_{zone}_pressure"].native_value,
    )
    return bed


@pytest.mark.parametrize(("bed_type", "variant"), ROUTES)
async def test_connecting_reads_both_pressures(bed_type, variant):
    with virtual_clock():
        bed = await connected(bed_type, variant)
        first, second = app.APPS[bed_type].zones.values()
        assert bed.shown(first) == (30, 30) and bed.shown(second) == (20, 20)
        assert bed.moving.is_on is False
        assert tuple(bed.connected) == SMART_QUERIES[variant or "dg_minus"]
        assert bed.responses == {(wire.WRITE, True)}
        for spec in (*bed.ctrl.controller_number_specs, *bed.ctrl.controller_state_sensor_specs):
            assert spec.native_unit_of_measurement is None
        bed.ctrl.on_disconnect()
        assert bed.shown(first) == (None, None) and bed.moving.is_on is None


@pytest.mark.parametrize(("action", "case"), ORTHO_WELL_SEQUENCES.items())
async def test_ortho_well_sequences(action, case):
    start, expected = case
    with virtual_clock():
        bed = await connected(ZONES, start=start)
        zone, _, value = action.partition(":")
        await (bed.set(zone, int(value)) if value else bed.press(f"orthowell_{action}"))
        assert bed.lines() == lines(expected)
        assert bed.moving.is_on is False
        targets = {"sleep": (25, 25), "day": (40, 40), "shoulder:33": (33, 20)}[action]
        assert tuple(bed.pump.pressure) == targets
        assert (bed.shown("shoulder"), bed.shown("pelvic")) == tuple((t, t) for t in targets)


@pytest.mark.parametrize("variant", ["dg_plus", "dg_minus"])
@pytest.mark.parametrize(("start", "goal", "expected"), SMART_MOVES)
async def test_orthowell_smart_moves_in_the_apps_steps(variant, start, goal, expected):
    with virtual_clock():
        bed = await connected(SIDES, variant, start=start)
        await bed.ctrl.move(dict(zip(("left", "right"), goal, strict=True)))
        targets = lines(expected)
        if variant == "dg_plus":
            by_letter = {letter: channel for _, _, channel, letter in SMART_TARGETS}
            targets = [
                by_letter.get(line) or wire.channel_target(
                    "left" if line[1:2] == b"L" else "right", int(line[3:6])
                )
                for line in targets
            ]
        sent = [line for line in bed.lines() if b"b" in line or b"SETP" in line]
        assert sent == targets
        assert tuple(bed.pump.pressure) == goal
        assert (bed.shown("left"), bed.shown("right")) == tuple((v, v) for v in goal)


async def interrupted(bed, move, after):
    task = asyncio.create_task(move)
    await asyncio.sleep(after)
    bed.owner.cancel_command.set()
    await task
    bed.owner.cancel_command.clear()


async def test_a_cut_off_ortho_well_move_stops_its_zone():
    with virtual_clock():
        bed = await connected(ZONES, start=(20, 20))
        # Before the target is out, then while the pump moves to it.
        await interrupted(bed, bed.set("pelvic", 50), 0.5)
        assert bed.lines() == lines(b"SR2 SR2 S2") and bed.pump.pressure == [20, 20]
        bed.sent.clear()
        await interrupted(bed, bed.press("orthowell_day"), 3)
        assert bed.lines() == lines(b"SR2 SRb040 SR2 S2")
        # Its stop is out at once, and the shoulder never starts.
        assert bed.sent[2][0] - bed.sent[0][0] == 3
        reached = bed.pump.pressure[1]
        assert 20 < reached < 40 and bed.pump.pressure[0] == 20
        await asyncio.sleep(60)
        assert bed.pump.pressure == [20, reached]
        assert bed.shown("pelvic") == (reached, reached) and bed.moving.is_on is False


@pytest.mark.parametrize("variant", ["dg_plus", "dg_minus"])
async def test_a_cut_off_orthowell_smart_move_holds_the_reported_pressure(variant):
    with virtual_clock():
        bed = await connected(SIDES, variant, start=(20, 20))
        await interrupted(bed, bed.set("right", 60), 3.2)
        frame = wire.channel_target if variant == "dg_plus" else wire.letter_target
        targets = [line for line in bed.lines() if b"SETP" in line or b"b" in line]
        held = int(targets[1].strip().replace(b"b", b">").split(b">")[-1][-2:])
        assert targets == [frame("right", 60), frame("right", held)] and 20 < held < 60
        await asyncio.sleep(60)
        assert bed.pump.pressure == [20, held]
        assert bed.shown("right") == (held, held) and bed.moving.is_on is False


@pytest.mark.parametrize(("bed_type", "variant"), ROUTES)
async def test_a_failed_move_is_stopped_too(bed_type, variant):
    """A caller that goes away sets no cancel event, but the pump must still stop."""
    zone = next(iter(app.APPS[bed_type].zones.values()))
    with virtual_clock():
        bed = await connected(bed_type, variant, start=(20, 20))
        task = asyncio.create_task(bed.set(zone, 60))
        await asyncio.sleep(3.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        reached = bed.pump.pressure[0]
        await asyncio.sleep(60)
        assert bed.pump.pressure == [reached, 20] and reached < 60


@pytest.mark.parametrize(("bed_type", "variant"), ROUTES)
async def test_stop_ends_a_run_the_integration_did_not_start(bed_type, variant):
    with virtual_clock():
        bed = await connected(bed_type, variant, start=(20, 20))
        # A DG- pump reports it. A DG+ pump has to be asked, so the last reading is still.
        ((_, notify),) = bed.listeners.items()
        frame = wire.channel_target if variant == "dg_plus" else wire.letter_target
        now = round(asyncio.get_running_loop().time() * 1000)
        bed.pump.respond(
            "write", wire.WRITE, frame("right", 60), now, lambda _, data: notify(None, bytearray(data))
        )
        await asyncio.sleep(1)
        assert bed.moving.is_on is (variant != "dg_plus")
        await bed.ctrl.stop_all()
        reached = bed.pump.pressure[1]
        await asyncio.sleep(60)
        assert bed.pump.pressure == [20, reached] and reached < 60
        assert bed.moving.is_on is False
        if bed_type == ZONES:
            assert bed.lines() == lines(b"SR2 SL2 S2")


@pytest.mark.parametrize(("bed_type", "variant"), ROUTES)
async def test_a_lost_link_ends_the_move_at_once(bed_type, variant):
    with virtual_clock() as clock:
        bed = await connected(bed_type, variant, start=(20, 20))
        zone = next(iter(app.APPS[bed_type].zones.values()))
        task = asyncio.create_task(bed.set(zone, 60))
        await asyncio.sleep(1.2)
        bed.client.is_connected = False
        count, start = len(bed.sent), clock.time()
        with pytest.raises(BedNotConnectedError):
            await task
        assert len(bed.sent) == count and clock.time() - start < 1.5
        bed.pump.quiet()


async def test_ortho_well_holds_run_until_release_and_end_with_the_scale():
    with virtual_clock():
        bed = await connected(ZONES, start=(30, 58))
        await interrupted(bed, bed.ctrl.hold_control("lower_shoulder", 8000), 2)
        assert bed.lines() == lines(b"SL4 SL2") and bed.sent[1][0] - bed.sent[0][0] == 2
        assert bed.pump.pressure[0] == 20
        bed.sent.clear()
        # A tap lasts as long as the app's shortest press.
        await bed.press("orthowell_raise_shoulder")
        assert bed.lines() == lines(b"SL3 SL2") and bed.sent[1][0] - bed.sent[0][0] == 1
        bed.sent.clear()
        await bed.ctrl.hold_control("raise_pelvic", 10_000)
        assert bed.lines() == lines(b"SR3 SR2") and bed.pump.pressure[1] == 60
        assert bed.sent[1][0] - bed.sent[0][0] < 1
        with pytest.raises(ServiceValidationError):
            await bed.ctrl.hold_control("raise_pelvic", 1000)
        assert len(bed.sent) == 2


@pytest.mark.parametrize(("bed_type", "variant"), ROUTES)
async def test_a_mode_takes_the_current_pressures(bed_type, variant):
    with virtual_clock():
        bed = await connected(bed_type, variant, start=(12, 34))
        first, *_ = app.APPS[bed_type].modes
        await bed.press(f"orthowell_save_{first}")
        assert bed.lines() == ([wire.END] if bed_type == ZONES else [])
        bed.owner.save_app_state.assert_called_once_with(bed.ctrl)
        state = bed.ctrl.persisted_app_state
        assert state[first] == [12, 34]
        restored = await connected(bed_type, variant, start=(12, 34))
        restored.ctrl.restore_persisted_app_state(state)
        assert restored.ctrl.persisted_app_state == state
        # Anything else in the store falls back to the app's own start values.
        restored.ctrl.restore_persisted_app_state({first: [12, 61]})
        assert restored.ctrl.persisted_app_state[first] == list(
            app.APPS[bed_type].modes[first].pressures
        )


class Silent(LetterPump):
    def report(self, now_ms, notify):
        pass


async def test_an_old_report_never_ends_a_move():
    """The pump answers a target late, and its last report said it was still."""

    class Late(LetterPump):
        def respond(self, action, uuid, data, now_ms, notify):
            if b"b" not in data:
                return super().respond(action, uuid, data, now_ms, notify)
            self.command(data, now_ms, lambda *_: None)
            self.quiet()
            asyncio.get_running_loop().call_later(4, self.report, now_ms + 4000, notify)
            return b""

    with virtual_clock():
        for bed_type, variant in ((ZONES, None), (SIDES, "dg_minus")):
            bed = await connected(bed_type, variant, pump=Late(), start=(20, 20))
            await bed.set(next(iter(app.APPS[bed_type].zones.values())), 50)
            assert bed.pump.pressure == [50, 20]


async def test_a_late_answer_never_ends_the_next_step():
    """The reply to one step's query arrives after the next target is out."""
    with virtual_clock():
        bed = await connected(SIDES, "dg_plus", start=(20, 20))
        task = asyncio.create_task(bed.set("left", 60))
        await asyncio.sleep(0.5)
        bed.listeners[wire.CHANNEL_NOTIFY](None, bytearray(b"RET>SP>0000001414\n"))
        await task
        # The pump is asked about this target before anything else goes out.
        assert bed.lines()[:3] == lines(b"C>SETP>0>60 R>SP R>SP")


@pytest.mark.parametrize("lost", [b"SR2\n", b"S2\n"])
async def test_a_failed_stop_line_still_sends_the_rest(lost):
    with virtual_clock():
        bed = await connected(ZONES, start=(20, 20))
        task = asyncio.create_task(bed.set("pelvic", 60))
        await asyncio.sleep(3)
        write, context = bed.client.write_gatt_char, SimpleNamespace(cleanup_stop_sent=False)

        async def fail(char, data, **kwargs):
            await write(char, data, **kwargs)
            if data == lost:
                raise BleakError("lost")

        bed.client.write_gatt_char = fail
        bed.sent.clear()
        with patch.object(module, "current_command_context", return_value=context):
            bed.owner.cancel_command.set()
            with pytest.raises(BleakError):
                await task
        # The waiting STOP must send its own lines.
        assert bed.lines() == lines(b"SR2 S2") and not context.cleanup_stop_sent


async def test_a_silent_pump_is_never_moved():
    """Without a pressure there is nothing a stop could hold it at."""
    with virtual_clock():
        for bed_type, variant in ((ZONES, None), (SIDES, "dg_minus")):
            bed = await connected(bed_type, variant, pump=Silent())
            with pytest.raises(HomeAssistantError) as error:
                await bed.set(next(iter(app.APPS[bed_type].zones.values())), 40)
            assert error.value.translation_key == "orthowell_silent"
            assert set(bed.lines()) <= {b"SL2\n", b"SR2\n"}

        # A pump that went quiet is not moved on what it reported before.
        bed = await connected(SIDES, "dg_minus", start=(20, 20))
        bed.pump.__class__ = Silent
        await asyncio.sleep(app.RECENT + 1)
        with pytest.raises(HomeAssistantError):
            await bed.set("left", 40)
        for action in (bed.press("mattress_refresh"), bed.set("left", 40), bed.ctrl.stop_all()):
            with pytest.raises(HomeAssistantError) as error:
                await action
            assert error.value.translation_key == "orthowell_silent"
        assert set(bed.lines()) <= {b"SL2\n", b"SR2\n"}


class Stuck(LetterPump):
    """Says it moves, and never arrives."""

    def advance(self, now_ms):
        pass


async def test_a_pump_that_never_arrives():
    with virtual_clock():
        for bed_type, zone, expected in (
            (ZONES, "shoulder", b"SL2 SLb040 SL2 S2"),
            (SIDES, "left", b"SLb040 SLb030"),
        ):
            bed = await connected(bed_type, "dg_minus" if bed_type == SIDES else None, pump=Stuck())
            with pytest.raises(HomeAssistantError) as error:
                await bed.set(zone, 40)
            assert error.value.translation_key == "orthowell_busy"
            assert bed.lines() == lines(expected)
            assert bed.sent[-1][0] - bed.sent[0][0] >= app.PATIENCE
            bed.pump.quiet()


@pytest.mark.parametrize(
    ("bed_type", "variant", "name", "error"),
    [
        (SIDES, "dg_plus", "2618BL-1234", "orthowell_factory_name"),
        (ZONES, None, "2618BL-1234", "orthowell_factory_name"),
        (ZONES, None, "DG+A1B2C3D4E5F6", "orthowell_receiver"),
        (SIDES, "auto", "Pump", "orthowell_receiver"),
    ],
)
async def test_a_pump_the_app_does_not_control_is_refused(bed_type, variant, name, error):
    with pytest.raises(BedNotConnectedError) as refused:
        await connected(bed_type, variant, name=name)
    assert refused.value.translation_key == error


async def test_the_name_picks_the_dialect_over_the_saved_answer():
    with virtual_clock():
        owner = _FactoryCoordinator()
        owner.entry.data = {const.CONF_PROTOCOL_VARIANT: "dg_minus"}
        ctrl = await create_controller(
            owner, SIDES, "dg_minus", SimpleNamespace(services=None), device_name=NAMES["dg_plus"]
        )
        assert ctrl.dialect == "dg_plus"
        # Offline there is no name to read, so the saved answer decides.
        ctrl = await create_controller(owner, SIDES, "dg_minus", None, device_name="DG+ bedroom")
        assert ctrl.dialect == "dg_minus"


@pytest.mark.parametrize("instant", [0, 1])
def test_wire_snapshot_sends_only_the_apps_lines(instant):
    data = wire_store.load(family="orthowell")
    letters = {*lines(b"SL2 SR2"), *(b"S%cb%03d\n" % (z, v) for z in b"LR" for v in range(61))}
    channels = {
        *SMART_QUERIES["dg_plus"],
        *(b"C>SETP>%d>%d\n" % (side, value) for side in (0, 1) for value in range(61)),
    }
    allowed = {
        "ortho_well": {*letters, *ORTHO_WELL.values()},
        "orthowell_smart": channels,
        "orthowell_smart:dg_minus": letters,
    }
    assert set(data["scenarios"]) == set(allowed)
    for sid, case in data["scenarios"].items():
        wire_store.require_full(case)
        run = wire_contract.timeline(case, data["chars"], instant)
        assert run.device and run.published
        writes = [op for op in run.operations if type(op.kind) is bool]
        assert {op.payload for op in writes} <= allowed[sid]
        assert {op.characteristic for op in writes} == {wire.WRITE}
        assert all(op.kind is True for op in writes)
        for command, end in (("lease:expire", 2000), ("lease:stop", 1375)):
            held = [op for op in writes if op.command == command]
            if sid == "ortho_well":
                assert [op.payload for op in held] == lines(b"SL4 SL2")
                assert held[1].at_ms - held[0].at_ms == end
