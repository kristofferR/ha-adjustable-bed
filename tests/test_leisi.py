"""蕾丝智慧睡眠V8 beds, from setup to the frames each control sends."""

import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.leisi import controller
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.paired_coordinator import SingleAddressPairedCoordinator
from custom_components.adjustable_bed.pairing import supports_single_address_pairing
from custom_components.adjustable_bed.profiles import leisi as app
from custom_components.adjustable_bed.redaction import redact_bundle, redact_data
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.form_helpers import start_new_bed
from tests.leisi_vectors import CONTROLS, FRAMES, SERIALS
from tests.test_detection import _make_service_info

BED = const.BED_TYPE_LEISI
ADDRESS = "AA:BB:CC:DD:EE:78"
STOP, UP, DOWN = FRAMES["stop"], FRAMES["back_up"], FRAMES["back_down"]
BOTH, LEFT, RIGHT = (FRAMES[f"select_{side}"] for side in ("both", "left", "right"))
TAP_MS = 40


class Characteristic:
    def __init__(self, handle: int, uuid: str, *properties: str) -> None:
        self.handle, self.uuid, self.properties = handle, uuid, list(properties)
        self.descriptors: list[Any] = []
        self.description = ""


class Service:
    def __init__(self, uuid: str, *characteristics: Characteristic) -> None:
        self.uuid, self.characteristics, self.handle = uuid, list(characteristics), 1
        self.description = ""


def services(*properties: tuple[str, ...]) -> list[Service]:
    """The bed's service, listed in the wrong order, after another one that also accepts writes."""
    chars = [
        Characteristic(20 + index, f"0000fff{index + 1}-0000-1000-8000-00805f9b34fb", *names)
        for index, names in enumerate(properties)
    ]
    return [
        Service("0000ffe0-0000-1000-8000-00805f9b34fb", Characteristic(5, "0000ffe1", "write")),
        Service(app.SERVICE, *reversed(chars)),
    ]


class Link:
    """One Bluetooth connection to the bed."""

    def __init__(self, bed: Bed, on_disconnect: Callable[[Any], None]) -> None:
        self.bed, self.on_disconnect = bed, on_disconnect
        self.is_connected, self.address, self.mtu_size = True, ADDRESS, 185
        self.services = bed.services
        self.stalled = False

    async def write_gatt_char(self, char, data, response) -> None:
        assert response is True and char.handle == self.bed.writer
        if not self.is_connected:
            raise BleakError("Not connected")
        frame = bytes(data).hex()
        if self.bed.refuse(frame):
            raise BleakError("Refused")
        if self.stalled:
            await asyncio.Event().wait()
        self.bed.links.append(self)
        self.bed.writes.append(frame)
        self.bed.wrote.set()

    def drop(self) -> None:
        self.is_connected = False
        self.on_disconnect(self)

    async def disconnect(self) -> None:
        if self.is_connected:
            self.drop()

    async def read_gatt_char(self, *_args, **_kwargs) -> bytearray:
        raise AssertionError("The app reads nothing")

    async def start_notify(self, *_args, **_kwargs) -> None:
        raise AssertionError("The app subscribes to nothing")


class Bed:
    """The receiver, across every connection to it."""

    def __init__(self) -> None:
        self.services = services(
            ("notify",), ("write-without-response",), ("read", "write"), ("write",)
        )
        self.writer = 22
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

    async def has(self, frame: str) -> None:
        """Wait until this frame arrived."""
        async with asyncio.timeout(5):
            while frame not in self.writes:
                self.wrote.clear()
                await self.wrote.wait()

    def lose_link(self) -> Link:
        assert self.link is not None
        lost = self.link
        lost.drop()
        return lost


@pytest.fixture
def bed(mock_coordinator_connected, monkeypatch) -> Bed:
    receiver = Bed()
    monkeypatch.setattr(controller, "_UNSTOPPED", {})
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        AsyncMock(side_effect=receiver.connect),
    )
    monkeypatch.setattr(app, "TAP_MS", TAP_MS)
    return receiver


