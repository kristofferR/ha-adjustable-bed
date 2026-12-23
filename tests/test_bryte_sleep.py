"""First-generation Bryte mattresses: BRYTE Bed & Sleep Service 1.4.3 (140) over service 1234."""

import asyncio
import json
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.bryte.session import Link
from custom_components.adjustable_bed.beds.bryte.sleep import BryteSleepController
from custom_components.adjustable_bed.beds.bryte.sleep_state import (
    CHECK,
    CHECK_PROBLEMS,
    SLEEP,
)
from custom_components.adjustable_bed.beds.bryte.state import RECOVERY
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec import bryte as wire
from custom_components.adjustable_bed.codec.bryte import Command, Request, Side
from custom_components.adjustable_bed.command_scheduler import (
    CommandIntent,
    DeviceCommandScheduler,
    command_resources,
)
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import bryte, bryte_sleep
from custom_components.adjustable_bed.profiles.bryte_sleep import Program, Setting
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from scripts import wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds._bryte_sleep import packets, program
from scripts.wire_beds.bryte import build
from scripts.wire_inputs import case
from tests.error_helpers import raises_key
from tests.form_helpers import finish_new_bed, past_fitting_apps, select_options
from tests.test_bryte import advert, register
from tests.test_bryte import bed as balance_bed
from tests.test_bryte import connect as connect_balance

LEFT, RIGHT = SLEEP[Side.LEFT], SLEEP[Side.RIGHT]
VECTORS = json.loads((Path(__file__).parent / "fixtures/bryte_sleep_vectors.json").read_text())


OPEN = []


@pytest.fixture(autouse=True)
async def no_delays(monkeypatch):
    monkeypatch.setattr(wire_snapshot, "WRITE_DURATION_S", 0)
    monkeypatch.setattr(bryte_sleep, "STOP_POLL", 0.001)
    yield
    while OPEN:
        await OPEN.pop().stop_notify()


@pytest.fixture
def short_off(monkeypatch):
    """Give up soon, for the cases in which Off cannot succeed."""
    monkeypatch.setattr(bryte_sleep, "STOP_DEADLINE", 0.05)


async def bed(firmware=b"1.0.20", *, connected=True, receiver=None):
    scenario, layout = case("bryte_sleep")
    recipe = build(Route(scenario.bed_type, None, "bryte_sleep", layout, scenario.entry_data))
    if receiver:
        receiver._next_tx = 1
        recipe = replace(recipe, bed=receiver)
    client = wire_snapshot.ModelClient(
        wire_snapshot.Recorder(wire_snapshot.FakeClock()), layout, recipe
    )
    ctrl = await wire_snapshot._build(scenario, client)
    assert isinstance(ctrl, BryteSleepController)
    ctrl._coordinator.cache_feedback = True
    OPEN.append(ctrl)
    if not receiver:
        client.bed.firmware, client.bed.night = firmware, False
    if connected:
        await connect(ctrl)
    return ctrl, client, client.bed


async def connect(ctrl):
    session = SimpleNamespace(
        async_start_notify=ctrl.start_notify, store_device_info=lambda *_: None
    )
    await ctrl.async_on_connect(session)
    await ctrl.async_after_connect(session)


def state(ctrl):
    return ctrl._coordinator.controller_state


def report(ctrl, *rows):
    for frame in packets(20, 9, b"".join(rows)):
        ctrl._broadcast(frame)


def unlisted(receiver):
    """Leave running programs out of the replies to a query."""
    receiver.quiet, answer = True, receiver._answer
    receiver._answer = lambda op, *args: (1, b"") if op == 46 else answer(op, *args)
    return answer


def starts(receiver):
    return [data for op, data in receiver.sent if op == 44]


def stops(receiver):
    return [data[:3] for op, data in receiver.sent if op == 45]


async def ask_again(ctrl, *, late=False):
    """Run the list query the timer asks for, optionally once a start is overdue."""
    if late:
        ctrl._started = {key: (option, 0.0) for key, (option, _) in ctrl._started.items()}
    tasks = []
    hass = ctrl._coordinator.hass
    create, hass.async_create_task = hass.async_create_task, tasks.append
    timer = ctrl._settle_timer
    assert timer
    timer._callback(*timer._args)
    timer.cancel()
    hass.async_create_task = create
    await tasks.pop()


def side_settings(*rows):
    return Request(Command.SIDE_SETTINGS, b"".join(bytes([side]) + row for side, row in rows))


S = Setting
REQUESTS = {
    "wave-15min-left": wire.run(Side.LEFT, Program.WAVE, 900, bryte_sleep.WAVE_SHAPE),
    "wave-30min-right": wire.run(Side.RIGHT, Program.WAVE, 1800, bryte_sleep.WAVE_SHAPE),
    "wave-stop": wire.stop(7, Program.WAVE),
    "climate-high-heat": wire.run(Side.LEFT, Program.MAX_HEAT, bryte_sleep.LEVEL_SECONDS),
    "climate-low-heat": wire.run(Side.RIGHT, Program.HEAT, bryte_sleep.LEVEL_SECONDS),
    "climate-low-cool": wire.run(Side.LEFT, Program.COOL, bryte_sleep.LEVEL_SECONDS),
    "climate-high-cool": wire.run(Side.BOTH, Program.MAX_COOL, bryte_sleep.LEVEL_SECONDS),
    "climate-manual-old": wire.run(Side.LEFT, Program.MANUAL, 0),
    "climate-boost-warmer": wire.run(Side.LEFT, Program.BOOST, 0, b"\x01"),
    "climate-boost-cooler": wire.run(Side.RIGHT, Program.BOOST, 0, b"\x02"),
    "climate-stop": wire.stop(9, Program.BEFORE_BED, cancel=True),
    "overnight-stop": wire.stop(10, Program.OVERNIGHT, cancel=True),
    "air-quality-enable": wire.stop(11, Program.POOR_AIR, cancel=True),
    "wake-cancel": wire.cancel_wake(Side.LEFT),
    "firmness-medium-save": wire.zones(Side.LEFT, bryte_sleep.FIRMNESS["medium"]),
    "firmness-soft-preview": wire.zones(
        Side.RIGHT, bryte_sleep.FIRMNESS["soft"], preview=True
    ),
    "firmness-sitting-preview": wire.zones(
        Side.BOTH, bryte_sleep.FIRMNESS["sitting"], preview=True
    ),
    **{
        name: side_settings((side, wire.setting(key, value)))
        for name, side, key, value in (
            ("privacy-on", 0, S.PRIVACY, bryte_sleep.SWITCHES[S.PRIVACY][1]),
            ("privacy-off", 0, S.PRIVACY, bryte_sleep.SWITCHES[S.PRIVACY][0]),
            ("sleep-assist-on", 1, S.SLEEP_ASSIST, bryte_sleep.SWITCHES[S.SLEEP_ASSIST][0]),
            ("sleep-assist-off", 1, S.SLEEP_ASSIST, bryte_sleep.SWITCHES[S.SLEEP_ASSIST][1]),
            ("wake-assist-on", 0, S.WAKE_ASSIST, bryte_sleep.SWITCHES[S.WAKE_ASSIST][0]),
            ("wake-assist-off", 0, S.WAKE_ASSIST, bryte_sleep.SWITCHES[S.WAKE_ASSIST][1]),
            ("overnight-on", 0, S.OVERNIGHT, bryte_sleep.SWITCHES[S.OVERNIGHT][0]),
            ("overnight-off-sync", 0, S.OVERNIGHT, bryte_sleep.SWITCHES[S.OVERNIGHT][1]),
            ("wake-warm-on", 0, S.WAKE_WARMING, bryte_sleep.SWITCHES[S.WAKE_WARMING][0]),
            ("wake-warm-off", 0, S.WAKE_WARMING, bryte_sleep.SWITCHES[S.WAKE_WARMING][1]),
            ("wake-wave-on", 0, S.WAKE_WAVE, bryte_sleep.SWITCHES[S.WAKE_WAVE][0]),
            ("wake-wave-off", 0, S.WAKE_WAVE, bryte_sleep.SWITCHES[S.WAKE_WAVE][1]),
            ("overnight-mode-low", 0, S.OVERNIGHT_LEVEL, bryte_sleep.OVERNIGHT_LEVELS["low"]),
            ("overnight-mode-medium", 0, S.OVERNIGHT_LEVEL, bryte_sleep.OVERNIGHT_LEVELS["medium"]),
            ("overnight-mode-high", 0, S.OVERNIGHT_LEVEL, bryte_sleep.OVERNIGHT_LEVELS["high"]),
            ("before-bed-warm", 1, S.BEFORE_BED, bryte_sleep.BEFORE_BED["warm"]),
            ("before-bed-cool", 1, S.BEFORE_BED, bryte_sleep.BEFORE_BED["cool"]),
            ("before-bed-disabled", 1, S.BEFORE_BED, bryte_sleep.BEFORE_BED["off"]),
            ("before-bed-neutral", 1, S.BEFORE_BED, bryte_sleep.BEFORE_BED["neutral"]),
            ("bed-time-2230", 0, S.BED_TIME, wire.day_times((day, 1350) for day in range(1, 8))),
            (
                "wake-time-weekdays-0700",
                0,
                S.WAKE_TIME,
                wire.day_times((day, 420) for day in range(1, 6)),
            ),
            ("wake-time-weekend-0900", 1, S.WAKE_TIME, wire.day_times(((6, 540), (7, 540)))),
        )
    },
    "bed-name": Request(Command.SYSTEM_SETTINGS, wire.setting(4, "My Bed")),
    "time-zone": Request(Command.SYSTEM_SETTINGS, wire.setting(2, "Europe/Oslo")),
    "get-profile-ids": wire.read_side_settings(Side.BOTH, 6),
    "get-side-settings-all": wire.read_side_settings(
        Side.LEFT, 8, 1, 2, 3, 4, 6, 7, 9, 10, 13, 15, 14, 16, 17
    ),
    "get-system-info-connect": wire.information(1, 23, 22, 6),
    "get-system-settings-connect": wire.read_settings(6, 3, 2, 10),
    "reboot-bed": wire.DELAYED_RESTART,
    "reset-side": wire.reset_side(Side.RIGHT),
    "factory-reset": wire.RESET,
    "health-sensors": wire.run(Side.BOTH, Program.CHECK_SENSORS, 50),
    "health-pneumatics": wire.run(Side.BOTH, Program.CHECK_AIR, 270),
    "health-climate": wire.run(Side.BOTH, Program.CHECK_CLIMATE, 95),
    "tx-250": wire.REFRESH,
}


