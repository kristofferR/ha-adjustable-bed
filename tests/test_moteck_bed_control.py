"""Moteck Bed Control beds, from setup to the frames each control sends."""

import asyncio
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.moteck_bed_control import controller
from custom_components.adjustable_bed.codec import moteck_bed_control as codec
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import (
    detect_bed_type_detailed,
    detect_new_bed,
    get_bed_type_options,
)
from custom_components.adjustable_bed.paired_coordinator import SingleAddressPairedCoordinator
from custom_components.adjustable_bed.pairing import supports_single_address_pairing
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import moteck_bed_control as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests import moteck_bed_control_vectors as v
from tests.form_helpers import start_new_bed
from tests.test_detection import _make_service_info

BED = const.BED_TYPE_MOTECK_BED_CONTROL
ADDRESS = "AA:BB:CC:DD:EE:66"
UP, DOWN = v.MOTORS["t1"]["head"]
UP_2, DOWN_2 = v.MOTORS_BED_2["head"]
STOP, STOP_2 = v.STOP
STOPS, STOPS_2 = [STOP] * 3, [STOP_2] * 3
SEPARATE, IN_SYNC = "b0080f0100", "b0080f0000"


class Characteristic:
    def __init__(self, handle: int, uuid: str, *properties: str) -> None:
        self.handle, self.uuid, self.properties = handle, uuid, list(properties)
        self.descriptors: list[Any] = []
        self.description = ""


class Service:
    def __init__(self, uuid: str, *characteristics: Characteristic) -> None:
        self.uuid, self.characteristics, self.handle = uuid, list(characteristics), 1
        self.description = ""

    def get_characteristic(self, uuid: str) -> Characteristic | None:
        return next((char for char in self.characteristics if char.uuid == uuid), None)


class Services(list):
    def get_service(self, uuid: str) -> Service | None:
        return next((service for service in self if service.uuid == uuid), None)


class Link:
    """One Bluetooth connection to the bed."""

    def __init__(self, bed: Bed, on_disconnect: Callable[[Any], None]) -> None:
        self.bed, self.on_disconnect = bed, on_disconnect
        self.is_connected, self.address, self.mtu_size = True, ADDRESS, 185
        self.services = bed.services
        self.receive: Callable[[Any, bytearray], None] | None = None
        self.stalls: Callable[[str], bool] = lambda _frame: False

    async def write_gatt_char(self, char, data, response) -> None:
        assert response is False and char.uuid == codec.WRITE
        assert self.receive is not None, "the app subscribes before it writes"
        if not self.is_connected:
            raise BleakError("Not connected")
        frame = bytes(data).hex()
        if self.stalls(frame):
            await asyncio.Event().wait()
        if self.bed.refuse(frame):
            raise BleakError("Refused")
        self.bed.writes.append(frame)
        self.bed.links.append(self)
        self.bed.wrote.set()

    async def start_notify(self, char, callback) -> None:
        assert char.uuid == codec.NOTIFY
        self.receive = callback

    async def stop_notify(self, char) -> None:
        self.receive = None

    def drop(self) -> None:
        self.is_connected = False
        self.on_disconnect(self)

    async def disconnect(self) -> None:
        if self.is_connected:
            self.drop()

    async def read_gatt_char(self, *_args, **_kwargs) -> bytearray:
        raise AssertionError("The app reads nothing")


class Bed:
    """The receiver, across every connection to it."""

    def __init__(self) -> None:
        self.services = Services([Service(
            codec.SERVICE,
            Characteristic(11, codec.WRITE, "write-without-response"),
            Characteristic(13, codec.NOTIFY, "notify"),
        )])
        self.writes: list[str] = []
        self.links: list[Link] = []
        self.link: Link | None = None
        self.wrote = asyncio.Event()
        self.reachable = True
        self.refuse: Callable[[str], bool] = lambda _frame: False

    async def connect(self, *_args, disconnected_callback, **_kwargs) -> Link:
        if not self.reachable:
            raise BleakError("Out of range")
        self.link = Link(self, disconnected_callback)
        return self.link

    def report(self, data: str) -> None:
        assert self.link is not None and self.link.receive is not None
        self.link.receive(None, bytearray.fromhex(data))

    async def has(self, frame: str) -> None:
        async with asyncio.timeout(5):
            while frame not in self.writes:
                self.wrote.clear()
                await self.wrote.wait()


@pytest.fixture
def bed(mock_coordinator_connected, monkeypatch) -> Bed:
    receiver = Bed()
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        AsyncMock(side_effect=receiver.connect),
    )
    monkeypatch.setattr(app, "REFRESH_MS", 10)
    monkeypatch.setattr(app, "MASSAGE_TIME_GAP_MS", 1)
    monkeypatch.setattr(app, "SETUP_DELAY_MS", 1)
    return receiver


async def setup(hass: HomeAssistant, bed: Bed, remote: str = "t2") -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Bed", unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
            const.CONF_PRODUCT_TYPE: remote, const.CONF_HAS_MASSAGE: True,
            const.CONF_MOTOR_COUNT: 2, const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_MOTOR_PULSE_COUNT: 1, const.CONF_PREFERRED_ADAPTER: "auto",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # The frame the app sends once, when it adds a bed.
    assert bed.writes == [v.SETUP]
    bed.writes.clear()
    bed.links.clear()
    return entry