async def setup(
    hass: HomeAssistant, bed: Bed, layout: str = "standard", *, massage: bool = True
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Bed", unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
            const.CONF_PRODUCT_TYPE: layout, const.CONF_HAS_MASSAGE: massage,
            const.CONF_MOTOR_COUNT: 3 if layout == "lumbar" else 2,
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_PREFERRED_ADAPTER: "auto",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not bed.writes  # The app selects the left side here. Home Assistant sends nothing.
    return entry


async def split(hass: HomeAssistant, bed: Bed) -> SingleAddressPairedCoordinator:
    """Turn on the Left and Right controls from the Configure menu."""
    entry = await setup(hass, bed, "sides")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "pair_sides" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "pair_sides"}
    )
    await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    await hass.async_block_till_done()
    bed.writes.clear()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, SingleAddressPairedCoordinator)
    return runtime


def entity(hass: HomeAssistant, domain: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
    assert found is not None, sorted(e.unique_id for e in er.async_get(hass).entities.values())
    return found


def device(hass: HomeAssistant, key: str) -> str:
    row = er.async_get(hass).async_get(entity(hass, "cover", key))
    assert row is not None and row.device_id is not None
    return row.device_id


async def act(hass: HomeAssistant, domain: str, service: str, key: str, **data: Any) -> None:
    await hass.services.async_call(
        domain, service, {"entity_id": entity(hass, domain, key), **data}, blocking=True
    )


async def control(hass: HomeAssistant, action: str, side: str = "") -> None:
    """Use the entity that offers one of the app's controls."""
    suffix = f"_{side}" if side else ""
    if action.endswith(("_up", "_down")):
        motor, _, direction = action.rpartition("_")
        await act(hass, "cover", "open_cover" if direction == "up" else "close_cover", motor + suffix)
    elif "_massage_" in action:
        key, _, level = action.rpartition("_")
        await act(
            hass, "number", "set_value", f"controller_number_leisi_{key}{suffix}", value=int(level)
        )
    elif action.startswith("light_"):
        await act(hass, "light", f"turn_{action.removeprefix('light_')}", f"under_bed_lights{suffix}")
    else:
        await act(hass, "button", "press", action + suffix)


def expected(action: str) -> list[str]:
    frame = FRAMES[action]
    return [frame, STOP] if action.endswith(("_up", "_down")) else [frame]


# Discovery and setup


@pytest.mark.parametrize(("name", "layout"), SERIALS)
def test_only_a_known_serial_number_is_discovered(name, layout):
    for uuids in ([], [app.SERVICE]):
        info = _make_service_info(name=name, service_uuids=uuids)
        for result in (detect_new_bed(info), detect_bed_type_detailed(info)):
            assert (result.bed_type, result.confidence >= 0.7) == (
                (BED, True) if layout else (None, False)
            )


@pytest.mark.parametrize(("name", "layout"), SERIALS)
async def test_setup_asks_for_the_layout_and_preselects_a_known_one(hass, name, layout):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    info = _make_service_info(name=name, address=ADDRESS)
    with patch(
        "homeassistant.components.bluetooth.async_last_service_info", return_value=info
    ):
        form = await start_new_bed(flow, "typed", BED, ADDRESS)
    fields = {str(key): key for key in form["data_schema"].schema}
    question = fields[const.CONF_PRODUCT_TYPE]
    preselected = None if question.default is vol.UNDEFINED else question.default()
    assert preselected == layout
    assert const.CONF_MOTOR_COUNT not in fields and not const.requires_pairing(BED)


@pytest.mark.parametrize("layout", app.LAYOUTS)
async def test_every_control_of_a_layout_sends_its_frame(hass, bed, layout):
    await setup(hass, bed, layout)
    offered = [action for action, _, layouts in CONTROLS if layout in layouts]
    for action in offered:
        if action.startswith("select_"):
            continue  # No control of its own: it goes before every other frame.
        bed.writes.clear()
        await control(hass, action)
        assert bed.writes == ([BOTH] if layout == "sides" else []) + expected(action), action
    motors = {e.unique_id for e in er.async_get(hass).entities.values() if e.domain == "cover"}
    assert (f"{ADDRESS}_lumbar" in motors) is (layout == "lumbar")
    assert len(motors) == len(app.LAYOUTS[layout].motors)


async def test_massage_is_offered_only_when_the_bed_has_it(hass, bed):
    await setup(hass, bed, massage=False)
    assert not [e for e in er.async_get(hass).entities.values() if e.domain == "number"]


async def test_a_device_without_the_command_channel_is_refused(hass, bed):
    bed.services = services(("notify",), ("write-without-response",))
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: "standard", const.CONF_PREFERRED_ADAPTER: "auto",
    })
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert not bed.writes


