"""Sofasis furniture, from discovery to the frames a user sends and the state it reports."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Coroutine
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds import sofasis
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner, CharacteristicInfo
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import (
    BED_TYPE_DISPLAY_NAMES,
    detect_bed_type_detailed,
    detect_new_bed,
)
from custom_components.adjustable_bed.diagnostics import async_get_config_entry_diagnostics
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import sofasis as app
from custom_components.adjustable_bed.redaction import REDACTED
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.sofasis import (
    COMMAND,
    INFO,
    KEYS,
    MAIN,
    SECOND,
    STATUS,
    THIRD,
    UNITS,
    Furniture,
    Motor,
    motors,
)
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import start_new_bed
from tests.test_detection import _make_service_info

BED = const.BED_TYPE_SOFASIS_HOME
ADDRESS = "AA:BB:CC:DD:EE:77"
UNIT_2, UNIT_3 = KEYS[SECOND], KEYS[THIRD]
FWD = '{"t":"MASTER","ch":"MOTOR1","act":"FWD"}'
REV = '{"t":"MASTER","ch":"MOTOR1","act":"REV"}'
STOP = '{"t":"MASTER","ch":"MOTOR1","act":"STOP"}'
LIST = '{"op":"GET_LIST"}'
# The apps' times, scaled down.
RUN_MS, MARGIN_MS, MAX_MS, TRAVEL_MS = 80, 40, 400, 120


def node(mac: str, action: str, **fields: int) -> str:
    return json.dumps({"t": "NODE", "ch": "MOTOR1", "act": action, "mac": mac, **fields}, separators=(",", ":"))


class Link:
    """One Bluetooth connection to the main unit."""

    def __init__(self, home: Home, on_disconnect: Callable[[Any], None]) -> None:
        self.home, self.on_disconnect = home, on_disconnect
        self.is_connected = True
        self.address = ADDRESS
        self.mtu_size = 247
        self.services = FakeServices(case(home.scenario)[1])
        self.listeners: dict[str, Any] = {}

    def _respond(self, action: str, uuid: str, data: bytes = b"") -> bytes:
        now = round(asyncio.get_running_loop().time() * 1000)
        return self.home.furniture.respond(action, uuid, data, now, self.notify)

    def notify(self, uuid: str, data: bytes) -> None:
        if self.is_connected and uuid in self.listeners:
            self.listeners[uuid](MagicMock(), bytearray(data))

    async def read_gatt_char(self, char, **_kwargs) -> bytearray:
        return bytearray(self._respond("read", str(getattr(char, "uuid", char))))

    async def start_notify(self, char, callback, **_kwargs) -> None:
        self.listeners[char.uuid] = callback
        self._respond("subscribe", char.uuid)

    async def stop_notify(self, char) -> None:
        self.listeners.pop(char.uuid, None)

    async def write_gatt_char(self, char, data, response) -> None:
        assert char.uuid == COMMAND
        assert response is ("write" in char.properties)
        if not self.is_connected:
            raise BleakError("Not connected")
        if (error := self.home.refuse(json.loads(data))) is not None:
            raise BleakError(error)
        self.home.links.append(self)
        self._respond("write", char.uuid, bytes(data))
        self.home.wrote.set()

    def drop(self) -> None:
        self._respond("disconnect", "-")
        self.is_connected = False
        self.on_disconnect(self)

    async def disconnect(self) -> None:
        if self.is_connected:
            self.drop()


class Home:
    """The furniture and Home Assistant's side of it, across every connection."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.scenario = "sofasis_home"
        self.furniture = Furniture(Motor(MAIN, travel_ms=TRAVEL_MS))
        self.links: list[Link] = []
        self.link: Link | None = None
        self.wrote = asyncio.Event()
        self.refuse: Callable[[dict[str, Any]], str | None] = lambda _frame: None
        self.entry: MockConfigEntry | None = None

    async def connect(self, *_args, disconnected_callback, **_kwargs) -> Link:
        self.link = Link(self, disconnected_callback)
        return self.link

    async def setup(self, *units: Motor, older: bool = False) -> None:
        for unit in units:
            unit.travel_ms = TRAVEL_MS
        if units:
            self.furniture = Furniture(*units, reports_ends=not older)
        self.scenario = "sofasis_home:older" if older else "sofasis_home"
        self.entry = MockConfigEntry(
            domain=DOMAIN, title="Sofa", unique_id=ADDRESS,
            data={
                CONF_ADDRESS: ADDRESS, CONF_NAME: "Sofa", const.CONF_BED_TYPE: BED,
                const.CONF_MOTOR_COUNT: 1, const.CONF_HAS_MASSAGE: False,
                const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_PREFERRED_ADAPTER: "auto",
            },
        )
        self.entry.add_to_hass(self.hass)
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()
        # Connecting reads and asks for the list. It never changes the main unit's units.
        assert set(self.frames) == {LIST}
        self.frames.clear()

    @property
    def frames(self) -> list[str]:
        return self.furniture.frames

    @property
    def runtime(self) -> Any:
        assert self.entry is not None
        return entry_runtime(self.hass, self.entry.entry_id)

    def entity(self, domain: str, key: str) -> str:
        found = er.async_get(self.hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
        assert found is not None
        return found

    def state(self, key: str) -> str:
        state = self.hass.states.get(self.entity("cover", key))
        assert state is not None
        return state.state

    async def act(self, service: str, key: str = app.MAIN) -> None:
        await self.hass.services.async_call(
            "cover", f"{service}_cover", {"entity_id": self.entity("cover", key)}, blocking=True
        )

    async def refresh(self) -> None:
        await self.runtime.async_execute_controller_command(
            lambda controller: controller.async_refresh_diagnostics()
        )
        await self.hass.async_block_till_done()

    async def moving(self, frame: str) -> None:
        async with asyncio.timeout(3):
            while frame not in self.frames:
                self.wrote.clear()
                await self.wrote.wait()

    def event(self, name: str, mac: str, **fields: Any) -> None:
        assert self.link is not None
        self.link.notify(STATUS, json.dumps({"ev": name, "mac": mac, **fields}).encode())

    async def start(self, coroutine: Coroutine[Any, Any, Any], frame: str) -> asyncio.Task[Any]:
        task = asyncio.create_task(coroutine)
        await self.moving(frame)
        return task


@pytest.fixture
def home(hass, mock_coordinator_connected, monkeypatch) -> Home:
    receiver = Home(hass)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        AsyncMock(side_effect=receiver.connect),
    )
    for name, value in (
        ("RUN_MS", RUN_MS), ("STOP_MARGIN_MS", MARGIN_MS), ("MAX_RUN_MS", MAX_MS), ("RETRY_S", 0.001),
    ):
        monkeypatch.setattr(app, name, value)
    return receiver


