"""The MOBE motion bed, from its shared Bluetooth name to the frames a user sends."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds import mobe_motionbed
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.profiles import mobe_motionbed as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_snapshot import FakeServices
from tests import mobe_motionbed_vectors as v
from tests.form_helpers import NEW_BED_ROUTES, form_fields, start_new_bed
from tests.test_config_flow import _advance_progress, _PatchGate, _settings
from tests.test_detection import _make_service_info

BED = const.BED_TYPE_MOBE_MOTIONBED
ADDRESS = "AA:BB:CC:DD:EE:94"
WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
# Shortened app timing. tests/test_wire_mobe_motionbed.py pins the real one.
REFRESH_MS = 20


class Link:
    """One Bluetooth connection to the bed."""

    def __init__(self, bed: Bed, on_disconnect: Callable[[Any], None]) -> None:
        self.bed, self.on_disconnect = bed, on_disconnect
        self.is_connected = True
        self.address, self.mtu_size = ADDRESS, 247
        self.stalled = False
        self.callback: Callable[[Any, bytearray], None] | None = None
        self.services = FakeServices(
            {"services": {app.SERVICE: list(bed.properties)}, "properties": bed.properties}
        )
        self.chars = {char.uuid: char for char in self.services.characteristics.values()}

    async def start_notify(self, char, callback, **_kwargs) -> None:
        assert char is self.chars[NOTIFY]
        self.callback = callback

    async def stop_notify(self, char) -> None:
        if self.stalled:
            await asyncio.Event().wait()
        self.callback = None

    async def read_gatt_char(self, char, **_kwargs) -> bytearray:
        raise BleakError("Not readable")

    async def write_gatt_char(self, char, data, response) -> None:
        assert char is self.chars[WRITE] and response is False and self.callback is not None
        if not self.is_connected:
            raise BleakError("Not connected")
        await asyncio.sleep(0)
        if self.stalled:
            await asyncio.Event().wait()
        self.bed.receive(self, bytes(data).hex())

    def notify(self, frame: str) -> None:
        assert self.callback is not None
        self.callback(self.chars[NOTIFY], bytearray.fromhex(frame))

    def drop(self) -> None:
        self.is_connected = False
        self.on_disconnect(self)

    async def disconnect(self) -> None:
        if self.is_connected:
            self.drop()


class Bed:
    """The receiver, across every connection to it."""

    def __init__(self) -> None:
        self.properties = {WRITE: ["write-without-response"], NOTIFY: ["notify"]}
        self.reachable = self.answers = True
        self.writes: list[str] = []
        self.links: list[Link] = []
        self.wrote = asyncio.Event()
        self.replies = {v.STOP: v.STOP}
        self.fails: Callable[[str], bool] = lambda _frame: False

    @property
    def link(self) -> Link:
        return self.links[-1]

    @property
    def moved(self) -> list[str]:
        """What was sent, without the session starts and the repeats of a held frame."""
        frames = [frame for frame in self.writes if frame != v.INIT]
        return [f for i, f in enumerate(frames) if i == 0 or f != frames[i - 1]]

    async def connect(self, *_args, disconnected_callback, **_kwargs) -> Link:
        if not self.reachable:
            raise BleakError("Out of range")
        self.links.append(Link(self, disconnected_callback))
        return self.link

    def receive(self, link: Link, frame: str) -> None:
        if self.fails(frame):
            raise BleakError("Refused")
        self.writes.append(frame)
        self.wrote.set()
        if frame == v.INIT:
            if self.answers:
                link.notify(v.INIT_REPLY)
        elif reply := self.replies.get(frame):
            link.notify(reply)

    async def saw(self, frame: str) -> None:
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
    monkeypatch.setattr(app, "REFRESH_MS", REFRESH_MS)
    for name in ("INIT_DELAY_S", "INIT_WAIT_S", "RELEASE_TO_STOP_S", "STOP_WAIT_S", "BUSY_RETRY_S", "BUSY_REPLY_S"):
        monkeypatch.setattr(app, name, 0.02)
    monkeypatch.setattr(app, "ARRIVAL_MIN_S", 0.03)
    return receiver


async def setup(hass: HomeAssistant, bed: Bed) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Bed", unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
            const.CONF_MOTOR_COUNT: 2, const.CONF_HAS_MASSAGE: False,
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_PREFERRED_ADAPTER: "auto",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def entity(hass: HomeAssistant, domain: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
    assert found is not None, sorted(e.unique_id for e in er.async_get(hass).entities.values())
    return found


async def act(hass: HomeAssistant, domain: str, service: str, key: str) -> None:
    await hass.services.async_call(
        domain, service, {"entity_id": entity(hass, domain, key)}, blocking=True
    )


async def confirm(hass: HomeAssistant, key: str) -> None:
    await hass.services.async_call(
        DOMAIN, "press_confirmed", {"entity_id": entity(hass, "button", key), "confirmed": True},
        blocking=True,
    )


def running(hass: HomeAssistant) -> str:
    state = hass.states.get(entity(hass, "binary_sensor", "mobe_motionbed_preset_running"))
    assert state is not None
    return state.state


def hold(hass: HomeAssistant, entry: MockConfigEntry, **kwargs: Any) -> asyncio.Task[Any]:
    return asyncio.create_task(entry_runtime(hass, entry.entry_id).async_execute_controller_command(
        lambda ctrl: ctrl.hold_control("back_up", 9_000), **kwargs,
    ))


# Codec


def test_the_profile_builds_every_frozen_frame():
    assert (app.INIT.hex(), app.RELEASE.hex(), app.STOP.hex()) == (v.INIT, v.RELEASE, v.STOP)
    assert app.INIT_REPLY.hex() == v.INIT_REPLY
    for built, frozen in ((app.MOVES, v.MOVES), (app.PRESETS, v.PRESETS), (app.SAVES, v.SAVES)):
        assert {name: frame.hex() for name, frame in built.items()} == frozen
    assert all(app.preset_refused(bytes.fromhex(report)) for report in v.REFUSALS)
    assert not any(app.preset_refused(bytes.fromhex(report)) for report in v.NOT_REFUSALS)


# Discovery and setup


@pytest.mark.parametrize(("name", "services"), [("Smartbed1234", []), ("Bed", [app.SERVICE])])
def test_the_shared_name_and_service_only_offer_the_app(name, services):
    info = _make_service_info(name, ADDRESS, services)
    result, configured = detect_new_bed(info), detect_bed_type_detailed(info)
    assert BED in (result.ambiguous_types or ())
    # Whatever led before still leads, and a bed already set up is not questioned.
    assert result.bed_type == configured.bed_type != BED
    assert BED not in (configured.ambiguous_types or ())


@pytest.mark.parametrize("name", ["Bed Smartbed", "OKIN-BLE00", "Thermostat"])
def test_other_names_are_not_offered_the_app(name):
    assert BED not in (detect_new_bed(_make_service_info(name, ADDRESS)).ambiguous_types or ())


@pytest.mark.parametrize("route", NEW_BED_ROUTES)
async def test_setup_asks_nothing_about_the_bed(hass, route):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = _make_service_info("Smartbed1234", ADDRESS)
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, route, BED, address=ADDRESS)
    assert form["step_id"] == "finish_settings"
    assert not {"motor_count", "has_massage", "protocol_variant"} & form_fields(form["data_schema"]).keys()


async def test_discovery_leads_to_a_bed_with_this_app(hass, bed, enable_custom_integrations):
    info = _make_service_info("Smartbed1234", ADDRESS)
    manager = hass.config_entries.flow
    link = Link(bed, lambda _link: None)
    with (
        patch.object(bluetooth, "async_last_service_info", return_value=info),
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=link)),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await manager.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
        assert result["step_id"] == "bluetooth_disambiguate"
        result = await manager.async_configure(result["flow_id"], {"bed_type_choice": BED})
        result = await _settings(hass, result, {CONF_NAME: "Bed"})
        result = await _advance_progress(hass, result)
        if result["type"] is FlowResultType.FORM:
            result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    data = result["data"]
    assert (data[const.CONF_BED_TYPE], data[const.CONF_MOTOR_COUNT]) == (BED, 2)
    assert not bed.writes


# Session


async def test_connecting_starts_the_session_and_sends_nothing_else(hass, bed):
    await setup(hass, bed)
    assert bed.writes == [v.INIT]
    assert running(hass) == "off"


async def test_a_late_answer_still_starts_the_session(hass, bed):
    bed.fails = lambda frame: len(bed.writes) < 1 and not bed.writes.append("lost")
    await setup(hass, bed)
    assert bed.writes == ["lost", v.INIT]


async def test_a_bed_that_does_not_answer_takes_no_control_and_says_why(hass, bed):
    await setup(hass, bed)
    await bed.link.disconnect()
    bed.writes.clear()
    bed.answers = False
    with pytest.raises(HomeAssistantError) as error:
        await act(hass, "button", "press", "preset_flat")
    assert error.value.translation_key == "mobe_motionbed_no_answer"
    assert set(bed.writes) == {v.INIT} and len(bed.writes) % app.INIT_WRITES == 0
    assert not bed.link.is_connected


@pytest.mark.parametrize("missing", [WRITE, NOTIFY])
async def test_a_device_without_the_controls_is_explained(hass, bed, missing):
    await setup(hass, bed)
    await bed.link.disconnect()
    del bed.properties[missing]
    with pytest.raises(HomeAssistantError) as error:
        await act(hass, "button", "press", "preset_flat")
    assert error.value.translation_key == "mobe_motionbed_receiver"


# Movement


async def test_a_press_moves_one_section_and_releases_it(hass, bed):
    await setup(hass, bed)
    for service, key, control in (
        ("open_cover", "back", "back_up"), ("close_cover", "back", "back_down"),
        ("open_cover", "legs", "legs_up"), ("close_cover", "legs", "legs_down"),
    ):
        bed.writes.clear()
        await act(hass, "cover", service, key)
        assert bed.writes == [v.MOVES[control]] * 2 + [v.RELEASE, v.STOP]


@pytest.mark.parametrize("ending", ["stop", "caller", "unload", "another motor"])
async def test_a_hold_that_ends_early_is_always_released(hass, bed, ending):
    entry = await setup(hass, bed)
    task = hold(hass, entry)
    await bed.saw(v.MOVES["back_up"])
    async with asyncio.timeout(3):
        if ending == "stop":
            await act(hass, "button", "press", "stop")
        elif ending == "caller":
            task.cancel()
        elif ending == "unload":
            await hass.config_entries.async_unload(entry.entry_id)
        else:
            await act(hass, "cover", "open_cover", "legs")
        await asyncio.wait((task,))
    assert bed.moved[:3] == [v.MOVES["back_up"], v.RELEASE, v.STOP]
    after = [v.MOVES["legs_up"], v.RELEASE, v.STOP] if ending == "another motor" else []
    assert bed.moved[3:] == after


@pytest.mark.parametrize("lease", [None, HoldLease("card", 1, "back_up", 5)])
async def test_a_lost_link_is_reopened_to_send_stop(hass, bed, lease):
    entry = await setup(hass, bed)
    task = hold(hass, entry, **({"lease": lease} if lease else {}))
    await bed.saw(v.MOVES["back_up"])
    bed.link.drop()
    async with asyncio.timeout(3):
        await asyncio.wait((task,))
    if lease is None:
        assert isinstance(task.exception(), HomeAssistantError)
    assert bed.moved == [v.MOVES["back_up"], v.STOP]
    assert len(bed.links) == 2


async def test_a_link_lost_before_the_echo_gets_stop_again(hass, bed):
    """A write without response can succeed although the bed never got it."""
    await setup(hass, bed)
    first = bed.link
    bed.replies.clear()
    task = asyncio.create_task(act(hass, "button", "press", "stop"))
    await bed.saw(v.STOP)
    bed.replies[v.STOP] = v.STOP
    first.drop()
    await task
    assert bed.writes[-3:] == [v.STOP, v.INIT, v.STOP]


async def test_a_stalled_link_is_replaced_to_send_stop(hass, bed, monkeypatch):
    monkeypatch.setattr(mobe_motionbed, "_WRITE_TIMEOUT_S", 0.05)
    entry = await setup(hass, bed)
    task = hold(hass, entry)
    await bed.saw(v.MOVES["back_up"])
    stalled = bed.link
    stalled.stalled = True
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError):
            await task
    assert bed.moved == [v.MOVES["back_up"], v.STOP]
    assert not stalled.is_connected and bed.link is not stalled


async def test_an_unreachable_bed_reports_that_stop_was_not_sent(hass, bed, caplog):
    entry = await setup(hass, bed)
    task = hold(hass, entry)
    await bed.saw(v.MOVES["back_up"])
    bed.reachable = False
    bed.link.drop()
    with pytest.raises(HomeAssistantError):
        await task
    assert "Could not stop the bed after a failed movement" in caplog.text


async def test_stop_repeats_until_the_bed_echoes_it(hass, bed):
    await setup(hass, bed)
    bed.replies.clear()
    bed.writes.clear()
    await act(hass, "button", "press", "stop")
    assert bed.writes == [v.STOP] * 8
    bed.writes.clear()
    bed.replies[v.STOP] = v.STOP + "00"  # The app reads only the first six bytes.
    await act(hass, "button", "press", "stop")
    assert bed.writes == [v.STOP]


async def test_a_failed_release_or_stop_write_does_not_end_the_stop(hass, bed):
    await setup(hass, bed)
    bed.writes.clear()
    failures = {v.RELEASE: 1, v.STOP: 2}

    def fails(frame: str) -> bool:
        failures[frame] = failures.get(frame, 0) - 1
        return failures[frame] >= 0

    bed.fails = fails
    await act(hass, "cover", "open_cover", "back")
    assert bed.moved == [v.MOVES["back_up"], v.STOP]
    assert failures[v.STOP] == -1 and len(bed.links) == 1


# Presets


@pytest.mark.parametrize(("key", "name"), [
    ("preset_flat", "flat"), ("preset_tv", "tv"), ("preset_zero_g", "zero_g"),
    ("preset_anti_snore", "anti_snore"), ("mobe_motionbed_wake_up", "wake_up"),
    ("preset_memory_1", "memory_1"),
])
async def test_a_preset_is_one_frame_until_it_arrives(hass, bed, key, name):
    await setup(hass, bed)
    bed.writes.clear()
    await act(hass, "button", "press", key)
    assert bed.writes == [v.PRESETS[name]]
    assert running(hass) == "on"
    await asyncio.sleep(0.03)
    bed.link.notify(v.STOP)
    assert running(hass) == "off"
    await act(hass, "button", "press", "stop")
    assert bed.writes == [v.PRESETS[name], v.STOP]


async def test_a_preset_is_assumed_over_after_a_while(hass, bed, monkeypatch):
    monkeypatch.setattr(app, "PRESET_MAX_S", 0.06)
    await setup(hass, bed)
    await act(hass, "button", "press", "preset_flat")
    assert running(hass) == "on"
    await asyncio.sleep(0.07)
    assert running(hass) == "off"


async def test_a_refused_preset_is_sent_once_more(hass, bed):
    await setup(hass, bed)
    bed.writes.clear()
    flat = v.PRESETS["flat"]
    bed.replies[flat] = v.REFUSALS[0]
    task = asyncio.create_task(act(hass, "button", "press", "preset_flat"))
    await bed.saw(flat)
    del bed.replies[flat]
    await task
    assert bed.writes == [flat, flat]
    assert running(hass) == "on"
    bed.replies[flat] = v.REFUSALS[0]
    with pytest.raises(HomeAssistantError) as error:
        await act(hass, "button", "press", "preset_flat")
    assert error.value.translation_key == "mobe_motionbed_busy"
    assert bed.writes == [flat] * 4
    # The bed was busy, perhaps with the earlier preset, so it still counts as moving.
    assert running(hass) == "on"
    with pytest.raises(ServiceValidationError) as moving:
        await confirm(hass, "mobe_motionbed_save_tv")
    assert moving.value.translation_key == "mobe_motionbed_moving"


async def test_stop_during_a_preset_sends_no_motor_release(hass, bed, monkeypatch):
    monkeypatch.setattr(app, "BUSY_REPLY_S", 9)
    await setup(hass, bed)
    bed.writes.clear()
    task = asyncio.create_task(act(hass, "button", "press", "preset_zero_g"))
    await bed.saw(v.PRESETS["zero_g"])
    async with asyncio.timeout(3):
        await act(hass, "button", "press", "stop")
        await asyncio.wait((task,))
    assert bed.moved == [v.PRESETS["zero_g"], v.STOP]
    assert running(hass) == "off"


async def test_a_preset_whose_link_drops_is_left_to_run(hass, bed, monkeypatch):
    monkeypatch.setattr(app, "BUSY_REPLY_S", 9)
    await setup(hass, bed)
    bed.writes.clear()
    task = asyncio.create_task(act(hass, "button", "press", "preset_flat"))
    await bed.saw(v.PRESETS["flat"])
    bed.link.drop()
    async with asyncio.timeout(3):
        await task
    assert bed.moved == [v.PRESETS["flat"]]


async def test_a_running_preset_survives_a_reconnect(hass, bed):
    await setup(hass, bed)
    await act(hass, "button", "press", "preset_flat")
    await bed.link.disconnect()
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError) as error:
        await confirm(hass, "mobe_motionbed_save_tv")
    assert error.value.translation_key == "mobe_motionbed_moving"
    assert running(hass) == "on"


# Saves


async def test_every_save_needs_confirmation(hass, bed):
    entry = await setup(hass, bed)
    bed.writes.clear()
    keys = {
        name: "program_memory_1" if name == "memory_1" else f"mobe_motionbed_save_{name}"
        for name in v.SAVES
    }
    for key in keys.values():
        with pytest.raises(ServiceValidationError) as error:
            await act(hass, "button", "press", key)
        assert error.value.translation_key == "button_confirmation_required"
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    call = {"device_id": [device.id], "preset": 1}
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(DOMAIN, "save_preset", call, blocking=True)
    assert error.value.translation_key == "button_confirmation_required"
    assert not bed.writes
    for name, key in keys.items():
        await confirm(hass, key)
        assert bed.writes.pop() == v.SAVES[name]
    await hass.services.async_call(DOMAIN, "save_preset", {**call, "confirmed": True}, blocking=True)
    assert bed.writes == [v.SAVES["memory_1"]]


async def test_a_factory_position_is_not_overwritten_while_a_preset_runs(hass, bed):
    await setup(hass, bed)
    await act(hass, "button", "press", "preset_flat")
    bed.writes.clear()
    for name in ("zero_g", "tv", "anti_snore"):
        with pytest.raises(ServiceValidationError) as error:
            await confirm(hass, f"mobe_motionbed_save_{name}")
        assert error.value.translation_key == "mobe_motionbed_moving"
    assert not bed.writes
    # The app never checks this for the two positions that are the owner's own.
    await confirm(hass, "program_memory_1")
    await confirm(hass, "mobe_motionbed_save_wake_up")
    assert bed.writes == [v.SAVES["memory_1"], v.SAVES["wake_up"]]
    await act(hass, "button", "press", "stop")
    await confirm(hass, "mobe_motionbed_save_tv")
    assert bed.writes[-1] == v.SAVES["tv"]