# Movement


@pytest.mark.parametrize("ending", ["stop", "caller", "unload", "disconnect"])
async def test_a_hold_that_ends_early_still_sends_stop(hass, bed, ending):
    entry = await setup(hass, bed)
    runtime = entry_runtime(hass, entry.entry_id)
    hold = asyncio.create_task(
        runtime.async_execute_controller_command(lambda c: c.hold_control("back_up", 9_000))
    )
    await bed.has(UP)
    async with asyncio.timeout(3):
        if ending == "stop":
            await act(hass, "button", "press", "stop")
        elif ending == "caller":
            hold.cancel()
        elif ending == "unload":
            await hass.config_entries.async_unload(entry.entry_id)
        else:
            await act(hass, "button", "press", "disconnect")
        await asyncio.wait((hold,))
    assert bed.writes[:2] == [UP, STOP] and set(bed.writes[2:]) <= {STOP}


async def test_a_lease_that_runs_out_sends_stop(hass, bed):
    entry = await setup(hass, bed)
    runtime = entry_runtime(hass, entry.entry_id)
    async with asyncio.timeout(3):
        await runtime.async_execute_controller_command(
            lambda c: c.hold_control("back_up", 9_000), lease=HoldLease("card", 1, "back_up", 0.05)
        )
    assert bed.writes == [UP, STOP]


async def test_a_timed_move_sends_one_frame_and_stop(hass, bed):
    await setup(hass, bed, "lumbar")
    await hass.services.async_call(DOMAIN, "timed_move", {
        "device_id": [device(hass, "back")], "motor": "lumbar", "direction": "up", "duration_ms": 100,
    }, blocking=True)
    assert bed.writes == [FRAMES["lumbar_up"], STOP]


async def test_a_preset_runs_by_itself_until_stop(hass, bed):
    await setup(hass, bed)
    await control(hass, "leisi_movie")
    assert bed.writes == [FRAMES["leisi_movie"]]
    await act(hass, "button", "press", "stop")
    assert bed.writes == [FRAMES["leisi_movie"], STOP]


async def lose_link_while_moving(hass, bed, entry, *, reachable: bool) -> Link:
    runtime = entry_runtime(hass, entry.entry_id)
    hold = asyncio.create_task(
        runtime.async_execute_controller_command(lambda c: c.hold_control("back_up", 9_000))
    )
    await bed.has(UP)
    bed.reachable = reachable
    lost = bed.lose_link()
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError):
            await hold
    return lost


async def test_a_lost_link_is_reopened_to_send_stop(hass, bed):
    lost = await lose_link_while_moving(hass, bed, await setup(hass, bed), reachable=True)
    assert bed.writes == [UP, STOP] and lost not in bed.links[1:]


async def test_a_link_that_stops_answering_is_replaced_to_send_stop(hass, bed, monkeypatch):
    monkeypatch.setattr(controller, "_WRITE_TIMEOUT", 0.05)
    entry = await setup(hass, bed)
    hold = asyncio.create_task(entry_runtime(hass, entry.entry_id).async_execute_controller_command(
        lambda c: c.hold_control("back_up", 100)
    ))
    await bed.has(UP)
    stalled = bed.link
    assert stalled is not None and stalled.is_connected
    stalled.stalled = True
    async with asyncio.timeout(3):
        await hold
    assert bed.writes == [UP, STOP]
    assert not stalled.is_connected and bed.links[1] is not stalled


@pytest.mark.parametrize("then", ["preset", "stop", "reload"])
async def test_a_bed_out_of_reach_is_stopped_once_it_is_back(hass, bed, then):
    entry = await setup(hass, bed)
    await lose_link_while_moving(hass, bed, entry, reachable=False)
    assert bed.writes == [UP]
    bed.writes.clear()
    bed.reachable = True
    if then == "reload":
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert bed.writes == [STOP]
    elif then == "stop":
        await control(hass, "stop")
    await control(hass, "leisi_movie")
    movie = FRAMES["leisi_movie"]
    # Connecting stops the movement. The Stop button adds its own STOP, and nothing comes later.
    assert bed.writes == [*([STOP] * (2 if then == "stop" else 1)), movie]