# Discovery and setup


@pytest.mark.parametrize("name", ["SofasisBLE", "sofasisble-EE01", "SOFASISBLE 2", "SofasisBLE_Living room"])
def test_the_name_in_any_case_is_a_main_unit(name):
    info = _make_service_info(name=name)
    for result in (detect_new_bed(info), detect_bed_type_detailed(info)):
        assert (result.bed_type, result.ambiguous_types) == (BED, None)
        assert result.confidence >= 0.7


@pytest.mark.parametrize("name", ["Sofasis", "Sofasis-N-AA:BB:CC:DD:EE:02", "My SofasisBLE"])
def test_other_names_are_not(name):
    assert detect_new_bed(_make_service_info(name=name)).bed_type != BED


async def test_setup_names_both_apps_and_asks_nothing_about_a_bed(hass):
    assert "Sofasis Home app" in BED_TYPE_DISPLAY_NAMES[BED]
    assert "Sofasis Home Bluetooth" in BED_TYPE_DISPLAY_NAMES[BED]
    assert bed_traits(BED).kind is DeviceKind.SEAT
    assert standalone_only_app(BED)
    # The apps try to pair but carry on without it.
    assert not const.requires_pairing(BED)
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await start_new_bed(flow, "typed", BED, ADDRESS)
    assert form["step_id"] == "finish_settings"
    assert not {str(key) for key in form["data_schema"].schema} & {
        const.CONF_MOTOR_COUNT, const.CONF_HAS_MASSAGE, const.CONF_PROTOCOL_VARIANT,
        const.CONF_MOTOR_PULSE_COUNT,
    }
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "Sofa"})
    saved = finish.call_args.args[0]
    assert (saved[const.CONF_BED_TYPE], saved[const.CONF_MOTOR_COUNT]) == (BED, 1)