async def split(hass: HomeAssistant, bed: Bed) -> SingleAddressPairedCoordinator:
    """Turn on the Left and Right controls from the Configure menu."""
    entry = await setup(hass, bed, "t1")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "pair_sides" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "pair_sides"}
    )
    await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    await hass.async_block_till_done()
    # Another connection to the same bed is no new setup.
    assert bed.writes == []
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, SingleAddressPairedCoordinator)
    return runtime


def entity(hass: HomeAssistant, domain: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
    assert found is not None, sorted(e.unique_id for e in er.async_get(hass).entities.values())
    return found


def shown(hass: HomeAssistant, domain: str, key: str) -> str:
    state = hass.states.get(entity(hass, domain, key))
    assert state is not None
    return state.state


def device(hass: HomeAssistant, key: str) -> str:
    row = er.async_get(hass).async_get(entity(hass, "cover", key))
    assert row is not None and row.device_id is not None
    return row.device_id


async def act(hass: HomeAssistant, domain: str, service: str, key: str, **data: Any) -> None:
    await hass.services.async_call(
        domain, service, {"entity_id": entity(hass, domain, key), **data}, blocking=True
    )


async def press(hass: HomeAssistant, key: str) -> None:
    await act(hass, "button", "press", key)


async def confirm(hass: HomeAssistant, key: str) -> None:
    await hass.services.async_call(
        DOMAIN, "press_confirmed",
        {"entity_id": entity(hass, "button", key), "confirmed": True}, blocking=True,
    )


WAVE, TIME = "controller_select_moteck_bed_control_wave", "controller_select_moteck_bed_control_massage_time"
PRESET_KEYS = {
    "flat": "preset_flat", "zero_g": "preset_zero_g", "sleep": "moteck_bed_control_sleep",
    "tv": "preset_tv", "memory_1": "preset_memory_1", "memory_2": "preset_memory_2",
}


def program_key(name: str) -> str:
    return f"program_{name}" if name.startswith("memory") else f"moteck_bed_control_save_{name}"


# Discovery and setup


def test_only_the_advertised_service_finds_the_bed():
    for uuid, found in ((codec.ADVERTISED, BED), (codec.SERVICE, None)):
        info = _make_service_info(name="Lamp", service_uuids=[uuid])
        for result in (detect_new_bed(info), detect_bed_type_detailed(info)):
            assert result.bed_type == found and (found is None or result.confidence == 1.0)
    for name in ("Moteck Bed Control", "MOTECK", "Moteck T1"):
        assert detect_new_bed(_make_service_info(name=name)).bed_type != BED


def test_the_app_is_found_by_its_name_and_apart_from_the_other_moteck_apps():
    labels = {option["label"]: option["value"] for option in get_bed_type_options()}
    named = [label for label in labels if "moteck" in label.lower()]
    assert labels["Moteck Bed Control app (remotes T1 to T5)"] == BED
    assert len(named) >= 3 and len({labels[label] for label in named}) == len(named)


async def test_setup_asks_for_the_remote_and_explains_pairing_mode(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    info = _make_service_info(name="Bed", address=ADDRESS, service_uuids=[codec.ADVERTISED])
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info):
        form = await start_new_bed(flow, "typed", BED, ADDRESS)
        fields = {str(key): key for key in form["data_schema"].schema}
        assert fields[const.CONF_PRODUCT_TYPE].default is vol.UNDEFINED
        assert const.CONF_MOTOR_COUNT not in fields and not const.requires_pairing(BED)
        form = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: "t4"})
    assert form["step_id"] == "finish_settings"
    assert "**Settings** and **Flashlight**" in form["description_placeholders"]["setup_note"]


@pytest.mark.parametrize("remote", app.REMOTES)
async def test_a_discovered_bed_is_set_up_with_its_remote(
    hass, enable_custom_integrations, mock_bluetooth_service_info, remote
):
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = "JMCF"
    info.service_uuids, info.manufacturer_data = [codec.ADVERTISED], {0x1234: b"\x01\x02"}
    flow = hass.config_entries.flow
    seen = []
    with (
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False),
        patch("custom_components.adjustable_bed.async_setup_entry", return_value=True),
    ):
        result = await flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
        while result["type"] is FlowResultType.FORM:
            seen.append(result["step_id"])
            answers = {"profile_questions": {const.CONF_PRODUCT_TYPE: remote}}
            result = await flow.async_configure(
                result["flow_id"], answers.get(result["step_id"], {})
            )
    assert "profile_questions" in seen and result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert (data[const.CONF_BED_TYPE], data[const.CONF_PRODUCT_TYPE]) == (BED, remote)
    assert data[const.CONF_MOTOR_COUNT] == {"t3": 3, "t4": 4, "t5": 4}.get(remote, 2)
    assert data[const.CONF_HAS_MASSAGE] is True
    assert data[const.CONF_CONNECTION_MODE] == const.CONNECTION_MODE_IDLE


async def test_reconfigure_explains_pairing_mode_only_for_a_new_moteck_bed(hass, bed):
    for before, remote, explained in (
        ({const.CONF_BED_TYPE: const.BED_TYPE_LINAK}, "t5", True),
        ({const.CONF_BED_TYPE: BED, const.CONF_PRODUCT_TYPE: "t2"}, "t3", False),
    ):
        entry = MockConfigEntry(domain=DOMAIN, title="Bed", unique_id=remote, data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", **before,
        })
        entry.add_to_hass(hass)
        flow = hass.config_entries.flow
        result = await flow.async_init(DOMAIN, context=reconfigure_context(entry))
        if result["step_id"] == "reconfigure_bed_type":
            result = await flow.async_configure(result["flow_id"], {const.CONF_BED_TYPE: BED})
        assert result["step_id"] == "profile_questions"
        result = await flow.async_configure(result["flow_id"], {const.CONF_PRODUCT_TYPE: remote})
        assert result["step_id"] == "migration_confirm"
        assert ("Flashlight" in str(result["description_placeholders"])) is explained
        flow.async_abort(result["flow_id"])