@pytest.mark.parametrize("name", VECTORS)
def test_frozen_requests(name):
    tx, frames = VECTORS[name]
    assert [frame.hex() for frame in REQUESTS[name].frames(tx)] == [
        frame.ljust(40, "0") for frame in frames
    ]


def test_frozen_reports():
    receiver = wire.Receiver(bryte_sleep.CHECK_RESULTS)
    assert receiver.feed(bytes.fromhex("37 0E 01 01").ljust(20, b"\0")) == wire.Reply(
        0x37, 14, 1, bytes(16)
    )
    for frame in ("2E 36 02 00000012", "2E 36 00 07 01 03 00 0384 0258 00 08 0C 02 01 0000 00"):
        assert receiver.feed(bytes.fromhex(frame).ljust(20, b"\0")) is None
    reply = receiver.feed(bytes.fromhex("2E 36 01 01 00").ljust(20, b"\0"))
    assert reply
    assert [
        (op.identifier, op.code, op.state, op.side, op.remaining)
        for op in wire.operations(reply.data)
    ] == [(7, 1, wire.RUNNING, Side.LEFT, 600), (8, 12, wire.STARTING, Side.RIGHT, 0)]
    assert wire.side_fields(bytes.fromhex("00 02 01 01 01 11 01 04")) == [
        (Side.LEFT, 2, b"\x01"),
        (Side.RIGHT, 17, b"\x04"),
    ]
    # The declared length of a check report counts pairs, not bytes.
    head, last = packets(14, 5, bytes((13, 1, 18, 3)), length=2)
    assert receiver.feed(head) is None
    reply = receiver.feed(last)
    assert reply and wire.pairs(reply.data) == [(13, 1), (18, 3)]
    with pytest.raises(ValueError):
        wire.side_fields(b"\0\x02\x05\x01")


def older_advert(kind="B1", *, record=True, modern=False):
    info = advert()
    raw = bytes(3) + kind.encode() + bytes.fromhex("0123456789ABCDEF")
    info.service_uuids = [bryte_sleep.SERVICE, *([bryte.V4.service] if modern else [])]
    info.service_data = {bryte_sleep.SERVICE: raw} if record else {}
    return info


@pytest.mark.parametrize(
    ("info", "expected"),
    [
        (older_advert(), "bryte_sleep"),
        (older_advert("B2"), None),
        *((older_advert(model), None) for model in bryte.MODELS),
        (older_advert(modern=True), None),
        # Jensen beds use the same service without this record.
        (older_advert(record=False), "jensen"),
        (older_advert("??"), "jensen"),
        (advert(), "bryte"),
    ],
)
def test_each_generation_is_only_offered_its_own_route(info, expected):
    assert detect_bed_type_detailed(info).bed_type == expected


async def test_setup_asks_nothing_and_keeps_no_serial(hass):
    flow = AdjustableBedConfigFlow()
    info = older_advert()
    flow.hass, flow.context = hass, {"source": "user"}
    flow._all_ble_devices = {info.address: info}
    picked = await flow.async_step_manual({"address": info.address})
    assert picked["step_id"] == "select_app"
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await finish_new_bed(
            flow, await flow.async_step_select_app({"bed_type": "BRYTE Bed & Sleep Service"})
        )
    assert result["type"] == "create_entry", result.get("errors")
    assert result["data"]["bed_type"] == "bryte_sleep"
    assert "bryte_serial" not in result["data"] and "bryte_license" not in result["data"]


@pytest.mark.parametrize(
    "info", [advert(), older_advert("B2"), older_advert("S5"), older_advert(modern=True)]
)
async def test_setup_refuses_another_generation(hass, info):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": "user"}
    flow._all_ble_devices = {info.address: info}
    await flow.async_step_manual({"address": info.address})
    info.time = time.monotonic()
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info),
        patch.object(flow, "_verification_possible", return_value=False),
    ):
        form = await flow.async_step_select_app({"bed_type": "BRYTE Bed & Sleep Service"})
        result = await finish_new_bed(flow, form)
    assert result["type"] == "form" and result["errors"] == {"base": "bryte_sleep_session"}


async def test_reconfigure_refuses_another_generation(hass, enable_custom_integrations):
    info = advert()
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=info.address,
        data={"address": info.address, "bed_type": "bryte", "product_type": "S5"},
        version=5,
    )
    entry.add_to_hass(hass)
    before = dict(entry.data)
    info.time = time.monotonic()
    manager = hass.config_entries.flow
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info):
        result = await manager.async_init(
            DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
        )
        # The apps suggested for this advertisement leave the other generation out.
        assert result["step_id"] == "reconfigure_fit"
        assert not [x for x in select_options(result, "choice") if "bryte_sleep" in x]
        result = await past_fitting_apps(hass, result)
        result = await manager.async_configure(
            result["flow_id"], {"bed_type": "BRYTE Bed & Sleep Service"}
        )
    assert result["step_id"] == "reconfigure_bed_type"
    assert result["errors"] == {"bed_type": "bryte_sleep_session"}
    assert dict(entry.data) == before


@pytest.mark.parametrize("firmware", [b"0.9.5", b"1.0.19", b"1.0.20"])
async def test_connecting_only_reads(firmware):
    ctrl, _, receiver = await bed(firmware)
    assert [op for op, _ in receiver.sent] == [50, 46, 36, 36] + [42] * (firmware == b"1.0.20")
    # No sleeper, network, environment, bed ID or time zone is asked for either.
    assert receiver.sent[0][1][:2] == b"\x01\x06"
    asked = receiver.sent[2][1]
    assert not {3, 4, 6, 7} & set(asked[2 : 2 + asked[1]])
    if firmware == b"1.0.20":
        assert receiver.sent[-1][1][:2] == b"\x01\x0a"
        assert state(ctrl)[RECOVERY] is False
    assert not ctrl.supports_clock_sync


@pytest.mark.parametrize(
    ("attribute", "value"),
    [("model", b"S5"), ("model", b"B2"), ("software", b"4.0"), ("software", b"4.1.2 (7)")],
)
async def test_a_mattress_that_needs_a_session_gets_no_request(attribute, value):
    ctrl, client, receiver = await bed(connected=False)
    setattr(receiver, attribute, value)
    with raises_key("bryte_sleep_session"):
        await connect(ctrl)
    assert not receiver.sent and not client.active
    with pytest.raises(BedNotConnectedError):
        await ctrl.set_temperature(Side.LEFT, "heat")


async def test_a_bryte_balance_gatt_table_is_refused():
    scenario, layout = case("bryte")
    recipe = build(Route("bryte", None, "bryte", layout, scenario.entry_data))
    client = wire_snapshot.ModelClient(
        wire_snapshot.Recorder(wire_snapshot.FakeClock()), layout, recipe
    )
    ctrl = await wire_snapshot._build(case("bryte_sleep")[0], client)
    with raises_key("bryte_sleep_session"):
        await connect(ctrl)
    assert not client.bed.sent