async def test_each_unit_is_one_cover_and_nothing_else(hass, home):
    await home.setup(*motors("group"))
    assert home.entry is not None
    rows = er.async_entries_for_config_entry(er.async_get(hass), home.entry.entry_id)
    keys = {(row.domain, row.unique_id.removeprefix(f"{ADDRESS}_")) for row in rows}
    assert {key for domain, key in keys if domain == "cover"} == {app.MAIN, UNIT_2, UNIT_3}
    assert not {domain for domain, _ in keys} & {"light", "number", "switch", "select", "climate"}
    assert not {key for _, key in keys if "preset" in key or "memory" in key or "massage" in key}
    names = {key: hass.states.get(home.entity("cover", key)).name for key in (app.MAIN, UNIT_2, UNIT_3)}
    assert names[app.MAIN].endswith("Main unit")
    assert names[UNIT_2].endswith("Unit 2") and names[UNIT_3].endswith("Unit 3")
    # The card keeps the units apart although they share a name.
    motor = {key: hass.states.get(home.entity("cover", key)).attributes["card_motor"] for key in names}
    assert len(set(motor.values())) == 3


async def test_a_receiver_without_the_service_is_explained():
    controller = sofasis.SofasisController(MagicMock(client=MagicMock(services=None)))
    with pytest.raises(HomeAssistantError) as error:
        await controller.async_on_connect(MagicMock())
    assert error.value.translation_key == "sofasis_service_missing"