async def test_the_setup_frame_is_sent_once(hass, bed):
    entry = await setup(hass, bed)
    assert bed.link is not None
    bed.link.drop()
    await press(hass, "preset_flat")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await press(hass, "preset_flat")
    assert bed.writes == [v.RECALL["flat"][0]] * 2
    # Adding the bed again is a new setup, as it is in the app.
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    bed.writes.clear()
    await setup(hass, bed)


async def test_a_failed_setup_frame_is_sent_on_the_next_connection(hass, bed):
    bed.refuse = lambda frame: frame == v.SETUP
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: "t2", const.CONF_PREFERRED_ADAPTER: "auto",
    })
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert not bed.writes
    bed.refuse = lambda _frame: False
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert bed.writes == [v.SETUP]


async def test_a_device_without_the_app_channels_is_refused(hass, bed):
    bed.services = Services([Service(codec.SERVICE, Characteristic(13, codec.NOTIFY, "notify"))])
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: "t2", const.CONF_PREFERRED_ADAPTER: "auto",
    })
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert not bed.writes


# Every control of every remote


@pytest.mark.parametrize("remote", app.REMOTES)
async def test_every_control_of_a_remote_sends_its_frame(hass, bed, remote):
    await setup(hass, bed, remote)

    def sent() -> list[str]:
        frames, bed.writes[:] = list(bed.writes), []
        return frames

    covers = {e.unique_id for e in er.async_get(hass).entities.values() if e.domain == "cover"}
    assert covers == {f"{ADDRESS}_{motor}" for motor in v.MOTORS[remote]}
    for motor, frames in v.MOTORS[remote].items():
        for service, frame in zip(("open_cover", "close_cover"), frames, strict=True):
            await act(hass, "cover", service, motor)
            assert sent() == [frame, *STOPS], (motor, service)
    for name, (frame, _) in v.RECALL.items():
        await press(hass, PRESET_KEYS[name])
        assert sent() == [frame], name
    for table, key in ((v.SAVE, program_key), (v.RESET, "moteck_bed_control_reset_{}".format)):
        for name, (frame, _) in table.items():
            # An ordinary press never overwrites a stored position.
            with pytest.raises(ServiceValidationError):
                await press(hass, key(name))
            assert sent() == []
            await confirm(hass, key(name))
            assert sent() == [frame], (key(name))
    await press(hass, "toggle_light")
    assert sent() == [v.LIGHT[0]]
    routine = {row[:5]: row[5] for row in v.ROUTINES}
    for light in ("on", "off"):
        await act(hass, "light", f"turn_{light}", "under_bed_lights")
        assert sent() == [routine[None, "none", 1, 10, light]]
        assert shown(hass, "light", "under_bed_lights") == light
    await press(hass, "toggle_light")
    assert sent() == [v.LIGHT[0]] and shown(hass, "light", "under_bed_lights") == "unknown"

    steps = (
        {key: frames[0] for key, frames in v.STEPS_T1.items()} if remote == "t1" else v.STEPS
    )
    offered = {
        e.unique_id.removeprefix(f"{ADDRESS}_massage_")
        for e in er.async_get(hass).entities.values()
        if f"{ADDRESS}_massage_" in e.unique_id
    }
    assert offered == {*steps, "all_off"}
    for minutes, (time, _) in v.TIME.items():
        await act(hass, "select", "select_option", TIME, option=str(minutes))
        assert sent() == []
        # No massage runs, so the time goes first.
        for key, frame in steps.items():
            await press(hass, f"massage_{key}")
            assert sent() == [time, frame], key
        for wave, (frame, _) in v.WAVE.items():
            await act(hass, "select", "select_option", WAVE, option=wave)
            assert sent() == [time, frame]
            assert shown(hass, "select", WAVE) == wave
    await press(hass, "massage_all_off")
    assert sent() == [v.MASSAGE_OFF[0]] and shown(hass, "select", WAVE) == "unknown"
    # Once the bed reports a running massage, its time stays as it is.
    bed.report("b0080f0102")
    for key, frame in steps.items():
        await press(hass, f"massage_{key}")
        assert sent() == [frame]
    await act(hass, "select", "select_option", WAVE, option="3")
    assert sent() == [v.WAVE["3"][0]]


async def test_the_bed_reports_which_massage_runs(hass, bed):
    await setup(hass, bed)
    keys = [f"moteck_bed_control_{zone}_massage" for zone in ("head", "legs")]

    def states() -> list[str]:
        return [shown(hass, "binary_sensor", key) for key in keys]

    assert states() == ["unknown", "unknown"]
    for report, expected in (("b0080f0101", ["on", "off"]), ("b0080f0106", ["off", "on"])):
        bed.report(report)
        await hass.async_block_till_done()
        assert states() == expected
    await act(hass, "select", "select_option", WAVE, option="2")
    # Bed 2 is not this bed's.
    bed.report("b0080f010c")
    await hass.async_block_till_done()
    assert states() == ["off", "off"] and shown(hass, "select", WAVE) == "unknown"
    assert bed.link is not None
    bed.link.drop()
    await hass.async_block_till_done()
    assert states() == ["unknown", "unknown"]