# Sides


async def test_each_side_is_selected_before_every_command(hass, bed):
    await split(hass, bed)
    for side, select in (("left", LEFT), ("right", RIGHT)):
        for action in (
            "back_up", "legs_down", "preset_flat", "preset_zero_g", "leisi_yoga",
            "back_massage_2", "legs_massage_0", "light_on", "stop",
        ):
            bed.writes.clear()
            await control(hass, action, side)
            assert bed.writes == [select, *expected(action)], (side, action)
    # The other phone app, the remote or a new connection may have changed the bed's side.
    bed.writes.clear()
    await control(hass, "preset_flat", "right")
    bed.lose_link()
    await control(hass, "preset_flat", "right")
    assert bed.writes == [RIGHT, FRAMES["preset_flat"]] * 2


async def test_both_sides_move_with_the_whole_bed_selected(hass, bed):
    runtime = await split(hass, bed)
    await act(hass, "button", "press", "preset_flat_both")
    await runtime.async_execute_controller_command(
        lambda c: c.hold_control("back_down", 5), side="both"
    )
    await act(hass, "button", "press", "stop_both")
    assert bed.writes == [BOTH, FRAMES["preset_flat"], BOTH, DOWN, STOP, BOTH, STOP]


async def test_a_failed_selection_moves_nothing(hass, bed):
    await split(hass, bed)
    bed.refuse = lambda frame: frame == RIGHT
    with pytest.raises(HomeAssistantError):
        await control(hass, "back_up", "right")
    assert bed.writes == []
    # STOP still goes out, and the action reports that the side was not selected.
    with pytest.raises(HomeAssistantError):
        await control(hass, "stop", "right")
    assert bed.writes == [STOP]


async def test_a_side_that_lost_its_link_is_selected_again_to_stop(hass, bed):
    runtime = await split(hass, bed)
    hold = asyncio.create_task(runtime.async_execute_controller_command(
        lambda c: c.hold_control("back_up", 9_000), side="right"
    ))
    await bed.has(UP)
    lost = bed.lose_link()
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError):
            await hold
    assert bed.writes == [RIGHT, UP, RIGHT, STOP]
    assert bed.links[:2] == [lost] * 2 and lost not in bed.links[2:]


async def test_an_unstopped_side_is_stopped_before_the_other_one_moves(hass, bed):
    runtime = await split(hass, bed)
    hold = asyncio.create_task(runtime.async_execute_controller_command(
        lambda c: c.hold_control("back_up", 9_000), side="left"
    ))
    await bed.has(UP)
    bed.refuse = lambda frame: frame == STOP
    hold.cancel()
    await asyncio.wait((hold,))
    bed.refuse = lambda _frame: False
    bed.writes.clear()
    await control(hass, "preset_flat", "right")
    await control(hass, "preset_flat", "right")
    preset = [RIGHT, FRAMES["preset_flat"]]
    assert bed.writes == [LEFT, STOP, *preset, *preset]


async def test_one_side_stops_at_once_while_the_other_is_held(hass, bed):
    runtime = await split(hass, bed)
    hold = asyncio.create_task(runtime.async_execute_controller_command(
        lambda c: c.hold_control("back_up", 9_000), side="left"
    ))
    await bed.has(UP)
    async with asyncio.timeout(3):
        await control(hass, "stop", "right")
        await asyncio.wait((hold,))
    # The held side stops first, while it is still the selected one.
    assert bed.writes == [LEFT, UP, STOP, RIGHT, STOP]