async def test_the_firmware_version(hass, home):
    await home.setup()
    registry = er.async_get(hass)
    row = registry.async_get(home.entity("sensor", "sofasis_firmware"))
    assert row is not None and row.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    registry.async_update_entity(row.entity_id, disabled_by=None)
    assert home.entry is not None
    await hass.config_entries.async_reload(home.entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(row.entity_id).state == "1.2.0 (build 34)"


# Movement


async def test_open_and_close_run_to_the_end_the_motor_reports(home):
    await home.setup(*motors("group"))
    assert home.state(app.MAIN) == "closed"
    opening = await home.start(home.act("open"), FWD)
    assert home.state(app.MAIN) == "opening"
    await opening
    assert home.state(app.MAIN) == "open"
    await home.act("close")
    assert home.state(app.MAIN) == "closed"
    await home.act("open", UNIT_2)
    assert (home.state(app.MAIN), home.state(UNIT_2)) == ("closed", "open")
    # The motor stopped by itself, so the apps send no STOP.
    assert home.frames == [FWD, REV, node(SECOND, "FWD")]


async def test_a_unit_that_cannot_notice_its_ends_runs_for_the_apps_time(home):
    await home.setup(*motors("group"))
    await home.act("open", UNIT_3)
    await home.act("close", UNIT_3)
    assert home.frames == [
        node(THIRD, "FWD", dur=RUN_MS), node(THIRD, "REV", dur=RUN_MS),
    ]
    assert home.state(UNIT_3) == "unknown"


async def test_a_main_unit_with_the_older_firmware(hass, home):
    await home.setup(*motors("older"), older=True)
    await home.act("open")
    await home.act("close", UNIT_2)
    assert home.frames == [
        '{"t":"MASTER","ch":"MOTOR1","act":"FWD","dur":80}', node(SECOND, "REV", dur=RUN_MS),
    ]
    assert er.async_get(hass).async_get(home.entity("sensor", "sofasis_firmware")) is not None


async def test_no_movement_outlasts_the_apps_limit(hass, home, monkeypatch):
    await home.setup()
    home.furniture.motors[MAIN].travel_ms = 60_000  # It never reports an end.
    loop = asyncio.get_running_loop()
    for start in (
        home.act("open"),
        home.runtime.async_execute_controller_command(lambda c: c.hold_control("main_open", MAX_MS)),
    ):
        home.furniture.motors[MAIN].position = 0.0
        began = loop.time()
        await start
        assert MAX_MS / 1000 <= loop.time() - began + 0.005 < MAX_MS / 1000 + 0.3
        assert home.frames[-1] == STOP
    for duration in (0, MAX_MS + 1, True):
        with pytest.raises(HomeAssistantError):
            home.runtime.controller.validate_hold_control("main_open", duration)


@pytest.mark.parametrize("ending", ["cover", "button", "caller", "disconnect", "unload"])
async def test_every_ending_sends_stop(hass, home, ending):
    await home.setup(*motors("group"))
    for motor in home.furniture.motors.values():
        motor.travel_ms = 60_000
    move = await home.start(home.act("open", UNIT_2), node(SECOND, "FWD"))
    async with asyncio.timeout(3):
        if ending == "cover":
            await home.act("stop", UNIT_2)
        elif ending == "caller":
            move.cancel()
        elif ending == "unload":
            assert home.entry is not None
            await hass.config_entries.async_unload(home.entry.entry_id)
        else:
            key = "stop" if ending == "button" else "disconnect"
            await hass.services.async_call(
                "button", "press", {"entity_id": home.entity("button", key)}, blocking=True
            )
        await asyncio.wait((move,))
    assert home.frames[:2] == [node(SECOND, "FWD"), node(SECOND, "STOP")]
    if ending == "button":
        # Stop for the furniture stops every unit.
        assert home.frames[2:] == [STOP, node(SECOND, "STOP"), node(THIRD, "STOP")]
    assert all('"STOP"' in frame for frame in home.frames[1:])
    assert not any(motor.direction for motor in home.furniture.motors.values())


async def test_a_lost_link_is_reopened_to_send_stop(home):
    await home.setup()
    home.furniture.motors[MAIN].travel_ms = 60_000
    move = await home.start(home.act("open"), FWD)
    lost = home.link
    assert lost is not None
    home.furniture.runs_without_link = True
    lost.drop()
    assert home.furniture.motors[MAIN].direction == "FWD"
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError) as error:
            await move
    assert error.value.translation_key == "bed_not_connected"
    assert home.frames == [FWD, LIST, STOP]
    assert home.links[-1] is not lost
    assert home.furniture.motors[MAIN].direction is None


async def test_a_stop_that_failed_is_sent_again_before_a_planned_disconnect(hass, home):
    await home.setup()
    home.furniture.motors[MAIN].travel_ms = 60_000
    home.refuse = lambda frame: "GATT error 133" if frame.get("act") == "STOP" else None
    with pytest.raises(HomeAssistantError):
        await home.runtime.async_execute_controller_command(lambda c: c.hold_control("main_open", 20))
    assert home.frames == [FWD]
    home.refuse = lambda _frame: None
    await hass.services.async_call(
        "button", "press", {"entity_id": home.entity("button", "disconnect")}, blocking=True
    )
    assert home.frames == [FWD, STOP]
    assert home.furniture.motors[MAIN].direction is None


async def test_a_write_without_an_answer_is_repeated_once(home, monkeypatch):
    monkeypatch.setattr(sofasis, "_WRITE_TIMEOUT", 0.02)
    await home.setup()
    assert home.link is not None
    write, silent = home.link.write_gatt_char, [True]

    async def answer(char, data, response):
        if b"STOP" in data and silent:
            silent.pop()
            await asyncio.Event().wait()
        await write(char, data, response)

    home.link.write_gatt_char = answer
    await home.act("stop")
    assert home.frames == [STOP]


@pytest.mark.parametrize("window", [1.5, 0.0])
async def test_a_start_that_arrived_without_an_answer_is_not_repeated(home, monkeypatch, window):
    """The reply counts even when it comes after the time an acknowledgement is expected in."""
    monkeypatch.setattr(sofasis, "_WRITE_TIMEOUT", 0.02)
    monkeypatch.setattr(app, "ACK_WINDOW_S", window)
    await home.setup()
    home.furniture.motors[MAIN].travel_ms = 60
    assert home.link is not None
    write = home.link.write_gatt_char

    async def silent(char, data, response):
        await write(char, data, response)
        await asyncio.Event().wait()

    home.link.write_gatt_char = silent
    await home.act("open")
    assert home.frames == [FWD]
    assert home.state(app.MAIN) == "open"