async def test_the_massage_time_survives_a_reload(hass, bed):
    entry = await setup(hass, bed)
    assert shown(hass, "select", TIME) == "10"
    await act(hass, "select", "select_option", TIME, option="30")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert shown(hass, "select", TIME) == "30"
    await press(hass, "massage_head_up")
    assert bed.writes == [v.TIME[30][0], v.STEPS["head_up"]]


# Movement


async def test_a_hold_refreshes_until_it_is_let_go(hass, bed):
    entry = await setup(hass, bed)
    runtime = entry_runtime(hass, entry.entry_id)
    async with asyncio.timeout(3):
        await runtime.async_execute_controller_command(
            lambda c: c.hold_control("head_up", 9_000), lease=HoldLease("card", 1, "head_up", 0.1)
        )
    moves = bed.writes[:-3]
    assert len(moves) > 3 and set(moves) == {UP} and bed.writes[-3:] == STOPS


@pytest.mark.parametrize("ending", ["stop", "caller", "unload", "disconnect"])
async def test_a_hold_that_ends_early_still_sends_stop(hass, bed, ending):
    """The app sends no stop when the phone cancels a touch."""
    entry = await setup(hass, bed)
    runtime = entry_runtime(hass, entry.entry_id)
    hold = asyncio.create_task(
        runtime.async_execute_controller_command(lambda c: c.hold_control("head_up", 9_000))
    )
    await bed.has(UP)
    async with asyncio.timeout(3):
        if ending == "stop":
            await press(hass, "stop")
        elif ending == "caller":
            hold.cancel()
        elif ending == "unload":
            await hass.config_entries.async_unload(entry.entry_id)
        else:
            await press(hass, "disconnect")
        await asyncio.wait((hold,))
    moves = bed.writes.count(UP)
    assert bed.writes[: moves + 3] == [UP] * moves + STOPS
    assert set(bed.writes[moves:]) == {STOP}


async def test_a_lost_link_is_reopened_to_send_stop(hass, bed):
    entry = await setup(hass, bed)
    runtime = entry_runtime(hass, entry.entry_id)
    hold = asyncio.create_task(
        runtime.async_execute_controller_command(lambda c: c.hold_control("head_up", 9_000))
    )
    await bed.has(UP)
    lost = bed.link
    assert lost is not None
    lost.drop()
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError):
            await hold
    assert bed.writes[-4:] == [UP, *STOPS] and lost not in bed.links[-3:]


async def test_a_link_that_stops_answering_is_replaced_to_send_stop(hass, bed, monkeypatch):
    monkeypatch.setattr(controller, "_WRITE_TIMEOUT_S", 0.02)
    await setup(hass, bed)
    first = bed.link
    assert first is not None
    first.stalls = lambda frame: frame == STOP
    async with asyncio.timeout(3):
        await act(hass, "cover", "open_cover", "head")
    assert bed.writes == [UP, *STOPS]
    assert not first.is_connected and first not in bed.links[1:]


async def test_the_shortest_movement_still_moves(hass, bed, monkeypatch):
    monkeypatch.setattr(app, "REFRESH_MS", 100)
    await setup(hass, bed)
    await hass.services.async_call(DOMAIN, "timed_move", {
        "device_id": [device(hass, "head")], "motor": "head", "direction": "up", "duration_ms": 100,
    }, blocking=True)
    assert bed.writes == [UP, *STOPS]


async def test_one_lost_stop_frame_does_not_leave_out_the_others(hass, bed):
    await setup(hass, bed)
    refused = iter((True, False, False))
    bed.refuse = lambda frame: frame == STOP and next(refused)
    with pytest.raises(HomeAssistantError):
        await act(hass, "cover", "open_cover", "head")
    assert bed.writes == [UP, STOP, STOP]


async def test_stop_ends_a_position_the_bed_runs_by_itself(hass, bed):
    await setup(hass, bed)
    await press(hass, "stop")
    assert bed.writes == STOPS
    bed.writes.clear()
    recall = v.RECALL["memory_2"][0]
    await press(hass, "preset_memory_2")
    await press(hass, "stop")
    assert bed.writes == [recall, UP, *STOPS]
    bed.writes.clear()
    # A motor key took over from the position, and saving one moves nothing.
    await press(hass, "preset_memory_2")
    await act(hass, "cover", "open_cover", "legs")
    await confirm(hass, "program_memory_2")
    await press(hass, "stop")
    legs = v.MOTORS["t2"]["legs"][0]
    assert bed.writes == [recall, legs, *STOPS, v.SAVE["memory_2"][0], *STOPS]


async def test_a_new_key_replaces_the_one_that_is_held(hass, bed):
    """The app has one timer for every motor."""
    entry = await setup(hass, bed, "t4")
    runtime = entry_runtime(hass, entry.entry_id)
    hold = asyncio.create_task(
        runtime.async_execute_controller_command(lambda c: c.hold_control("head_up", 9_000))
    )
    await bed.has(UP)
    tilt = v.MOTORS["t4"]["bed_tilt"][1]
    async with asyncio.timeout(3):
        await act(hass, "cover", "close_cover", "bed_tilt")
        await asyncio.wait((hold,))
    moves = bed.writes.count(UP)
    assert bed.writes == [UP] * moves + STOPS + [tilt] + STOPS