@pytest.mark.parametrize("surface", ["left", "right", "both"])
@pytest.mark.parametrize(("option", "code"), bryte_sleep.LEVELS.items())
async def test_temperature_runs_for_two_hours_and_stops_by_number(hass, surface, option, code):
    ctrl, _, receiver = await bed()
    side = Side[surface.upper()]
    call = register(hass, ctrl)
    await call("control", surface=surface, action=option)
    assert starts(receiver) == [bytes((side, code, 0x1C, 0x20, 0))]
    chosen = [SLEEP[s] for s in Side if s != Side.BOTH and side in (s, Side.BOTH)]
    for s in chosen:
        assert state(ctrl)[s.temperature] == option
        assert (state(ctrl)[s.program], state(ctrl)[s.program_remaining]) == ("manual", 7200)
    number = next(iter(receiver.running))
    await call("control", surface=surface, action="temperature_off")
    assert stops(receiver) == [bytes((number, Program.BEFORE_BED, 1))]
    assert not receiver.running
    assert all(state(ctrl)[s.temperature] == "off" for s in chosen)


async def test_a_program_that_ends_by_itself_is_shown_as_off():
    ctrl, _, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "max_heat")
    number = next(iter(receiver.running))
    # Someone else's report under a reused number changes nothing.
    report(ctrl, program(number, Program.WAVE, wire.ENDED, 0, 300, 0))
    assert state(ctrl)[LEFT.temperature] == "max_heat"
    report(ctrl, program(number, Program.MAX_HEAT, wire.ENDED, 0, 7200, 0))
    receiver.running.clear()
    # The mattress's list confirms the end.
    assert state(ctrl)[LEFT.temperature] is None and state(ctrl)[RIGHT.temperature] == "off"
    await ask_again(ctrl)
    assert state(ctrl)[LEFT.temperature] == state(ctrl)[LEFT.program] == "off"
    assert not ctrl._settle_timer
    assert len(starts(receiver)) == 1


async def test_heating_is_never_repeated_after_a_reconnect():
    ctrl, _, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "max_heat")
    await ctrl.stop_notify()
    receiver.running.clear()
    receiver.sent.clear()
    again, _, _ = await bed(receiver=receiver)
    assert [op for op, _ in receiver.sent] == [50, 46, 36, 36, 42]
    assert state(again)[LEFT.temperature] == "off"
    # A program still running is shown, and only the user can stop it.
    receiver.start(lambda *_: None, Program.HEAT, 0, 7200)
    await again.stop_notify()
    receiver.sent.clear()
    third, _, _ = await bed(receiver=receiver)
    assert state(third)[LEFT.temperature] == "heat" and not starts(receiver)
    await third.set_temperature(Side.LEFT, "off")
    assert not receiver.running


async def test_off_finds_a_program_the_mattress_did_not_announce():
    ctrl, _, receiver = await bed()
    receiver.quiet = True
    await ctrl.set_temperature(Side.LEFT, "max_heat")
    assert state(ctrl)[LEFT.temperature] == "max_heat"
    receiver.sent.clear()
    await ctrl.set_temperature(Side.LEFT, "off")
    assert [op for op, _ in receiver.sent] == [46, 45, 46] and not receiver.running
    assert state(ctrl)[LEFT.temperature] == "off"


async def test_off_after_a_lost_start_does_not_claim_success(short_off):
    ctrl, _, receiver = await bed()
    receiver.quiet = True
    answer = receiver._answer

    def vanish(op, data, notify, later):
        result = answer(op, data, notify, later)
        later.clear()
        return result

    receiver._answer = vanish
    await ctrl.set_temperature(Side.LEFT, "heat")
    with raises_key("bryte_program_unreported"):
        await ctrl.set_temperature(Side.LEFT, "off")
    # The timer then shows what the mattress runs.
    await ask_again(ctrl, late=True)
    assert state(ctrl)[LEFT.temperature] == "off" and not ctrl._started
    await ctrl.set_temperature(Side.LEFT, "off")


async def test_off_waits_for_the_number_of_a_late_start():
    ctrl, _, receiver = await bed()
    answer = unlisted(receiver)
    await ctrl.set_temperature(Side.LEFT, "max_heat")
    listed = receiver._answer
    queries = 0

    def later(op, *args):
        nonlocal queries
        queries += op == 46
        return (answer if queries > 2 else listed)(op, *args)

    receiver._answer = later
    await ctrl.set_temperature(Side.LEFT, "off")
    assert queries == 4 and not receiver.running and state(ctrl)[LEFT.temperature] == "off"


async def test_off_stops_a_known_and_an_unannounced_program():
    ctrl, _, receiver = await bed()
    receiver.start(lambda *_: None, Program.OVERNIGHT, 0, 0)
    await ctrl.refresh()
    receiver.start(lambda *_: None, Program.BOOST, 0, 0, b"\x01")
    receiver.start(lambda *_: None, Program.HEAT, 1, 7200)
    await ctrl.set_temperature(Side.LEFT, "off")
    assert [row[0] for row in receiver.running.values()] == [Program.HEAT]


async def test_a_query_drops_a_program_whose_end_was_missed():
    ctrl, _, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "heat")
    receiver.running.clear()
    respond = receiver.respond

    def newer(action, uuid, data, now_ms, notify):
        if action == "write" and data[0] == 46:
            for frame in packets(20, 9, program(99, Program.COOL, wire.RUNNING, 1, 7200, 7200)):
                notify(receiver.broadcast, frame)
        return respond(action, uuid, data, now_ms, notify)

    receiver.respond = newer
    await ctrl.refresh()
    assert state(ctrl)[LEFT.temperature] == "off"
    # What the mattress reported during the query stays.
    assert state(ctrl)[RIGHT.temperature] == "cool"


async def test_an_end_right_after_the_list_is_not_undone():
    ctrl, _, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "heat")
    respond = receiver.respond

    def end_after_reply(action, uuid, data, now_ms, notify):
        result = respond(action, uuid, data, now_ms, notify)
        if action == "write" and data[0] == 46:
            for number in tuple(receiver.running):
                receiver.end(notify, number)
        return result

    receiver.respond = end_after_reply
    await ctrl.refresh()
    assert not receiver.running and state(ctrl)[LEFT.temperature] is None
    receiver.respond = respond
    await ask_again(ctrl)
    assert state(ctrl)[LEFT.temperature] == "off"


async def test_off_stops_a_replacement_with_the_same_number():
    ctrl, _, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "heat")
    number = next(iter(receiver.running))
    respond = receiver.respond
    replaced = False

    def replace_once(action, uuid, data, now_ms, notify):
        nonlocal replaced
        result = respond(action, uuid, data, now_ms, notify)
        if action == "write" and data[0] == 45 and not replaced:
            replaced = True
            receiver.running[number] = (Program.HEAT, 0, 7200, b"")
        return result

    receiver.respond = replace_once
    await ctrl.set_temperature(Side.LEFT, "off")
    assert len(stops(receiver)) == 2 and not receiver.running


async def test_off_retries_a_refused_stop():
    ctrl, _, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "heat")
    stop, refusals = receiver._stop, iter((6, 6))
    receiver._stop = lambda *args: next(refusals, None) or stop(*args)
    await ctrl.set_temperature(Side.LEFT, "off")
    assert len(stops(receiver)) == 3 and not receiver.running


async def test_a_malformed_list_changes_nothing():
    ctrl, _, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "heat")
    respond = receiver.respond

    def single_frame(action, uuid, data, now_ms, notify):
        if action != "write" or data[0] != 46:
            return respond(action, uuid, data, now_ms, notify)
        reply = respond(action, uuid, data, now_ms, lambda *_: None)
        notify(receiver.reply, bytes((46, data[1], 1, 1)).ljust(20, b"\0"))
        return reply

    receiver.respond = single_frame
    with raises_key("bryte_reply"):
        await ctrl.refresh()
    assert state(ctrl)[LEFT.temperature] == "heat"


async def test_a_stopped_check_forgets_its_result_when_another_refuses(short_off):
    ctrl, _, receiver = await bed()
    await ctrl.check(Program.CHECK_CLIMATE)
    await ctrl.check(Program.CHECK_SENSORS)
    assert state(ctrl)[CHECK_PROBLEMS] == ["Left heater", "Left lower sleeper temperature"]
    stop = receiver._stop
    receiver._stop = lambda data, notify: (
        6 if data[1] == Program.CHECK_SENSORS else stop(data, notify)
    )
    with raises_key("bryte_reply"):
        await ctrl.stop_checks()
    assert state(ctrl)[CHECK_PROBLEMS] == ["Left lower sleeper temperature"]