async def test_the_shown_state_belongs_to_its_side(hass, bed):
    await split(hass, bed)

    def shown() -> list[str]:
        return [
            hass.states.get(entity(hass, domain, f"{key}_{side}")).state
            for domain, key in (
                ("number", "controller_number_leisi_back_massage"), ("light", "under_bed_lights"),
            )
            for side in ("left", "right")
        ]

    assert shown() == ["unknown"] * 4
    await control(hass, "back_massage_3", "left")
    await control(hass, "light_on", "right")
    assert shown() == ["3.0", "unknown", "unknown", "on"]
    bed.refuse = lambda frame: frame == LEFT
    with pytest.raises(HomeAssistantError):
        await control(hass, "back_massage_1", "left")
    assert shown() == ["3.0", "unknown", "unknown", "on"]


@pytest.mark.parametrize(("layout", "sides"), [("standard", False), ("lumbar", False), ("sides", True)])
async def test_only_one_layout_has_sides(hass, bed, layout, sides):
    entry = await setup(hass, bed, layout)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert ("pair_sides" in result["menu_options"]) is sides
    assert supports_single_address_pairing(BED, product_type=layout) is sides


# Times saved on the bed


async def at_night(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.config.async_set_time_zone("Europe/Oslo")
    now = datetime(2026, 12, 20, 23, 59, 8, tzinfo=ZoneInfo("Europe/Oslo"))
    with patch("homeassistant.util.dt.now", return_value=now):
        await hass.services.async_call(DOMAIN, service, data, blocking=True)


async def test_the_wake_and_sleep_times(hass, bed):
    await setup(hass, bed)
    target = {"device_id": [device(hass, "back")]}
    await at_night(hass, "set_alarm", **target, enabled=True, time="07:30")
    await at_night(hass, "set_alarm", **target, enabled=True, time="22:15", wake_action="flat")
    await at_night(hass, "set_alarm", **target, enabled=False, time="07:30")
    await at_night(hass, "set_alarm", **target, enabled=False, wake_action="flat")
    assert bed.writes == [
        "050e235908073001004f0d", "051e235908221501005f0d",
        "050e235908073000004e0d", "051e23590800000000690d",
    ]
    # The app has no days to choose from.
    with pytest.raises(ServiceValidationError):
        await at_night(
            hass, "set_alarm", **target, enabled=True, time="07:30", weekdays=["monday"]
        )


async def test_the_snore_response(hass, bed):
    await setup(hass, bed)
    target = {"device_id": [device(hass, "back")]}
    hours = {"start_time": "22:00", "end_time": "06:30"}
    await at_night(hass, "leisi_snore_response", **target, **hours, enabled=True, sensitivity="high")
    await at_night(hass, "leisi_snore_response", **target, **hours, enabled=False)
    assert bed.writes == ["052e22000630000102003c0d", "052e22000630000001003e0d"]
    with pytest.raises(ServiceValidationError) as error:
        await at_night(hass, "leisi_snore_response", **target, enabled=True, start_time="22:00")
    assert error.value.translation_key == "leisi_snore_times_required"
    assert len(bed.writes) == 2


async def test_each_side_has_its_own_times(hass, bed):
    await split(hass, bed)
    for side, select in (("left", LEFT), ("right", RIGHT)):
        bed.writes.clear()
        target = {"device_id": [device(hass, f"back_{side}")]}
        await at_night(hass, "set_alarm", **target, enabled=True, time="07:30")
        await at_night(
            hass, "leisi_snore_response", **target,
            enabled=True, start_time="22:00", end_time="06:30", sensitivity="high",
        )
        assert bed.writes == [
            select, "050e235908073001004f0d", select, "052e22000630000102003c0d",
        ]


# Privacy


def test_shared_reports_hide_whose_bed_it_is():
    report = {"device": {"local_name": "EC205ABC0200001"}, "log": "Found EC205ABC0200001 (ec205abc0200001_back)"}
    for redact in (redact_data, redact_bundle):
        result = redact(report)
        assert result["device"]["local_name"] == "EC205***02**REDACTED**"
        assert "ABC" not in str(result).upper() and "00001" not in str(result)
    # Another model of the same maker, which the user adds by hand.
    assert redact_bundle({"local_name": "EC310XYZ0500001"}) == {"local_name": "EC310***05**REDACTED**"}
    # A payload is not a serial number.
    assert redact_bundle({"hex": "ec31012345678901"}) == {"hex": "ec31012345678901"}
    assert redact_bundle({"hex": "05ec20412345678901"}) == {"hex": "05ec20412345678901"}