async def test_the_shared_actions_move_and_save(hass, bed):
    await setup(hass, bed, "t3")
    target = {"device_id": [device(hass, "head")]}
    await hass.services.async_call(DOMAIN, "timed_move", {
        **target, "motor": "mid_body", "direction": "down", "duration_ms": 100,
    }, blocking=True)
    down = v.MOTORS["t3"]["mid_body"][1]
    assert set(bed.writes[:-3]) == {down} and bed.writes[-3:] == STOPS
    bed.writes.clear()
    await hass.services.async_call(DOMAIN, "goto_preset", {**target, "preset": 1}, blocking=True)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "save_preset", {**target, "preset": 1}, blocking=True
        )
    await hass.services.async_call(
        DOMAIN, "save_preset", {**target, "preset": 1, "confirmed": True}, blocking=True
    )
    assert bed.writes == [v.RECALL["memory_1"][0], v.SAVE["memory_1"][0]]


# Routines


@pytest.mark.parametrize("remote", app.REMOTES)
async def test_every_routine_of_the_app_runs_from_the_action(hass, bed, remote):
    await setup(hass, bed, remote)
    target = {"device_id": [device(hass, "head")]}
    for position, massage, level, minutes, light, frame in v.ROUTINES:
        await hass.services.async_call(DOMAIN, "moteck_bed_control_routine", {
            **target, **({"position": position} if position else {}), "massage": massage,
            "level": level, "duration": str(minutes), "light": light,
        }, blocking=True)
        assert bed.writes == [frame]
        bed.writes.clear()
    # Leaving out everything but the light changes only that.
    await hass.services.async_call(
        DOMAIN, "moteck_bed_control_routine", {**target, "light": "on"}, blocking=True
    )
    assert bed.writes == ["b00850ffffff0106"]
    assert shown(hass, "light", "under_bed_lights") == "on"
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "moteck_bed_control_routine", target, blocking=True)


async def test_a_routine_leaves_no_stale_wave(hass, bed):
    await setup(hass, bed)
    target = {"device_id": [device(hass, "head")]}

    async def routine(**data: Any) -> None:
        await hass.services.async_call(
            DOMAIN, "moteck_bed_control_routine", {**target, "light": "on", **data}, blocking=True
        )

    await act(hass, "select", "select_option", WAVE, option="1")
    await routine()
    assert shown(hass, "select", WAVE) == "1"  # It left the massage alone.
    bed.refuse = lambda _frame: True
    with pytest.raises(HomeAssistantError):
        await routine(massage="wave", level=3)
    assert shown(hass, "select", WAVE) == "1"
    bed.refuse = lambda _frame: False
    # The app names a routine's wave by level only, so which wave runs is unknown.
    await routine(massage="wave", level=3)
    assert shown(hass, "select", WAVE) == "unknown"
    # The time select is the choice for the next key, not what a routine sent.
    await routine(massage="head", duration="30")
    assert shown(hass, "select", TIME) == "10"


async def test_a_routine_clears_the_wave_of_both_sides(hass, bed):
    await split(hass, bed)
    bed.report(SEPARATE)
    for side, wave in (("left", "1"), ("right", "2")):
        await act(hass, "select", "select_option", f"{WAVE}_{side}", option=wave)
    target = {"device_id": [bed_device(hass)], "light": "off"}
    await hass.services.async_call(DOMAIN, "moteck_bed_control_routine", target, blocking=True)
    assert [shown(hass, "select", f"{WAVE}_{side}") for side in ("left", "right")] == ["1", "2"]
    await hass.services.async_call(
        DOMAIN, "moteck_bed_control_routine", {**target, "massage": "off"}, blocking=True
    )
    assert [shown(hass, "select", f"{WAVE}_{side}") for side in ("left", "right")] == ["unknown"] * 2


async def test_a_routine_that_moves_the_bed_can_be_stopped(hass, bed):
    await setup(hass, bed)
    await hass.services.async_call(DOMAIN, "moteck_bed_control_routine", {
        "device_id": [device(hass, "head")], "position": "zero_g", "light": "off",
    }, blocking=True)
    await press(hass, "stop")
    assert bed.writes[1:] == [UP, *STOPS]


# Remote T1: two sides on one receiver


@pytest.mark.parametrize("remote", app.REMOTES)
async def test_only_remote_t1_has_sides(hass, bed, remote):
    entry = await setup(hass, bed, remote)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert ("pair_sides" in result["menu_options"]) is (remote == "t1")
    assert supports_single_address_pairing(BED, product_type=remote) is (remote == "t1")


async def test_each_side_sends_its_own_side_byte(hass, bed):
    await split(hass, bed)
    bed.report(SEPARATE)
    for side, index in (("left", 0), ("right", 1)):
        def sent() -> list[str]:
            frames, bed.writes[:] = list(bed.writes), []
            return frames

        stops = [v.STOP[index]] * 3
        for motor, frames in (v.MOTORS["t1"], v.MOTORS_BED_2)[index].items():
            for service, frame in zip(("open_cover", "close_cover"), frames, strict=True):
                await act(hass, "cover", service, f"{motor}_{side}")
                assert sent() == [frame, *stops]
        await press(hass, f"stop_{side}")
        assert sent() == stops
        for name, frames in v.RECALL.items():
            await press(hass, f"{PRESET_KEYS[name]}_{side}")
            assert sent() == [frames[index]]
        for table, key in ((v.SAVE, program_key), (v.RESET, "moteck_bed_control_reset_{}".format)):
            for name, frames in table.items():
                with pytest.raises(ServiceValidationError):
                    await press(hass, f"{key(name)}_{side}")
                await confirm(hass, f"{key(name)}_{side}")
                assert sent() == [frames[index]]
        await press(hass, f"toggle_light_{side}")
        assert sent() == [v.LIGHT[index]]
        for minutes, times in v.TIME.items():
            await act(hass, "select", "select_option", f"{TIME}_{side}", option=str(minutes))
            for key, frames in v.STEPS_T1.items():
                await press(hass, f"massage_{key}_{side}")
                assert sent() == [times[index], frames[index]]
        for wave, frames in v.WAVE.items():
            await act(hass, "select", "select_option", f"{WAVE}_{side}", option=wave)
            assert sent() == [v.TIME[30][index], frames[index]]
        await press(hass, f"massage_all_off_{side}")
        assert sent() == [v.MASSAGE_OFF[index]]