async def test_a_program_first_listed_at_the_deadline_is_still_stopped(monkeypatch):
    ctrl, _, receiver = await bed()
    monkeypatch.setattr(bryte_sleep, "STOP_DEADLINE", 0)
    receiver.start(lambda *_: None, Program.HEAT, 0, 7200)
    await ctrl.set_temperature(Side.LEFT, "off")
    assert not receiver.running and len(stops(receiver)) == 1


async def test_off_needs_a_new_list_after_the_last_stop():
    ctrl, _, receiver = await bed()
    receiver.start(lambda *_: None, Program.HEAT, 0, 7200)
    number = next(iter(receiver.running))
    respond, replacements = receiver.respond, iter((1,))

    def replace_quietly(action, uuid, data, now_ms, notify):
        result = respond(action, uuid, data, now_ms, notify)
        if action == "write" and data[0] == 45 and next(replacements, None):
            receiver.running[number] = (Program.HEAT, 0, 7200, b"")
        return result

    receiver.respond = replace_quietly
    await ctrl.set_temperature(Side.LEFT, "off")
    assert not receiver.running and len(stops(receiver)) == 2


async def test_a_lost_answer_does_not_hold_back_the_other_side(monkeypatch):
    ctrl, _, receiver = await bed()
    monkeypatch.setattr(bryte_sleep, "STOP_REPLY_TIMEOUT", 0.02)
    for side in (0, 1):
        receiver.start(lambda *_: None, Program.HEAT, side, 7200)
    respond, silent = receiver.respond, iter((1,))

    def lose_first(action, uuid, data, now_ms, notify):
        if action == "write" and data[0] == 45 and next(silent, None):
            receiver._next_tx = data[1] % 250 + 1
            return b""
        return respond(action, uuid, data, now_ms, notify)

    receiver.respond = lose_first
    await ctrl.stop_all()
    assert not receiver.running and state(ctrl)[RIGHT.temperature] == "off"


async def test_off_is_not_confirmed_while_the_program_stays_listed(short_off):
    ctrl, _, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "heat")
    receiver.end = lambda *_: None
    with raises_key("bryte_program_unreported"):
        await ctrl.set_temperature(Side.LEFT, "off")
    assert state(ctrl)[LEFT.temperature] == "heat"


async def test_the_placeholder_needs_an_answered_query(short_off):
    ctrl, _, receiver = await bed()
    receiver.quiet = True
    receiver.start(lambda *_: None, Program.WAVE, 1, 900, bryte_sleep.WAVE_SHAPE)
    await ctrl.set_wave(Side.LEFT, "5")
    receiver.refuse = {46}
    with raises_key("bryte_reply"):
        await ctrl.set_wave(Side.LEFT, "off")
    assert not stops(receiver) and len(receiver.running) == 2


async def test_an_end_on_one_side_keeps_the_same_number_on_the_other():
    ctrl, _, _ = await bed()
    report(ctrl, program(9, Program.HEAT, wire.RUNNING, 1, 7200, 7000))
    report(ctrl, program(9, Program.HEAT, wire.ENDED, 0, 7200, 0))
    assert state(ctrl)[RIGHT.temperature] == "heat"


async def test_the_placeholder_never_stops_the_other_sides_wave(short_off):
    ctrl, _, receiver = await bed()
    await ctrl.set_wave(Side.RIGHT, "20")
    unlisted_left = receiver._answer
    receiver.quiet = True

    def right_only(op, data, notify, later):
        status, body = unlisted_left(op, data, notify, later)
        if op == 46:
            body = b"".join(
                program(n, code, 3, side, seconds, seconds, extra)
                for n, (code, side, seconds, extra) in receiver.running.items()
                if side == 1
            )
        return status, body

    receiver._answer = right_only
    await ctrl.set_wave(Side.LEFT, "5")
    with raises_key("bryte_program_unreported"):
        await ctrl.set_wave(Side.LEFT, "off")
    assert not stops(receiver) and len(receiver.running) == 2


async def test_cancelled_start_can_still_be_stopped():
    ctrl, _, receiver = await bed()
    respond = receiver.respond

    def cancel_on_start(action, uuid, data, now_ms, notify):
        if action == "write" and data[0] == 44 and data[2] == 1:
            ctrl._coordinator.cancel_command.set()
            receiver.quiet = True
        return respond(action, uuid, data, now_ms, lambda *_: None)

    receiver.respond = cancel_on_start
    with pytest.raises(asyncio.CancelledError):
        await ctrl.set_temperature(Side.LEFT, "max_heat")
    receiver.respond = respond
    ctrl._coordinator.cancel_command.clear()
    assert receiver.running
    await ctrl.set_temperature(Side.LEFT, "off")
    assert not receiver.running


async def test_a_refused_start_is_reported_and_not_shown():
    ctrl, _, receiver = await bed()
    receiver.refuse = {44}
    with raises_key("bryte_reply"):
        await ctrl.set_temperature(Side.LEFT, "heat")
    assert state(ctrl)[LEFT.temperature] == "off"


async def test_a_refused_stop_does_not_leave_the_other_program_running(short_off):
    ctrl, _, receiver = await bed()
    receiver.start(lambda *_: None, Program.OVERNIGHT, 0, 0)
    await ctrl.refresh()
    await ctrl.set_boost(Side.LEFT, "warmer")
    stop = receiver._stop
    receiver._stop = lambda data, notify: 6 if data[1] == Program.BEFORE_BED else stop(data, notify)
    with raises_key("bryte_reply"):
        await ctrl.set_temperature(Side.LEFT, "off")
    assert [row[0] for row in receiver.running.values()] == [Program.BOOST]


async def test_overnight_boost_and_stop_everything():
    ctrl, _, receiver = await bed()
    with raises_key("bryte_overnight_only"):
        await ctrl.set_boost(Side.RIGHT, "warmer")
    receiver.night = True
    await ctrl.refresh()
    assert state(ctrl)[RIGHT.program] == "overnight"
    # Off stays selectable while a program other than a manual level runs.
    assert state(ctrl)[RIGHT.temperature] is None
    await ctrl.set_boost(Side.RIGHT, "warmer")
    assert starts(receiver) == [bytes((1, Program.BOOST, 0, 0, 1, 1))]
    assert state(ctrl)[RIGHT.boost] == "warmer"
    assert state(ctrl)[RIGHT.program] == "overnight_warmer"
    boost = next(n for n, row in receiver.running.items() if row[0] == Program.BOOST)
    await ctrl.set_boost(Side.RIGHT, "cooler")
    assert stops(receiver) == [bytes((boost, Program.BEFORE_BED, 1))]
    assert state(ctrl)[RIGHT.boost] == "cooler" and state(ctrl)[LEFT.boost] == "off"
    await ctrl.set_boost(Side.RIGHT, "off")
    assert state(ctrl)[RIGHT.program] == "overnight"
    receiver.night = False
    await ctrl.set_wave(Side.LEFT, "10")
    receiver.sent.clear()
    await ctrl.stop_all()
    assert not receiver.running
    assert sorted(data[1:3] for data in stops(receiver)) == [b"\x01\0", b"\x0c\x01", b"\x0c\x01"]


async def test_wake_programs_stop_through_todays_task():
    ctrl, _, receiver = await bed()
    receiver.start(lambda *_: None, Program.WAKE_CLIMATE, 0, 1200)
    receiver.start(lambda *_: None, Program.WAKE_WAVE, 0, 600)
    await ctrl.refresh()
    assert state(ctrl)[LEFT.program] == "wake" and state(ctrl)[LEFT.motion] == "wake_wave"
    receiver.sent.clear()
    await ctrl.set_temperature(Side.LEFT, "off")
    assert [(op, data[:2]) for op, data in receiver.sent if op != 46] == [(55, b"\0\x01")]
    buttons = {spec.key: spec for spec in ctrl.controller_button_specs}
    await buttons["bryte_right_skip_wake"].press_fn(ctrl)
    assert receiver.sent[-1][1][:2] == b"\x01\x01"


@pytest.mark.parametrize("minutes", bryte_sleep.WAVE_MINUTES)
async def test_wave_lengths_and_stop(hass, minutes):
    ctrl, _, receiver = await bed()
    select = {spec.key: spec for spec in ctrl.controller_select_specs}[RIGHT.wave]
    await select.select_fn(ctrl, str(minutes))
    assert starts(receiver) == [bytes((1, 1)) + (minutes * 60).to_bytes(2) + b"\x02\x28\x03"]
    assert state(ctrl)[RIGHT.wave] == str(minutes) and state(ctrl)[LEFT.wave] == "off"
    assert state(ctrl)[RIGHT.remaining] == minutes * 60
    with raises_key("bryte_busy"):
        await ctrl.adjust(Side.LEFT, [40] * 8)
    number = next(iter(receiver.running))
    await select.select_fn(ctrl, "off")
    assert stops(receiver) == [bytes((number, 1, 0))] and not receiver.running
    call = register(hass, ctrl)
    await call("control", surface="both", action="wave", minutes=minutes)
    assert starts(receiver)[-1][0] == Side.BOTH
    for fields in ({"action": "wave"}, {"action": "heat", "minutes": 10}, {"action": "wave", "minutes": 7}):
        with raises_key("bryte_wave_minutes"):
            await call("control", **fields)