async def test_a_stop_that_also_fails_on_the_new_link_is_sent_before_its_disconnect(hass, home):
    await home.setup()
    home.furniture.motors[MAIN].travel_ms = 60_000
    home.furniture.runs_without_link = True
    move = await home.start(home.act("open"), FWD)
    home.refuse = lambda frame: "GATT error 133" if frame.get("act") == "STOP" else None
    assert home.link is not None
    home.link.drop()
    with pytest.raises(HomeAssistantError):
        await move
    assert home.furniture.motors[MAIN].direction == "FWD"
    home.refuse = lambda _frame: None
    await hass.services.async_call(
        "button", "press", {"entity_id": home.entity("button", "disconnect")}, blocking=True
    )
    assert home.frames == [FWD, LIST, STOP]
    assert home.furniture.motors[MAIN].direction is None


async def test_an_unconfirmed_stop_outlives_a_second_lost_link(hass, home):
    await home.setup()
    home.furniture.motors[MAIN].travel_ms = 60_000
    home.furniture.runs_without_link = True
    move = await home.start(home.act("open"), FWD)

    def drop(frame):
        if frame.get("act") != "STOP":
            return None
        home.link.drop()
        return "Not connected"

    home.refuse = drop
    home.link.drop()
    with pytest.raises(HomeAssistantError):
        await move
    home.refuse = lambda _frame: None
    await home.runtime.async_ensure_connected()
    assert home.furniture.motors[MAIN].direction == "FWD"
    await hass.services.async_call(
        "button", "press", {"entity_id": home.entity("button", "disconnect")}, blocking=True
    )
    assert home.frames[-1] == STOP
    assert home.furniture.motors[MAIN].direction is None


async def test_a_hold_that_reaches_the_end_still_gets_its_release(home):
    await home.setup()
    await home.runtime.async_execute_controller_command(lambda c: c.hold_control("main_open", MAX_MS))
    assert home.frames == [FWD, STOP]


async def test_a_held_button_is_one_frame_until_its_lease_ends(home):
    await home.setup(*motors("group"))
    home.furniture.motors[SECOND].travel_ms = 60_000
    attributes = home.hass.states.get(home.entity("cover", UNIT_2)).attributes
    assert attributes["held_control_up"] == f"{UNIT_2}_open"
    assert attributes["hold_lease_mode"] == "latched"
    await home.runtime.async_execute_controller_command(
        lambda c: c.hold_control(f"{UNIT_2}_open", MAX_MS),
        lease=HoldLease("card", 1, "open", 0.1),
    )
    assert home.frames == [node(SECOND, "FWD"), node(SECOND, "STOP")]


async def test_timed_move_tells_the_unit_how_long(hass, home, monkeypatch):
    monkeypatch.setattr(app, "MAX_RUN_MS", 30_000)
    await home.setup(*motors("group"))
    row = er.async_get(hass).async_get(home.entity("cover", UNIT_3))
    assert row is not None
    await hass.services.async_call(DOMAIN, "timed_move", {
        "device_id": [row.device_id], "motor": UNIT_3, "direction": "down", "duration_ms": 100,
    }, blocking=True)
    assert home.frames == [node(THIRD, "REV", dur=100)]


async def test_a_second_unit_waits_for_the_first(home):
    """The main unit relays one movement at a time, and neither is lost."""
    await home.setup(*motors("group"))
    first = await home.start(home.act("open"), FWD)
    await home.act("open", UNIT_2)
    await first
    assert home.frames == [FWD, node(SECOND, "FWD")]


# Replies