async def test_both_sides_get_their_own_frames(hass, bed):
    runtime = await split(hass, bed)
    bed.report(SEPARATE)
    await press(hass, "preset_flat_both")
    assert bed.writes == [*v.RECALL["flat"]]
    bed.writes.clear()
    await press(hass, "stop_both")
    # Each side still runs to its position, so each gets a motor key first.
    assert bed.writes == [UP, UP_2, *([STOP, STOP_2] * 3)]
    bed.writes.clear()
    await runtime.async_execute_controller_command(
        lambda c: c.hold_control("head_down", 25), side="both"
    )
    assert bed.writes == [DOWN, DOWN_2] * 2 + [STOP, STOP_2] * 3
    bed.writes.clear()
    # Bed 2 already has a massage, so only Bed 1 gets a time.
    bed.report("b0080f0104")
    await press(hass, "massage_all_up_both")
    up = v.STEPS_T1["all_up"]
    assert bed.writes == [v.TIME[10][0], *up]
    bed.writes.clear()
    # On and off name no side, so a side only has the light key.
    assert not [e for e in er.async_get(hass).entities.values() if e.domain == "light"]


async def test_stop_on_one_side_leaves_the_other_ones_position_alone(hass, bed):
    await split(hass, bed)
    bed.report(SEPARATE)
    await press(hass, "preset_zero_g_right")
    bed.writes.clear()
    await press(hass, "stop_left")
    assert bed.writes == STOPS
    bed.writes.clear()
    await press(hass, "stop_right")
    assert bed.writes == [UP_2, *STOPS_2]


async def test_a_bed_in_sync_gets_the_frames_of_bed_1_only(hass, bed):
    await split(hass, bed)
    sync = [f"moteck_bed_control_in_sync_{side}" for side in ("left", "right")]
    registry = er.async_get(hass)
    assert all(registry.async_get(entity(hass, "binary_sensor", key)) for key in sync)
    bed.report(IN_SYNC)
    for side in ("left", "right", "both"):
        bed.writes.clear()
        await press(hass, f"toggle_light_{side}")
        await press(hass, f"preset_tv_{side}")
        assert bed.writes == [v.LIGHT[0], v.RECALL["tv"][0]], side
    bed.writes.clear()
    await act(hass, "cover", "open_cover", "head_right")
    assert bed.writes == [UP, *STOPS]
    # A new connection has not heard it yet. The app then treats the sides as separate.
    assert bed.link is not None
    bed.link.drop()
    bed.writes.clear()
    await press(hass, "preset_tv_right")
    assert bed.writes == [v.RECALL["tv"][1]]


@pytest.mark.parametrize(("before", "after", "held"), [(SEPARATE, IN_SYNC, UP_2), (IN_SYNC, SEPARATE, UP)])
@pytest.mark.parametrize("ending", ["let_go", "lease"])
async def test_a_sync_change_during_a_hold_stops_both_sides(hass, bed, before, after, held, ending):
    """The app stops the side it would select at release. The side that moved must stop too."""
    runtime = await split(hass, bed)
    bed.report(before)
    lease = HoldLease("card", 1, "head_up", 0.1) if ending == "lease" else None
    hold = asyncio.create_task(runtime.async_execute_controller_command(
        lambda c: c.hold_control("head_up", 9_000), side="right", lease=lease
    ))
    await bed.has(held)
    bed.report(after)
    async with asyncio.timeout(3):
        if ending == "let_go":
            hold.cancel()
        await asyncio.wait((hold,))
    moves = bed.writes.count(held)
    order = [STOP_2, STOP] if held == UP_2 else [STOP, STOP_2]
    assert bed.writes == [held] * moves + order * 3


async def test_stop_reaches_both_sides_without_side_controls(hass, bed):
    await setup(hass, bed, "t1")
    bed.report(SEPARATE)
    target = {"device_id": [device(hass, "head")]}
    both = [STOP, STOP_2] * 3
    # A routine from before a restart may still move Bed 2, and nothing shows it.
    await press(hass, "stop")
    assert bed.writes == both
    bed.writes.clear()
    # Only a side whose position may run gets the motor key. A hold's release is for its side.
    await press(hass, "preset_flat")
    await press(hass, "stop")
    assert bed.writes == [v.RECALL["flat"][0], UP, *both]
    bed.writes.clear()
    await act(hass, "cover", "open_cover", "head")
    assert bed.writes == [UP, *STOPS]
    bed.writes.clear()
    await hass.services.async_call(DOMAIN, "moteck_bed_control_routine", {
        **target, "position": "zero_g", "light": "off",
    }, blocking=True)
    await press(hass, "stop")
    assert bed.writes[1:] == [UP, UP_2, *([STOP, STOP_2] * 3)]
    bed.writes.clear()
    # A motor key took over on Bed 1. Bed 2 may still be on its way.
    await act(hass, "cover", "open_cover", "legs")
    bed.writes.clear()
    await press(hass, "stop")
    assert bed.writes == [UP_2, *([STOP, STOP_2] * 3)]