async def test_an_unreported_wave_stops_with_the_placeholder_number():
    ctrl, _, receiver = await bed()
    unlisted(receiver)
    await ctrl.set_wave(Side.LEFT, "5")
    with raises_key("bryte_busy"):
        await ctrl.adjust(Side.RIGHT, [40] * 8)
    await ctrl.set_wave(Side.LEFT, "off")
    assert stops(receiver) == [b"\xff\x01\0"] and not receiver.running
    assert state(ctrl)[LEFT.wave] == "off"


# Each step of the app's firmware list, on both sides of it.
@pytest.mark.parametrize(
    ("firmware", "levels", "resume", "neutral", "high"),
    [
        (b"0.9.9", False, False, False, False),
        (b"1.0", True, False, False, False),
        (b"1.0.4", True, False, False, False),
        (b"1.0.5", True, True, False, False),
        (b"1.0.6", True, True, True, False),
        (b"1.0.12", True, True, True, False),
        (b"1.0.13", True, True, True, True),
    ],
)
async def test_firmware_steps(firmware, levels, resume, neutral, high):
    ctrl, _, receiver = await bed(firmware)
    selects = {spec.key: spec for spec in ctrl.controller_select_specs}
    offered = selects[LEFT.temperature].options
    assert offered == (("off", *bryte_sleep.LEVELS) if levels else ("off", "automatic"))
    boost = selects[LEFT.boost].available_fn
    assert boost and boost(ctrl) is levels
    assert ("neutral" in selects[LEFT.before_bed].options) is neutral
    assert ("high" in selects[LEFT.overnight_level].options) is high
    before = len(receiver.sent)
    refused = [(ctrl.set_temperature, "automatic" if levels else "heat")]
    refused += [] if levels else [(ctrl.set_boost, "warmer")]
    refused += [] if neutral else [(ctrl.set_before_bed, "neutral")]
    refused += [] if high else [(ctrl.set_overnight_level, "high")]
    for action, option in refused:
        with raises_key("bryte_feature"):
            await action(Side.LEFT, option)
    assert len(receiver.sent) == before
    receiver.start(lambda *_: None, Program.POOR_AIR, 2, 0)
    if resume:
        await ctrl.resume_temperature()
        assert stops(receiver)[-1][1:] == bytes((Program.POOR_AIR, 1))
    else:
        with raises_key("bryte_feature"):
            await ctrl.resume_temperature()
    if not levels:
        await ctrl.set_temperature(Side.LEFT, "automatic")
        assert starts(receiver)[-1] == bytes((0, Program.MANUAL, 0, 0, 0))
        assert state(ctrl)[LEFT.temperature] == "automatic"


async def test_poor_air_blocks_heating_until_it_is_resumed():
    ctrl, _, receiver = await bed()
    receiver.poor_air = True
    await ctrl.refresh()
    assert state(ctrl)[LEFT.program] == "poor_air"
    with raises_key("bryte_poor_air"):
        await ctrl.set_temperature(Side.LEFT, "heat")
    assert not starts(receiver)
    button = {b.key: b for b in ctrl.controller_button_specs}["bryte_resume_temperature"]
    await button.press_fn(ctrl)
    with raises_key("bryte_air_clear"):
        await button.press_fn(ctrl)
    await ctrl.set_temperature(Side.LEFT, "heat")
    assert starts(receiver)


async def test_firmness_previews_and_saves(hass):
    ctrl, _, receiver = await bed()
    assert state(ctrl)[LEFT.firmness] == 20 and state(ctrl)[LEFT.contour] == "soft"
    selects = {spec.key: spec for spec in ctrl.controller_select_specs}
    await selects[LEFT.contour].select_fn(ctrl, "sitting")
    assert receiver.sent[-1] == (22, bytes((0, 1, 30, 40, 50, 60, 50, 40, 30, 20, 1)) + bytes(5))
    number = {spec.key: spec for spec in ctrl.controller_number_specs}[LEFT.firmness]
    await number.set_fn(ctrl, 50)
    assert receiver.preview[0] == bytes((40, 50, 60, 70, 60, 50, 40, 30))
    assert state(ctrl)[LEFT.contour] is None
    call = register(hass, ctrl)
    zones = [10, 20, 30, 40, 50, 60, 70, 80]
    before = len(receiver.sent)
    for mode in ("save", "restore"):
        with raises_key("confirmation_required"):
            await call("firmness", mode=mode, zones=zones)
    assert len(receiver.sent) == before
    await call("firmness", mode="restore", confirmed=True)
    assert receiver.sent[-1][1][:11] == bytes((0, 1, 20, 23, 0, 55, 0, 40, 15, 10, 1))
    await call("firmness", surface="both", mode="save", zones=zones, confirmed=True)
    assert receiver.sent[-1][1][:11] == bytes((2, 1, *zones, 0))
    assert receiver.settings[1, 14] == bytes(zones) and state(ctrl)[RIGHT.firmness] == 45
    with raises_key("bryte_feature"):
        await call("firmness", mode="equalize", target=50, confirmed=True)
    receiver.settings[0, 1] = b"\x02"
    await ctrl.refresh()
    with raises_key("bryte_coils_off"):
        await ctrl.adjust(Side.LEFT, zones)


async def test_every_switch_and_setting_reaches_its_value():
    ctrl, _, receiver = await bed()
    expected = {
        "sleep_tracking": (2, 2, 1), "sleep_assist": (16, 1, 2), "wake": (15, 1, 2),
        "overnight": (12, 1, 2), "wake_warming": (13, 1, 2), "wake_wave": (10, 2, 1),
    }
    assert len(ctrl.controller_switch_specs) == 12
    for spec in ctrl.controller_switch_specs:
        _, side, name = spec.key.split("_", 2)
        key, on, off = expected[name]
        for enabled, value in ((True, on), (False, off)):
            await spec.set_fn(ctrl, enabled)
            assert receiver.sent[-1] == (23, bytes((side == "right", key, 1, value)))
            assert state(ctrl)[spec.key] is enabled
    selects = {spec.key: spec for spec in ctrl.controller_select_specs}
    for surface, side in ((LEFT, 0), (RIGHT, 1)):
        for option, value in (("warm", 1), ("cool", 2), ("neutral", 4), ("off", 3)):
            await selects[surface.before_bed].select_fn(ctrl, option)
            # One byte with the value, not that many zero bytes.
            assert receiver.sent[-1] == (23, bytes((side, 9, 1, value)))
        for option, value in (("low", 1), ("medium", 2), ("high", 4)):
            await selects[surface.overnight_level].select_fn(ctrl, option)
            assert receiver.sent[-1] == (23, bytes((side, 17, 1, value)))
            assert state(ctrl)[surface.overnight_level] == option


async def test_settings_are_read_back_and_followed():
    ctrl, _, receiver = await bed()
    current = state(ctrl)
    assert current[LEFT.switches[Setting.PRIVACY]] is True
    assert current[LEFT.switches[Setting.WAKE_WARMING]] is False
    assert LEFT.switches[Setting.OVERNIGHT] not in current
    assert (current[RIGHT.before_bed], current[RIGHT.overnight_level]) == ("off", "low")
    for frame in packets(15, 3, bytes.fromhex("0002010101090104020c01010110010000110104")):
        ctrl._broadcast(frame)
    assert current[LEFT.switches[Setting.PRIVACY]] is False
    assert current[RIGHT.before_bed] == "neutral"
    assert current[LEFT.switches[Setting.OVERNIGHT]] is True
    assert current[RIGHT.switches[Setting.OVERNIGHT]] is True
    assert current[RIGHT.switches[Setting.SLEEP_ASSIST]] is False
    assert current[LEFT.overnight_level] == "high"