@pytest.mark.parametrize(("busy", "message"), [
    ("HANDSET", "sofasis_handset"), ("LOCKED", "sofasis_handset"), ("CONSUME", "sofasis_handset"),
    ("ACTUATOR", "sofasis_busy"), ("NEW", "sofasis_busy"),
])
async def test_a_refused_start_says_why_and_ends_at_once(home, busy, message):
    await home.setup()
    home.furniture.busy = busy
    began = asyncio.get_running_loop().time()
    with pytest.raises(HomeAssistantError) as error:
        await home.act("open")
    assert error.value.translation_key == message
    assert asyncio.get_running_loop().time() - began < MAX_MS / 1000
    assert home.frames == [FWD, STOP]


async def test_an_error_reply_is_reported(home, monkeypatch):
    await home.setup()
    monkeypatch.setattr(
        home.furniture, "event",
        lambda notify, _name, mac, **_f: notify(
            STATUS, json.dumps({"ev": "ACK", "mac": mac, "status": "DRIVER_ERROR"}).encode()
        ),
    )
    with pytest.raises(HomeAssistantError) as error:
        await home.act("open")
    assert error.value.translation_key == "sofasis_refused"


@pytest.mark.parametrize(("reason", "message"), sofasis._FAULTS.items())
async def test_a_motor_that_stops_by_itself_says_why(home, monkeypatch, reason, message):
    await home.setup()
    home.furniture.fault = reason
    home.furniture.motors[MAIN].travel_ms = 60_000
    monkeypatch.setattr(app, "MAX_RUN_MS", 3000)
    with pytest.raises(HomeAssistantError) as error:
        await home.act("open")
    assert error.value.translation_key == message
    assert home.frames == [FWD]


async def test_a_late_report_of_the_previous_movement_does_not_end_this_one(home):
    await home.setup()
    furniture = home.furniture
    furniture.motors[MAIN].travel_ms = 60_000
    real, held = furniture.event, []
    # Hold back the start's acknowledgement.
    furniture.event = lambda *args, **fields: held.append((args, fields))
    move = await home.start(home.act("open"), FWD)
    home.event("MOTOR_DONE", MAIN, relay="IDLE", reason="STOPPED", run=900)
    home.event("MOTOR_DONE", MAIN, relay="IDLE", reason="END_REACHED", end="REV", run=900)
    home.event("ACK", MAIN, status="ACCEPTED", relay="IDLE")
    await asyncio.sleep(0.02)
    assert not move.done()
    args, fields = held.pop(0)
    real(*args, **fields)
    # Acknowledged, a run longer than this movement is still the previous one's.
    home.event("MOTOR_DONE", MAIN, relay="IDLE", reason="STOPPED", run=5000)
    home.event("ACK", MAIN, status="ACCEPTED", relay="IDLE")
    await asyncio.sleep(0.02)
    assert not move.done() and home.state(app.MAIN) == "opening"
    assert home.runtime.controller_state["sofasis_main_motion"] == "opening"
    home.event("MOTOR_DONE", MAIN, relay="IDLE", reason="END_REACHED", end="FWD", run=20)
    async with asyncio.timeout(0.2):
        await move
    assert home.frames == [FWD]


@pytest.mark.parametrize(("reason", "message"), [("END_REACHED", None), ("JAM", "sofasis_jam")])
async def test_a_late_acknowledgement_does_not_make_the_own_stop_report_look_old(
    home, monkeypatch, reason, message
):
    monkeypatch.setattr(app, "RUN_TOLERANCE_MS", 20)
    monkeypatch.setattr(app, "MAX_RUN_MS", 3000)
    await home.setup()
    home.furniture.motors[MAIN].travel_ms = 60_000
    home.furniture.event = lambda *_args, **_fields: None  # The test sends the replies itself.
    loop = asyncio.get_running_loop()
    move = await home.start(home.act("open"), FWD)
    began = loop.time()
    await asyncio.sleep(0.1)
    home.event("ACK", MAIN, status="ACCEPTED", relay="FWD")
    end = {} if message else {"end": "FWD"}
    home.event(
        "MOTOR_DONE", MAIN, relay="IDLE", reason=reason, run=round((loop.time() - began) * 1000), **end
    )
    async with asyncio.timeout(0.5):
        if message is None:
            await move
        else:
            with pytest.raises(HomeAssistantError) as error:
                await move
            assert error.value.translation_key == message
    assert home.frames == [FWD]