@pytest.mark.parametrize("route", ["cover", "timed_move", "hold_control", "lease"])
async def test_a_motor_key_replaces_a_hold_on_the_other_side(hass, bed, route):
    """The app has one motor timer. Its light and massage keys leave a hold alone."""
    await split(hass, bed)
    bed.report(SEPARATE)
    right = {"device_id": [device(hass, "head_right")]}
    left = {"device_id": [device(hass, "head_left")]}
    hold = asyncio.create_task(hass.services.async_call(DOMAIN, "timed_move", {
        **right, "motor": "head", "direction": "up", "duration_ms": 5_000,
    }, blocking=True))
    await bed.has(UP_2)
    legs = v.MOTORS["t1"]["legs"][0]
    async with asyncio.timeout(2):
        if route == "cover":
            await act(hass, "cover", "open_cover", "legs_left")
        elif route == "timed_move":
            await hass.services.async_call(DOMAIN, "timed_move", {
                **left, "motor": "legs", "direction": "up", "duration_ms": 100,
            }, blocking=True)
        else:
            renewal = {"hold_owner": "card", "hold_generation": 1} if route == "lease" else {}
            await hass.services.async_call(DOMAIN, "hold_control", {
                **left, "control": "legs_up", "duration": 0.25, **renewal,
            }, blocking=True)
        await asyncio.wait((hold,))
    moves = bed.writes.count(UP_2)
    assert bed.writes[: moves + 3] == [UP_2] * moves + STOPS_2
    assert set(bed.writes[moves + 3 : -3]) == {legs} and bed.writes[-3:] == STOPS


@pytest.mark.parametrize("key", ["toggle_light_left", "massage_all_up_left", "preset_flat_left"])
async def test_other_keys_leave_a_hold_on_the_other_side_alone(hass, bed, key):
    await split(hass, bed)
    bed.report("b0080f0103")
    hold = asyncio.create_task(hass.services.async_call(DOMAIN, "timed_move", {
        "device_id": [device(hass, "head_right")], "motor": "head", "direction": "up",
        "duration_ms": 200,
    }, blocking=True))
    await bed.has(UP_2)
    await press(hass, key)
    await hold
    moves = bed.writes.count(UP_2)
    assert moves > 10 and bed.writes[:-1] == [UP_2] * moves + STOPS_2


def bed_device(hass: HomeAssistant) -> str:
    """The bed itself, whose controls move both sides."""
    row = er.async_get(hass).async_get(entity(hass, "button", "stop_both"))
    assert row is not None and row.device_id is not None
    return row.device_id


@pytest.mark.parametrize("lease", [False, True])
@pytest.mark.parametrize("before", ["hold_control", "timed_move", "button"])
@pytest.mark.parametrize("side", ["left", "right", "both"])
async def test_a_hold_after_another_movement_still_moves(hass, bed, side, before, lease):
    await split(hass, bed)
    bed.report(SEPARATE)
    target = {"device_id": [bed_device(hass) if side == "both" else device(hass, f"head_{side}")]}
    frames = {
        "left": [v.MOTORS["t1"]["legs"][0]], "right": [v.MOTORS_BED_2["legs"][0]],
        "both": [v.MOTORS["t1"]["legs"][0], v.MOTORS_BED_2["legs"][0]],
    }[side]

    async def hold(generation: int) -> None:
        renewal = {"hold_owner": "card", "hold_generation": generation} if lease else {}
        await hass.services.async_call(DOMAIN, "hold_control", {
            **target, "control": "legs_up", "duration": 0.25 if lease else 0.1, **renewal,
        }, blocking=True)

    if before == "hold_control":
        await hold(1)
    elif before == "timed_move":
        await hass.services.async_call(DOMAIN, "timed_move", {
            **target, "motor": "legs", "direction": "up", "duration_ms": 100,
        }, blocking=True)
    elif side == "both":
        await press(hass, "legs_up_both")
    else:
        await act(hass, "cover", "open_cover", f"legs_{side}")
    for generation in (2, 3):
        assert set(bed.writes) >= set(frames)
        bed.writes.clear()
        await hold(generation)
    moves = [frame for frame in bed.writes if frame not in v.STOP]
    assert len(moves) >= 2 * len(frames) and set(moves) == set(frames)