async def test_preferences(hass):
    ctrl, _, receiver = await bed()
    call = register(hass, ctrl)
    before = len(receiver.sent)
    with raises_key("confirmation_required"):
        await call("preferences", surface="both", bed_name="Bed")
    with raises_key("bryte_whole"):
        await call("preferences", bed_name="Bed", confirmed=True)
    for fields in ({"profile": "A", "privacy": True}, {"offset": 5}, {"adaptive": True}):
        with raises_key("bryte_feature"):
            await call("preferences", confirmed=True, **fields)
    with raises_key("bryte_preferences"):
        await call("preferences", days=[{"day": 1}], confirmed=True)
    assert len(receiver.sent) == before
    await call("preferences", surface="both", bed_name="Sjøseng", time_zone="UTC", confirmed=True)
    # The whole name, not one byte less for each letter outside ASCII.
    assert receiver.system[4].decode() == "Sjøseng" and receiver.system[2] == b"UTC"
    await call(
        "preferences",
        privacy=True,
        wake_assist=False,
        wake_surface="wave",
        days=[{"day": 7, "wake": 540}, {"day": 1, "wake": 420, "bed": 1350}],
        confirmed=True,
    )
    assert receiver.sent[-1] == (
        23,
        bytes.fromhex("0003060101a407021c 000403010546 00020101 000f0102 000a0102"),
    )
    assert state(ctrl)[LEFT.switches[Setting.PRIVACY]] is False


async def test_bed_checks_ask_first_and_name_the_problem(hass):
    ctrl, _, receiver = await bed()
    call = register(hass, ctrl)
    for action in ("check_sensors", "check_air", "check_temperature"):
        with raises_key("confirmation_required"):
            await call("control", surface="both", action=action)
        with raises_key("bryte_whole"):
            await call("control", action=action, confirmed=True)
    assert not starts(receiver) and state(ctrl)[CHECK] == "idle"
    await call("control", surface="both", action="check_air", confirmed=True)
    assert starts(receiver) == [bytes((2, Program.CHECK_AIR, 1, 14, 0))]
    assert state(ctrl)[CHECK] == "running"
    receiver.end(lambda _, frame: ctrl._broadcast(frame), next(iter(receiver.running)))
    assert state(ctrl)[CHECK] == "passed" and state(ctrl)["tests"] == 50
    await call("control", surface="both", action="check_temperature", confirmed=True)
    receiver.end(lambda _, frame: ctrl._broadcast(frame), next(iter(receiver.running)))
    assert state(ctrl)[CHECK] == "problem"
    assert state(ctrl)[CHECK_PROBLEMS] == ["Left heater"]
    await call("control", surface="both", action="check_sensors", confirmed=True)
    number = next(iter(receiver.running))
    await call("control", surface="both", action="stop_checks")
    assert stops(receiver)[-1] == bytes((number, Program.CHECK_SENSORS, 1))
    assert not receiver.running and state(ctrl)[CHECK] != "running"


async def test_maintenance_asks_first_and_forgets_what_it_erased(hass):
    ctrl, _, receiver = await bed()
    call = register(hass, ctrl)
    ctrl._coordinator.hass.async_create_task = lambda action: action.close()
    before = len(receiver.sent)
    for action in ("restart", "reset_side", "reset"):
        with raises_key("confirmation_required"):
            await call("control", surface="both", action=action)
    assert len(receiver.sent) == before
    await call("control", surface="both", action="restart", confirmed=True)
    assert receiver.sent[-1][0] == 25 and receiver.sent[-1][1][0] == 3
    await call("control", surface="right", action="reset_side", confirmed=True)
    assert receiver.sent[-1][0] == 53 and receiver.sent[-1][1][0] == 1
    assert state(ctrl)[RIGHT.firmness] is None and state(ctrl)[LEFT.firmness] == 20
    await call("control", surface="both", action="reset", confirmed=True)
    assert receiver.sent[-1][0] == 56 and state(ctrl)[LEFT.firmness] is None
    with raises_key("bryte_no_saved"):
        await call("firmness", mode="restore", confirmed=True)


async def test_side_change_rereads_and_a_late_report_touches_nothing():
    ctrl, client, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "heat")
    receiver.running.clear()
    tasks = []
    ctrl._coordinator.hass.async_create_task = tasks.append
    ctrl._broadcast(bytes((25, 1)))
    # Nothing is off before the mattress has listed its programs again.
    assert state(ctrl)[LEFT.temperature] is None
    receiver.sent.clear()
    await tasks.pop()
    assert state(ctrl)[LEFT.temperature] == "off"
    assert [op for op, _ in receiver.sent] == [46, 36, 36, 42]
    callback = client._subscribers[client.active[receiver.broadcast]][1]
    await ctrl.stop_notify()
    callback(None, bytes((25, 1)))
    assert not tasks and not ctrl._settle_timer


async def test_a_failed_startup_read_keeps_the_controls():
    ctrl, _, receiver = await bed(connected=False)
    receiver.refuse = {36}
    await connect(ctrl)
    assert ctrl.protocol_diagnostics["refresh_failed"]
    await ctrl.set_temperature(Side.RIGHT, "cool")
    receiver.refuse = set()
    await ctrl.refresh()
    assert "refresh_failed" not in ctrl.protocol_diagnostics


async def test_private_readings_start_disabled_and_are_masked_in_captures(hass):
    ctrl, client, receiver = await bed()
    assert state(ctrl)[LEFT.occupancy] == "occupied" and state(ctrl)[RIGHT.occupancy] == "moving"
    assert state(ctrl)[LEFT.pressures[7]] == 0.85
    private = {s for side in SLEEP.values() for s in (side.occupancy, *side.pressures)}
    specs = [s for s in ctrl.controller_state_sensor_specs if s.state_key in private]
    assert len(specs) == 18 and not any(s.entity_registry_enabled_default for s in specs)
    runner = BLEDiagnosticRunner(hass, client.address, capture_duration=0)
    runner._client = client
    for uuid in (receiver.reply, receiver.broadcast, receiver.writer):
        await runner._handle_notification(uuid, b"SYNTHETIC")
    assert [item.data_hex for item in runner._notifications] == [REDACTED] * 3
    record = {"service_data": {bryte_sleep.SERVICE: "0011223344"}}
    for process in (redact_bundle, redact_data):
        assert process(record) == {"service_data": {bryte_sleep.SERVICE: REDACTED}}


async def test_each_generation_refuses_the_others_actions(hass):
    ctrl, _, receiver = await bed()
    call = register(hass, ctrl)
    before = len(receiver.sent)
    for action in ("package", "bed_info", "occupied", "rebalance"):
        with raises_key("bryte_feature"):
            await call("control", action=action, confirmed=True)
    with raises_key("bryte_feature"):
        await call("timeline", operation="start", content_id="A", timeline="[]")
    with raises_key("bryte_feature"):
        await call("timeline", operation="stop")
    with raises_key("bryte_feature"):
        await ctrl.play(Side.LEFT, "A", 1, "[]")
    assert len(receiver.sent) == before
    newer, _, balance = await balance_bed()
    await connect_balance(newer)
    OPEN.append(newer)
    before = len(balance.sent)
    for action in ("max_heat", "warmer", "temperature_off", "resume_temperature", "stop_checks"):
        with raises_key("bryte_feature"):
            await newer.control(Side.LEFT, action)
    assert len(balance.sent) == before


@pytest.mark.parametrize("sid", ["bryte_sleep", "bryte_sleep:early"])
def test_wire_evidence_is_full(sid):
    snapshot = wire_store.load(family="bryte")
    wire_store.require_full(snapshot["scenarios"][sid], snapshot)
    commands = snapshot["scenarios"][sid]["commands"]
    connected = {row[3][:2] for row in commands["connect"]["writes"] if row[2] is True}
    assert connected == {"32", "2e", "24", *(["2a"] if sid == "bryte_sleep" else [])}


async def command(ctrl, action):
    """Run one command as the scheduler does, so that its delivery is tracked."""
    scheduler = DeviceCommandScheduler("Bryte")

    async def execute(context):
        ctrl._coordinator.cancel_command = context.cancel_event
        await action()

    handle = await scheduler.enqueue(CommandIntent(execute, resources=command_resources("x")))
    return await handle.future


def lose_answer(receiver, op, *, then=lambda: None):
    """Let the mattress act on a request whose answer never arrives."""
    respond = receiver.respond

    def respond_quietly(action, uuid, data, now_ms, notify):
        if action != "write" or data[0] != op:
            return respond(action, uuid, data, now_ms, notify)
        result = respond(action, uuid, data, now_ms, lambda *_: None)
        if data[2] == 1:
            then()
        return result

    receiver.respond = respond_quietly
    return respond


@pytest.fixture
def short_answers(monkeypatch):
    exchange = Link.exchange

    async def soon(self, *args, timeout=0.02, **kwargs):
        return await exchange(self, *args, timeout=min(timeout, 0.02), **kwargs)

    monkeypatch.setattr(Link, "exchange", soon)