@pytest.mark.parametrize("acknowledged", [False, True])
@pytest.mark.parametrize("end", [None, "FWD", "REV"])
async def test_an_old_report_just_after_a_new_start_does_not_end_it(home, acknowledged, end):
    await home.setup()
    home.furniture.motors[MAIN].travel_ms = 60_000
    if not acknowledged:
        home.furniture.event = lambda *_args, **_fields: None
    move = await home.start(home.act("open"), FWD)
    home.event("MOTOR_DONE", MAIN, relay="IDLE", reason="JAM", run=900, **({"end": end} if end else {}))
    await asyncio.sleep(0.02)
    assert not move.done()
    await home.act("stop")
    await asyncio.wait((move,))
    # Neither the fault nor the end of the old movement counts, so this one still gets its STOP.
    assert move.exception() is None
    assert home.frames[:2] == [FWD, STOP]


async def test_the_handset_moves_the_state_too(home):
    await home.setup(*motors("group"))
    home.event("ACK", SECOND, status="ACCEPTED", relay="FWD")
    assert (home.state(app.MAIN), home.state(UNIT_2)) == ("closed", "opening")
    home.event("MOTOR_DONE", SECOND, relay="IDLE", reason="STOPPED", run=900)
    assert home.state(UNIT_2) == "unknown"
    home.event("ACK", SECOND, status="ACCEPTED", relay="REV")
    assert home.state(UNIT_2) == "closing"
    home.event("MOTOR_DONE", SECOND, relay="IDLE", reason="END_REACHED", end="REV", run=900)
    # The same stop, reported again without its end, changes nothing.
    home.event("MOTOR_DONE", SECOND, relay="IDLE", reason="STOPPED")
    assert home.state(UNIT_2) == "closed"
    # An address that was never listed belongs to no entity.
    home.event("ACK", "AA:BB:CC:DD:EE:99", status="ACCEPTED", relay="FWD")
    assert (home.state(app.MAIN), home.state(UNIT_2)) == ("closed", "closed")


# Units that come and go


async def test_a_unit_added_in_the_app_gets_its_own_cover(hass, home):
    await home.setup(Motor(MAIN), Motor(THIRD))
    before = er.async_get(hass).async_get(home.entity("cover", UNIT_3))
    # The new unit is listed first. It must not take over the known one's entity or number.
    home.furniture.motors = {
        MAIN: home.furniture.motors[MAIN], SECOND: Motor(SECOND), THIRD: home.furniture.motors[THIRD],
    }
    await home.refresh()
    assert hass.states.get(home.entity("cover", UNIT_2)).name.endswith("Unit 3")
    assert er.async_get(hass).async_get(home.entity("cover", UNIT_3)) == before
    assert home.entry is not None
    assert home.entry.data["capabilities"][BED] == {app.CONF_UNITS: [THIRD, SECOND]}
    # A restart knows both before the furniture answers.
    offline = sofasis.SofasisController(
        MagicMock(controller_state={}), home.entry.data["capabilities"][BED]
    )
    assert [spec.key for spec in offline.motor_control_specs] == [app.MAIN, UNIT_3, UNIT_2]


async def test_a_removed_unit_is_unavailable_and_never_another_one(hass, home):
    await home.setup(*motors("group"))
    removed = home.furniture.motors.pop(SECOND)
    await home.refresh()
    assert home.state(UNIT_2) == STATE_UNAVAILABLE
    assert STATE_UNAVAILABLE not in (home.state(app.MAIN), home.state(UNIT_3))
    # A late status does not bring it back.
    home.event("STATE", SECOND, online=True)
    assert home.state(UNIT_2) == STATE_UNAVAILABLE
    home.frames.clear()
    for control in (
        lambda c: c.hold_control(f"{UNIT_2}_open", 50),
        lambda c: c._timed_move(UNIT_2, True, 50),
    ):
        with pytest.raises(HomeAssistantError) as error:
            await home.runtime.async_execute_controller_command(control)
        assert error.value.translation_key == "sofasis_unit_unavailable"
    # Stop leaves the removed unit alone.
    await home.runtime.async_stop_command()
    assert home.frames == [STOP, node(THIRD, "STOP")]
    # Losing the link does not bring it back, only a new list does.
    assert home.link is not None
    home.link.drop()
    await hass.async_block_till_done()
    assert home.state(UNIT_2) == STATE_UNAVAILABLE
    home.furniture.motors[SECOND] = removed
    await home.runtime.async_ensure_connected()
    await hass.async_block_till_done()
    assert home.state(UNIT_2) != STATE_UNAVAILABLE