async def test_no_control_of_a_bed_with_sides_is_dead(hass, bed):
    """Use every entity once, the way a dashboard does."""
    await split(hass, bed)
    bed.report(SEPARATE)
    rows = list(er.async_get(hass).entities.values())
    assert {row.unique_id.removeprefix(f"{ADDRESS}_") for row in rows if row.disabled_by} == {
        "moteck_bed_control_in_sync_left", "moteck_bed_control_in_sync_right",
    }
    used = 0
    for row in rows:
        key, target = row.unique_id.removeprefix(f"{ADDRESS}_"), {"entity_id": row.entity_id}
        side = key.rpartition("_")[2]
        assert side in ("left", "right", "both"), key
        if row.domain == "binary_sensor" or key.startswith(("connect_", "disconnect_")):
            continue
        calls: list[tuple[str, str, dict[str, Any]]]
        if row.domain == "cover":
            calls = [("cover", f"{name}_cover", target) for name in ("open", "close", "stop")]
        elif row.domain == "select":
            state = hass.states.get(row.entity_id)
            assert state is not None
            calls = [
                ("select", "select_option", {**target, "option": option})
                for option in state.attributes["options"]
            ]
        else:
            assert row.domain == "button", key
            confirmed = "_reset_" in key or "_save_" in key or key.startswith("program_")
            calls = [
                (DOMAIN, "press_confirmed", {**target, "confirmed": True}) if confirmed
                else ("button", "press", target)
            ]
        for domain, service, data in calls:
            bed.writes.clear()
            await hass.services.async_call(domain, service, data, blocking=True)
            if key.startswith(TIME):
                # A choice for the next massage. It sends nothing.
                assert shown(hass, "select", key) == data["option"] and not bed.writes
            else:
                numbers = {bytes.fromhex(frame)[6] for frame in bed.writes}
                assert numbers == {"left": {1}, "right": {2}, "both": {1, 2}}[side], (key, data)
            used += 1
    # Covers 18, selects 12, buttons 42 on the sides and 16 for both.
    assert used == 88


async def test_both_sides_start_a_massage_with_their_own_time(hass, bed):
    entry = await setup(hass, bed, "t1")
    # Chosen before the sides were added, so both sides start from it.
    await act(hass, "select", "select_option", TIME, option="30")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "pair_sides"}
    )
    await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    await hass.async_block_till_done()
    bed.report(SEPARATE)
    up = v.STEPS_T1["all_up"]
    for left, right in ((30, 30), (30, 10), (20, 10)):
        for side, minutes in (("left", left), ("right", right)):
            if shown(hass, "select", f"{TIME}_{side}") != str(minutes):
                await act(hass, "select", "select_option", f"{TIME}_{side}", option=str(minutes))
        bed.writes.clear()
        await press(hass, "massage_all_up_both")
        assert bed.writes == [v.TIME[left][0], up[0], v.TIME[right][1], up[1]]


async def test_a_stalled_link_is_replaced_after_one_timeout(hass, bed, monkeypatch):
    monkeypatch.setattr(controller, "_WRITE_TIMEOUT_S", 0.2)
    runtime = await split(hass, bed)
    bed.report(SEPARATE)
    first = bed.link
    assert first is not None
    first.stalls = lambda frame: frame in (STOP, STOP_2)
    started = asyncio.get_running_loop().time()
    hold = asyncio.create_task(runtime.async_execute_controller_command(
        lambda c: c.hold_control("head_up", 25), side="both"
    ))
    await bed.has(STOP)
    assert asyncio.get_running_loop().time() - started < 0.4
    await hold
    assert bed.writes[-6:] == [STOP, STOP_2] * 3 and first not in bed.links[-6:]


async def test_a_wave_in_sync_is_shown_on_both_sides(hass, bed):
    await split(hass, bed)

    def waves() -> list[str]:
        return [shown(hass, "select", f"{WAVE}_{side}") for side in ("left", "right")]

    bed.report(SEPARATE)
    await act(hass, "select", "select_option", f"{WAVE}_left", option="1")
    await act(hass, "select", "select_option", f"{WAVE}_right", option="2")
    assert waves() == ["1", "2"]
    bed.report("b0080f0003")
    for side, wave in (("left", "1"), ("right", "3")):
        await act(hass, "select", "select_option", f"{WAVE}_{side}", option=wave)
        assert waves() == [wave, wave]
    # The time stays each side's own choice.
    await act(hass, "select", "select_option", f"{TIME}_right", option="20")
    assert shown(hass, "select", f"{TIME}_left") == "10"
    await press(hass, "massage_all_off_left")
    assert waves() == ["unknown", "unknown"]


async def test_the_reported_massage_belongs_to_its_side(hass, bed):
    await split(hass, bed)

    def states() -> list[str]:
        return [
            shown(hass, "binary_sensor", f"moteck_bed_control_{zone}_massage_{side}")
            for side in ("left", "right") for zone in ("head", "legs")
        ]

    bed.report("b0080f0109")
    await hass.async_block_till_done()
    assert states() == ["on", "off", "off", "on"]
    # In sync, Bed 1 stands for the whole bed.
    bed.report("b0080f0009")
    await hass.async_block_till_done()
    assert states() == ["on", "off", "on", "off"]


async def test_the_other_side_can_stop_a_held_motor(hass, bed):
    runtime = await split(hass, bed)
    hold = asyncio.create_task(runtime.async_execute_controller_command(
        lambda c: c.hold_control("head_up", 9_000), side="right"
    ))
    await bed.has(UP_2)
    async with asyncio.timeout(3):
        await press(hass, "stop_left")
        await asyncio.wait((hold,))
    moves = bed.writes.count(UP_2)
    assert bed.writes == [UP_2] * moves + STOPS_2 + STOPS


async def test_a_routine_is_for_the_whole_bed(hass, bed):
    await split(hass, bed)
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(DOMAIN, "moteck_bed_control_routine", {
            "device_id": [device(hass, "head_left")], "light": "on",
        }, blocking=True)
    assert error.value.translation_key == "moteck_bed_control_routine_side"
    assert bed.writes == []
    await hass.services.async_call(DOMAIN, "moteck_bed_control_routine", {
        "device_id": [bed_device(hass)], "massage": "wave", "level": 2, "duration": 30, "light": "off",
    }, blocking=True)
    assert bed.writes == ["b00850ffff320038"]