@pytest.mark.parametrize("save", [False, True])
async def test_firmness_with_a_lost_answer_is_unknown_and_not_built_on(short_answers, save):
    ctrl, _, receiver = await bed()
    respond = lose_answer(receiver, 22)
    with raises_key("bryte_reply"):
        await command(ctrl, lambda: ctrl.adjust(Side.LEFT, [70] * 8, save=save))
    assert state(ctrl)[LEFT.firmness] is None and state(ctrl)[LEFT.contour] is None
    assert receiver.preview[0] == bytes([70] * 8)
    receiver.respond = respond
    await command(ctrl, lambda: ctrl.set_level(Side.LEFT, 30))
    # The next step starts from known zones, never from the ones before the lost answer.
    known = bryte_sleep.FIRMNESS["medium" if save else "soft"]
    assert receiver.preview[0] == bytes(z + 30 - round(sum(known) / 8) for z in known)
    assert state(ctrl)[LEFT.firmness] == 30


async def test_a_preview_replaced_before_its_answer_is_not_built_on():
    ctrl, _, receiver = await bed()
    respond = lose_answer(receiver, 22, then=lambda: ctrl._coordinator.cancel_command.set())
    await command(ctrl, lambda: ctrl.adjust(Side.LEFT, bryte_sleep.FIRMNESS["sitting"]))
    assert receiver.preview[0] == bytes(bryte_sleep.FIRMNESS["sitting"])
    assert state(ctrl)[LEFT.firmness] is None
    receiver.respond = respond
    await command(ctrl, lambda: ctrl.set_level(Side.LEFT, 30))
    assert receiver.preview[0] == bytes(z + 10 for z in bryte_sleep.FIRMNESS["soft"])


async def test_a_refresh_keeps_the_active_preview():
    ctrl, _, receiver = await bed()
    sitting = bryte_sleep.FIRMNESS["sitting"]
    await ctrl.adjust(Side.LEFT, sitting)
    await ctrl.refresh()
    assert state(ctrl)[LEFT.contour] == "sitting" and state(ctrl)[RIGHT.contour] == "soft"
    await ctrl.set_level(Side.LEFT, 50)
    assert receiver.preview[0] == bytes(z + 10 for z in sitting)
    # The saved zones are still the ones to restore.
    await ctrl.firmness(Side.LEFT, "restore")
    assert receiver.preview[0] == bytes(bryte_sleep.FIRMNESS["soft"])
    # Zones saved elsewhere replace the preview on the mattress.
    receiver.settings[0, 14] = bytes([50] * 8)
    await ctrl.refresh()
    assert state(ctrl)[LEFT.contour] == "medium"


async def test_an_uncertain_preview_stays_unknown_after_a_refresh(short_answers):
    ctrl, _, receiver = await bed()
    respond = lose_answer(receiver, 22)
    with raises_key("bryte_reply"):
        await command(ctrl, lambda: ctrl.adjust(Side.LEFT, [70] * 8))
    receiver.respond = respond
    await ctrl.refresh()
    assert state(ctrl)[LEFT.firmness] is None
    await ctrl.adjust(Side.LEFT, [60] * 8, save=True)
    await ctrl.refresh()
    assert state(ctrl)[LEFT.firmness] == 60


async def test_a_lost_start_is_asked_about_again_when_the_query_fails():
    ctrl, _, receiver = await bed()
    unlisted(receiver)
    await ctrl.set_temperature(Side.LEFT, "heat")
    receiver.running.clear()
    receiver.refuse = {46}
    await ask_again(ctrl, late=True)
    assert state(ctrl)[LEFT.temperature] == "heat"
    receiver.refuse = set()
    await ask_again(ctrl)
    assert state(ctrl)[LEFT.temperature] == "off" and not ctrl._settle_timer
    receiver.sent.clear()
    await ctrl.set_temperature(Side.LEFT, "off")
    assert [op for op, _ in receiver.sent] == [46]


async def test_an_unanswered_question_is_asked_a_few_times_and_never_shown_as_off():
    ctrl, _, receiver = await bed()
    unlisted(receiver)
    await ctrl.set_temperature(Side.LEFT, "heat")
    receiver.running.clear()
    receiver.refuse = {46}
    receiver.sent.clear()
    for _ in range(bryte_sleep.MAX_UNANSWERED):
        await ask_again(ctrl, late=True)
    assert len(receiver.sent) == bryte_sleep.MAX_UNANSWERED and not ctrl._settle_timer
    assert state(ctrl)[LEFT.temperature] == "heat"
    # Any later list settles it, also one the user asked for.
    receiver.refuse = set()
    await ctrl.refresh()
    assert state(ctrl)[LEFT.temperature] == "off" and not ctrl._started


async def test_a_recent_start_survives_an_older_list():
    ctrl, _, receiver = await bed()
    unlisted(receiver)
    await ctrl.set_temperature(Side.LEFT, "heat")
    await ctrl.refresh()
    assert state(ctrl)[LEFT.temperature] == "heat" and ctrl._settle_timer


async def test_settings_with_a_lost_answer_are_unknown(short_answers):
    ctrl, _, receiver = await bed()
    lose_answer(receiver, 23)
    tracking = LEFT.switches[Setting.PRIVACY]
    assert state(ctrl)[tracking] is True and state(ctrl)[LEFT.before_bed] == "off"
    for action in (
        lambda: ctrl.set_before_bed(Side.LEFT, "warm"),
        lambda: ctrl.preferences(Side.LEFT, {"privacy": True}),
    ):
        with raises_key("bryte_reply"):
            await command(ctrl, action)
    assert state(ctrl)[LEFT.before_bed] is None and state(ctrl)[tracking] is None
    await ctrl.refresh()
    assert state(ctrl)[LEFT.before_bed] == "warm" and state(ctrl)[tracking] is False


@pytest.mark.parametrize("lost", [False, True])
async def test_a_side_reset_keeps_the_other_sides_programs(short_answers, lost):
    ctrl, _, receiver = await bed()
    await ctrl.set_temperature(Side.RIGHT, "max_heat")
    tasks = []
    ctrl._coordinator.hass.async_create_task = tasks.append
    if lost:
        lose_answer(receiver, 53)
        with raises_key("bryte_reply"):
            await command(ctrl, lambda: ctrl.control(Side.LEFT, "reset_side"))
    else:
        await command(ctrl, lambda: ctrl.control(Side.LEFT, "reset_side"))
    assert state(ctrl)[RIGHT.temperature] == "max_heat" and state(ctrl)[LEFT.firmness] is None
    assert state(ctrl)[RIGHT.firmness] == 20
    await tasks.pop()
    assert state(ctrl)[RIGHT.temperature] == "max_heat"
    assert state(ctrl)[LEFT.temperature] == "off" and state(ctrl)[LEFT.firmness] == 20


async def test_programs_that_share_a_number_do_not_hide_each_other():
    ctrl, _, receiver = await bed()
    report(ctrl, program(9, Program.HEAT, wire.RUNNING, 0, 7200, 7000))
    report(ctrl, program(9, Program.WAVE, wire.RUNNING, 0, 600, 500))
    report(ctrl, program(9, Program.HEAT, wire.RUNNING, 1, 7200, 7000))
    assert state(ctrl)[LEFT.temperature] == state(ctrl)[RIGHT.temperature] == "heat"
    assert state(ctrl)[LEFT.wave] == "10"
    report(ctrl, program(9, Program.WAVE, wire.ENDED, 0, 600, 0))
    report(ctrl, program(9, Program.HEAT, wire.ENDED, 1, 7200, 0))
    assert state(ctrl)[LEFT.temperature] == "heat" and state(ctrl)[LEFT.wave] == "off"
    assert state(ctrl)[RIGHT.temperature] is None


def answer_list(receiver, *rows):
    answer = receiver._answer
    receiver._answer = lambda op, *args: (1, b"".join(rows)) if op == 46 else answer(op, *args)


@pytest.mark.parametrize("status", [1, 2, 3, 4, 6, 7])
async def test_heat_in_the_mattress_list_is_never_shown_as_off(status, short_off):
    ctrl, _, receiver = await bed()
    answer_list(receiver, program(5, Program.MAX_HEAT, status, 0, 7200, 60))
    await ctrl.refresh()
    assert state(ctrl)[LEFT.temperature] == "max_heat" and state(ctrl)[LEFT.program] == "manual"
    # Off cannot succeed either while the list still has it.
    with pytest.raises(ServiceValidationError):
        await ctrl.set_temperature(Side.LEFT, "off")
    assert state(ctrl)[LEFT.temperature] == "max_heat"
    assert state(ctrl)[RIGHT.temperature] == "off"


async def test_a_planned_night_program_does_not_run_yet():
    ctrl, _, receiver = await bed()
    answer_list(receiver, program(5, Program.OVERNIGHT, 1, 0, 0, 0))
    await ctrl.refresh()
    assert state(ctrl)[LEFT.temperature] == state(ctrl)[LEFT.program] == "off"