async def test_an_offline_unit_is_unavailable_until_it_is_back(hass, home):
    await home.setup(*motors("group"))
    home.event("STATE", SECOND, online=False)
    home.event("STATE", SECOND)
    assert home.state(UNIT_2) == STATE_UNAVAILABLE
    home.event("STATE", SECOND, online=True)
    assert home.state(UNIT_2) != STATE_UNAVAILABLE
    home.furniture.motors[SECOND].online = False
    await home.refresh()
    assert home.state(UNIT_2) == STATE_UNAVAILABLE
    # Without a link nothing is known, so a press may connect and find out.
    assert home.link is not None
    home.link.drop()
    await hass.async_block_till_done()
    assert (home.state(app.MAIN), home.state(UNIT_2)) == ("unknown", "unknown")


async def test_the_list_is_polled_while_connected(home, monkeypatch):
    monkeypatch.setattr(app, "POLL_S", 0.02)
    await home.setup(*motors("group"))
    assert home.runtime.controller.diagnostic_poll_interval == 0.02
    await home.moving(LIST)
    assert set(home.frames) == {LIST}


# Writes


async def test_a_failed_write_is_repeated_once(home):
    await home.setup()
    failures = ["GATT error 133"]
    home.refuse = lambda _frame: failures.pop() if failures else None
    await home.act("open")
    assert home.frames == [FWD]
    home.frames.clear()
    home.refuse = lambda frame: "GATT error 133" if frame.get("act") == "REV" else None
    with pytest.raises(HomeAssistantError):
        await home.act("close")
    # It may still have arrived, so STOP follows.
    assert home.frames == [STOP]


async def test_a_write_that_needs_pairing_is_not_repeated(home):
    await home.setup()
    refused = []

    def refuse(frame):
        if frame.get("act") != "FWD":
            return None
        refused.append(frame)
        return "Insufficient authentication"

    home.refuse = refuse
    with pytest.raises(HomeAssistantError):
        await home.act("open")
    assert len(refused) == 1


# Privacy


async def test_unit_addresses_stay_out_of_diagnostics_and_logs(hass, home, caplog):
    caplog.set_level(logging.DEBUG)
    await home.setup(*motors("group"))
    await home.act("open", UNIT_2)
    assert home.entry is not None
    report = json.dumps(await async_get_config_entry_diagnostics(hass, home.entry), default=str)
    trace = json.dumps(list(home.runtime.command_trace), default=str)
    text = "\n".join(
        record.getMessage() for record in caplog.records if record.name.startswith("custom_components")
    )
    for mac in (SECOND, THIRD):
        for shown in (report, trace, text):
            assert mac not in shown and mac.encode().hex() not in shown.lower()
    assert "UNIT 2" in trace or b"UNIT 2".hex() in trace


async def test_a_support_capture_hides_every_address(hass):
    """A raw-address capture has no controller, and reads and records everything."""
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    client = MagicMock(is_connected=True)
    client.read_gatt_char = AsyncMock(return_value=bytearray(MAIN.encode()))
    runner._client = client
    runner._ensure_connected = AsyncMock(return_value=True)
    info = CharacteristicInfo(uuid=INFO, handle=1, properties=["read"])
    assert await runner._read_characteristic(MagicMock(uuid=INFO), info, client)
    assert info.read_result == {"hex": REDACTED, "length": 17, "ascii_preview": None}
    for uuid in (UNITS, STATUS):
        await runner._handle_notification(uuid, SECOND.encode())
        assert runner._notifications[-1].data_hex == REDACTED