async def test_a_stopping_report_waits_for_the_end():
    ctrl, _, _ = await bed()
    report(ctrl, program(5, Program.HEAT, wire.RUNNING, 0, 7200, 60))
    report(ctrl, program(5, Program.HEAT, wire.STOPPING, 0, 7200, 60))
    assert state(ctrl)[LEFT.temperature] == "heat" and ctrl._settle_timer
    report(ctrl, program(5, Program.HEAT, wire.ENDED, 0, 7200, 0))
    assert state(ctrl)[LEFT.temperature] is None
    await ask_again(ctrl)
    assert state(ctrl)[LEFT.temperature] == "off" and not ctrl._settle_timer


async def test_an_end_on_one_side_of_a_shared_program_is_checked():
    ctrl, _, _ = await bed()
    report(ctrl, program(5, Program.HEAT, wire.RUNNING, 2, 7200, 60))
    report(ctrl, program(5, Program.HEAT, wire.ENDED, 0, 7200, 0))
    assert state(ctrl)[RIGHT.temperature] == "heat" and ctrl._settle_timer
    await ctrl._settle()
    assert state(ctrl)[RIGHT.temperature] == state(ctrl)[LEFT.temperature] == "off"


@pytest.mark.parametrize("code", bryte_sleep.OTHER_CLIMATE)
async def test_off_covers_every_program_that_heats_or_cools(code):
    ctrl, _, receiver = await bed()
    receiver.start(lambda *_: None, code, 2, 95)
    await ctrl.refresh()
    assert state(ctrl)[LEFT.temperature] is None and state(ctrl)[LEFT.program] == "other"
    await ctrl.set_temperature(Side.LEFT, "off")
    assert stops(receiver)[-1][1:] == bytes((code, 1)) and not receiver.running
    assert state(ctrl)[LEFT.temperature] == "off"


async def test_stop_all_stops_a_running_temperature_check_once():
    ctrl, _, receiver = await bed()
    await ctrl.check(Program.CHECK_CLIMATE)
    await ctrl.stop_all()
    assert len(stops(receiver)) == 1 and not receiver.running


async def test_nothing_is_off_before_the_mattress_listed_its_programs():
    ctrl, _, receiver = await bed(connected=False)
    receiver.start(lambda *_: None, Program.MAX_HEAT, 0, 7200)
    receiver.refuse = {46}
    await connect(ctrl)
    assert ctrl._settle_timer
    report(ctrl, program(3, Program.WAVE, wire.RUNNING, 1, 600, 500))
    for key in (LEFT.temperature, LEFT.program, LEFT.wave, LEFT.boost, LEFT.motion):
        assert state(ctrl)[key] is None
    receiver.refuse = set()
    await ctrl.refresh()
    assert state(ctrl)[LEFT.temperature] == "max_heat" and state(ctrl)[LEFT.wave] == "off"


async def test_a_start_with_a_lost_answer_is_shown_as_running(short_answers):
    ctrl, _, receiver = await bed()
    receiver.quiet = True
    lose_answer(receiver, 44)
    with raises_key("bryte_reply"):
        await ctrl.set_temperature(Side.LEFT, "max_heat")
    assert receiver.running
    assert state(ctrl)[LEFT.temperature] == "max_heat" and state(ctrl)[LEFT.program] == "manual"
    await ctrl.set_temperature(Side.LEFT, "off")
    assert not receiver.running and state(ctrl)[LEFT.temperature] == "off"


async def test_the_newest_level_is_shown():
    ctrl, _, _ = await bed()
    report(ctrl, program(5, Program.MAX_HEAT, wire.RUNNING, 0, 7200, 60))
    report(ctrl, program(6, Program.COOL, wire.RUNNING, 0, 7200, 7200))
    report(ctrl, program(5, Program.MAX_HEAT, wire.RUNNING, 0, 7200, 50))
    assert state(ctrl)[LEFT.temperature] == "cool"


@pytest.mark.parametrize(("side", "other"), [(Side.LEFT, Side.RIGHT), (Side.RIGHT, Side.LEFT)])
async def test_off_on_one_side_leaves_the_other_heating(side, other):
    ctrl, _, receiver = await bed()
    for each in (Side.LEFT, Side.RIGHT):
        await ctrl.set_temperature(each, "max_heat")
    await ctrl.set_temperature(side, "off")
    assert [row[:2] for row in receiver.running.values()] == [(Program.MAX_HEAT, other)]
    assert state(ctrl)[SLEEP[side].temperature] == "off"
    assert state(ctrl)[SLEEP[other].temperature] == "max_heat"


async def test_late_answers_to_off_belong_to_no_later_request(monkeypatch):
    ctrl, _, receiver = await bed()
    monkeypatch.setattr(bryte_sleep, "STOP_REPLY_TIMEOUT", 0.02)
    await ctrl.set_temperature(Side.LEFT, "heat")
    held = []
    respond = receiver.respond

    def delay_first_two(action, uuid, data, now_ms, notify):
        if action != "write" or len(held) >= 2:
            result = respond(action, uuid, data, now_ms, notify)
            if len(held) == 2 and action == "write" and data[0] == 46:
                # An old answer: the stop's, and a list from before the heat was started again.
                for frames in held:
                    for target, frame in frames:
                        notify(target, frame)
                held.append([])
            return result
        frames = []
        held.append(frames)
        result = respond(action, uuid, data, now_ms, lambda t, f: frames.append((t, bytes(f))))
        if data[0] == 46:
            receiver.start(lambda *_: None, Program.HEAT, 0, 7200)
        return result

    receiver.respond = delay_first_two
    await ctrl.set_temperature(Side.LEFT, "off")
    assert stops(receiver)[-1][0] == receiver._number and not receiver.running
    assert state(ctrl)[LEFT.temperature] == "off"


async def test_a_link_lost_during_off_reports_failure_and_lists_again():
    ctrl, client, receiver = await bed()
    await ctrl.set_temperature(Side.LEFT, "max_heat")
    respond = receiver.respond

    def drop(action, uuid, data, now_ms, notify):
        if action == "write" and data[0] == 45:
            ctrl.on_disconnect()
            raise BedNotConnectedError()
        return respond(action, uuid, data, now_ms, notify)

    receiver.respond = drop
    published = len(ctrl._coordinator.controller_state)
    with pytest.raises(BedNotConnectedError):
        await ctrl.set_temperature(Side.LEFT, "off")
    assert state(ctrl)[LEFT.temperature] == "max_heat"
    assert len(ctrl._coordinator.controller_state) == published
    receiver.respond = respond
    again, _, _ = await bed(receiver=receiver)
    assert state(again)[LEFT.temperature] == "max_heat" and not stops(receiver)
    await again.set_temperature(Side.LEFT, "off")
    assert not receiver.running and len(starts(receiver)) == 1


async def test_off_never_moves_to_a_new_link(monkeypatch):
    ctrl, _, receiver = await bed()
    receiver.quiet = True
    await ctrl.set_temperature(Side.LEFT, "max_heat")
    receiver.end = lambda *_: None
    link, sleep = ctrl._link, asyncio.sleep

    async def reconnect(delay):
        await sleep(0)
        if delay == bryte_sleep.STOP_POLL:
            ctrl._link = SimpleNamespace(ready=True, check=lambda: None)

    monkeypatch.setattr("custom_components.adjustable_bed.beds.bryte.sleep.asyncio.sleep", reconnect)
    with pytest.raises(BedNotConnectedError):
        await ctrl.set_temperature(Side.LEFT, "off")
    ctrl._link = link


async def test_two_offs_at_once_stop_both_sides():
    ctrl, _, receiver = await bed()
    for side in (Side.LEFT, Side.RIGHT):
        await ctrl.set_temperature(side, "max_heat")
    scheduler = DeviceCommandScheduler("Bryte")
    selects = {spec.key: spec for spec in ctrl.controller_select_specs}
    writer = asyncio.Lock()
    handles = []
    for surface in (LEFT, LEFT, RIGHT, LEFT):
        spec = selects[surface.temperature]

        async def execute(context, spec=spec):
            async with writer:
                ctrl._coordinator.cancel_command = context.cancel_event
                await spec.select_fn(ctrl, "off")

        handles.append(
            await scheduler.enqueue(
                CommandIntent(
                    execute,
                    resources=command_resources(spec.scheduler_resource),
                    replacement_key=spec.scheduler_resource,
                    cancel_running=spec.cancel_running,
                )
            )
        )
        await asyncio.sleep(0)
    await asyncio.gather(*(handle.future for handle in handles), return_exceptions=True)
    assert not receiver.running
    assert state(ctrl)[LEFT.temperature] == state(ctrl)[RIGHT.temperature] == "off"
