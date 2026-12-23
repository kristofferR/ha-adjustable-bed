"""GhostBed Massage Topper: frames, setup, and every control through Home Assistant."""

import asyncio
import struct
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import detection
from custom_components.adjustable_bed.beds.ghostbed_topper.controller import (
    GhostBedTopperController,
)
from custom_components.adjustable_bed.codec import ghostbed_topper as wire
from custom_components.adjustable_bed.codec.ghostbed_topper import Key
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.profiles import ghostbed_topper as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from scripts.wire_beds.ghostbed_topper import Topper
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests import ghostbed_topper_vectors as v

ADDRESS = "AA:BB:CC:DD:EE:FF"
NAME = "massage-topper"
SHARED_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
SETTINGS = {
    "vibration": ("number", "ghostbed_topper_vibration"),
    "intensity": ("number", "ghostbed_topper_intensity"),
    "program": ("select", "ghostbed_topper_program"),
    "timer": ("select", "massage_timer"),
    "power": ("switch", "ghostbed_topper_power"),
    "pause": ("switch", "ghostbed_topper_paused"),
    "heating": ("switch", "ghostbed_topper_heating"),
    "temperature": ("sensor", "ghostbed_topper_temperature"),
    "stop": ("button", "stop"),
}
connected = pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")


@pytest.mark.parametrize(("frame", "literal"), v.FRAMES)
def test_frames(frame, literal):
    assert frame.hex() == literal


@pytest.mark.parametrize(("data", "status"), v.REPLIES)
def test_replies(data, status):
    assert wire.parse(bytes.fromhex(data)) == status


def _advertise(info, name, *services):
    info.name = info.device.name = info.advertisement.local_name = name
    info.manufacturer_data = info.advertisement.manufacturer_data = {}
    info.service_uuids = info.advertisement.service_uuids = list(services)
    return info


@pytest.mark.parametrize("services", [(), (wire.SERVICE,)])
def test_the_name_selects_the_app(mock_bluetooth_service_info, services):
    for name in (NAME, "massage-topper_12AB", "Bed massage-topper"):
        info = _advertise(mock_bluetooth_service_info, name, *services)
        for detect in (detection.detect_new_bed, detection.detect_bed_type_detailed):
            result = detect(info)
            assert (result.bed_type, result.confidence) == ("ghostbed_topper", 0.9)
    for name in ("Massage-Topper", "MASSAGE-TOPPER", "massage topper", "topper", ""):
        info = _advertise(mock_bluetooth_service_info, name, *services)
        assert detection.detect_new_bed(info).bed_type is None


@pytest.mark.parametrize(("name", "services"), [(NAME, (SHARED_SERVICE,)), ("GhostBed " + NAME, ())])
def test_another_match_only_gains_a_choice_in_a_new_setup(
    mock_bluetooth_service_info, name, services
):
    info = _advertise(mock_bluetooth_service_info, name, *services)
    known, new = detection.detect_bed_type_detailed(info), detection.detect_new_bed(info)
    assert known.bed_type == new.bed_type != "ghostbed_topper"
    assert "ghostbed_topper" not in (known.ambiguous_types or ())
    assert "ghostbed_topper" in (new.ambiguous_types or ())


@connected
async def test_discovery_suggests_the_app(hass, mock_bluetooth_service_info):
    info = _advertise(mock_bluetooth_service_info, NAME, wire.SERVICE)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["step_id"] == "bluetooth_confirm"
    placeholders = result["description_placeholders"]
    assert placeholders is not None
    assert placeholders["family"] == "GhostBed Massage Topper app"


class Home:
    def __init__(self, hass, entry, client, topper, coordinator) -> None:
        self.hass, self.client, self.topper = hass, client, topper
        self.coordinator = coordinator
        self.rows = {}
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
            key = row.unique_id.removeprefix(f"{ADDRESS}_")
            self.rows[row.domain, key.removeprefix(f"controller_{row.domain}_")] = row

    @property
    def writes(self) -> list[str]:
        """Everything sent but the status queries, which only read."""
        frames = [call.args[1].hex() for call in self.client.write_gatt_char.await_args_list]
        return [frame for frame in frames if frame != v.STATUS]

    def state(self, name):
        return self.hass.states.get(self.rows[SETTINGS[name]].entity_id)

    def states(self, *names) -> list[str]:
        return [self.state(name).state.removesuffix(".0") for name in names]

    async def set(self, name, value=None) -> list[str]:
        platform, key = SETTINGS[name]
        service, data = {
            "number": ("set_value", {"value": value}),
            "select": ("select_option", {"option": value}),
            "switch": ("turn_on" if value else "turn_off", {}),
            "button": ("press", {}),
        }[platform]
        return await self.call(
            platform, service, entity_id=self.rows[platform, key].entity_id, **data
        )

    async def start(self, **changes) -> list[str]:
        data = {
            "program": "shoulder_back",
            "vibration": 2,
            "heating": True,
            "intensity": 3,
            "duration": "20",
        } | changes
        (device,) = dr.async_entries_for_config_entry(
            dr.async_get(self.hass), self.coordinator.entry.entry_id
        )
        return await self.call(DOMAIN, "ghostbed_topper_start", device_id=device.id, **data)

    async def call(self, domain, service, **data) -> list[str]:
        self.client.write_gatt_char.reset_mock()
        await self.hass.services.async_call(domain, service, data, blocking=True)
        await self.hass.async_block_till_done()
        return self.writes

    async def poll(self) -> None:
        await self.coordinator.async_execute_controller_command(
            lambda controller: controller.async_refresh_diagnostics()
        )
        await self.hass.async_block_till_done()


@pytest.fixture
async def home(
    hass, mock_bleak_client, mock_coordinator_connected, enable_custom_integrations, monkeypatch
):
    monkeypatch.setattr(app, "WRITE_GAP", 0.001)
    monkeypatch.setattr(app, "REPLY_SECONDS", 0.01)
    monkeypatch.setattr(GhostBedTopperController, "diagnostic_poll_interval", None)
    client, topper = mock_bleak_client, Topper()
    client.services = FakeServices(case("ghostbed_topper")[1])
    client.name = NAME
    clock = SimpleNamespace(ms=0)

    async def subscribe(char, _callback):
        topper.respond("subscribe", char.uuid, b"", 0, lambda *_: None)

    async def write(char, data, *, response):
        assert not response
        clock.ms += 1000
        sender, callback = client.start_notify.await_args.args
        topper.respond(
            "write", char.uuid, data, clock.ms, lambda _uuid, reply: callback(sender, bytearray(reply))
        )
        await asyncio.sleep(0)

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)
    data = {
        "address": ADDRESS,
        "bed_type": "ghostbed_topper",
        "name": "Topper",
        "connection_mode": "idle",
        "preferred_adapter": "auto",
    }
    profile = setup_profile_for(data)
    assert profile is not None and not profile.questions
    entry = MockConfigEntry(
        domain=DOMAIN, title="Topper", unique_id=ADDRESS, data={**data, **profile.settled(data)}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert await coordinator.async_connect()
    assert isinstance(coordinator.controller, GhostBedTopperController)
    return Home(hass, entry, client, topper, coordinator)


def _keys(*keys) -> list[str]:
    return [v.KEYS[key] for key in keys]


async def test_only_topper_entities(home):
    shown = {row for row, entry in home.rows.items() if entry.disabled_by is None}
    shared = {("button", "connect"), ("button", "disconnect"), ("binary_sensor", "ble_connection")}
    assert shown == {*SETTINGS.values(), *shared}


async def test_status_and_temperature(home):
    assert home.states("power", "heating", "pause", "program") == ["unknown"] * 4
    await home.poll()
    assert home.states("power", "heating", "pause", "vibration") == ["off", "off", "off", "0"]
    # Zero while no program runs, which is no choice the app offers.
    assert home.states("program", "intensity", "timer") == ["unknown"] * 3
    temperature = home.state("temperature")
    assert float(temperature.state) == 23.5
    assert temperature.attributes["unit_of_measurement"] == "°C"
    assert temperature.attributes["device_class"] == "temperature"
    # A start reply has no temperature, so the last one stays.
    _push(home, bytes.fromhex(v.START))
    await home.hass.async_block_till_done()
    assert home.states("heating", "temperature") == ["on", "23.5"]


async def test_power_uses_separate_keys(home):
    assert await home.set("power", True) == _keys(Key.ON)
    assert home.states("power") == ["on"]
    assert await home.set("power", True) == []
    # Turning off never waits for a status: it can only turn off.
    for _ in range(2):
        assert await home.set("power", False) == _keys(Key.OFF)
        assert home.states("power") == ["off"]


@pytest.mark.parametrize("answers_keys", [True, False])
async def test_every_control(home, answers_keys):
    """Each value of each control, whether the topper answers a key or only the status query."""
    home.topper.answers_keys = answers_keys
    await home.set("power", True)
    for level, presses in ((3, 3), (1, 2), (2, 1), (0, 2), (0, 0)):
        assert await home.set("vibration", level) == _keys(Key.VIBRATION) * presses
        assert home.states("vibration") == [str(level)]
    for on in (True, False):
        for name, key in (("heating", Key.HEATING), ("pause", Key.PAUSE)):
            assert await home.set(name, on) == _keys(key)
            assert home.states(name) == ["on" if on else "off"]
            assert await home.set(name, on) == []
    for program, key in (
        ("sleep", Key.SLEEP),
        ("stretch", Key.STRETCH),
        ("wave", Key.WAVE),
        ("shoulder_back", Key.SHOULDER_BACK),
        ("thigh_lumbar", Key.THIGH_LUMBAR),
        ("legs", Key.LEGS),
        ("meditate", Key.MEDITATE),
    ):
        assert await home.set("program", program) == _keys(key)
        assert home.states("program") == [program]
        assert await home.set("program", program) == []
    for level, presses in ((3, 2), (2, 2), (1, 2)):
        assert await home.set("intensity", level) == _keys(Key.INTENSITY) * presses
        assert home.states("intensity") == [str(level)]
    for minutes, presses in ((30, 2), (10, 1), (20, 1)):
        assert await home.set("timer", f"{minutes} min") == _keys(Key.TIMER) * presses
        assert home.states("timer") == [f"{minutes} min"]


async def test_no_key_but_power_while_off(home):
    for name, value in (
        ("vibration", 2),
        ("heating", True),
        ("pause", True),
        ("program", "wave"),
        ("intensity", 2),
        ("timer", "20 min"),
    ):
        with pytest.raises(ServiceValidationError, match="Turn on the massage topper"):
            await home.set(name, value)
        assert home.writes == []
    await home.set("power", True)
    for name, value in (("intensity", 2), ("timer", "20 min")):
        with pytest.raises(ServiceValidationError, match="Start a massage program"):
            await home.set(name, value)
        assert home.writes == []


async def test_start_sends_what_the_caller_chose(home):
    # The frame turns the topper on itself.
    assert await home.start() == [v.START]
    assert home.states("power", "program", "vibration", "heating", "intensity", "timer") == [
        "on", "shoulder_back", "2", "on", "3", "20 min",
    ]  # fmt: skip
    cool = {"vibration": 0, "heating": False, "intensity": 1, "duration": 30}
    assert await home.start(program="meditate", **cool) == [v.FRAMES[16][1]]
    assert home.states("program", "heating") == ["meditate", "off"]
    for changes in ({"vibration": 4}, {"intensity": 0}, {"duration": 15}, {"heating": "yes"}):
        with pytest.raises(Exception, match="value|expected"):
            await home.start(**changes)
        assert home.writes == []


async def test_stop_turns_the_topper_off(home):
    await home.start()
    assert await home.set("stop") == _keys(Key.OFF)
    assert home.states("power", "heating") == ["off", "off"]


@pytest.mark.parametrize("name", ["heating", "pause"])
async def test_a_toggle_is_never_sent_twice(home, monkeypatch, name):
    """The press got lost, or the topper refused it. A second one could undo a late first."""
    await home.set("power", True)
    monkeypatch.setattr(home.topper, "press", lambda _key: None)
    with pytest.raises(HomeAssistantError, match="did not confirm"):
        await home.set(name, True)
    assert len(home.writes) == 1
    assert home.states(name) == ["off"]


async def test_nothing_is_toggled_without_a_status(home, monkeypatch):
    await home.set("power", True)
    monkeypatch.setattr(home.topper, "write", lambda _data: None)
    for name, value in (("vibration", 2), ("program", "wave"), ("heating", True)):
        with pytest.raises(HomeAssistantError):
            await home.set(name, value)
        assert home.writes == []
    # Off goes out all the same, and says that nothing confirmed it.
    with pytest.raises(HomeAssistantError, match="did not confirm"):
        await home.set("power", False)
    assert home.writes[-1:] == _keys(Key.OFF)


async def test_a_failed_write_is_not_repeated(home, monkeypatch):
    await home.set("power", True)
    send = home.client.write_gatt_char.side_effect

    async def lose(char, data, *, response):
        if data == wire.key(Key.HEATING):
            raise BleakError("lost")
        await send(char, data, response=response)

    home.client.write_gatt_char.side_effect = lose
    with pytest.raises(HomeAssistantError):
        await home.set("heating", True)
    assert home.writes == _keys(Key.HEATING)


async def test_steps_are_bounded(home, monkeypatch):
    """A topper that never offers the level: its steps end after one full round trip."""
    await home.set("power", True)

    def two_levels(_key):
        home.topper.vibration ^= 1

    monkeypatch.setattr(home.topper, "press", two_levels)
    with pytest.raises(HomeAssistantError, match="did not confirm"):
        await home.set("vibration", 3)
    assert home.writes == _keys(Key.VIBRATION) * 6


async def test_a_late_status_earns_no_press(home):
    """An answer to an earlier query still shows the old level. Only a change counts."""
    await home.set("power", True)
    old = home.topper.status(0)
    write = home.topper.write
    home.topper.answers_keys = False
    held = []

    def late(data):
        reply = write(data)
        if data[5] == 1:
            held.append(old)
            return None
        return held.pop() if held else reply

    home.topper.write = late
    assert await home.set("vibration", 1) == _keys(Key.VIBRATION)
    assert home.states("vibration") == ["1"]


def _push(home, reply) -> None:
    sender, callback = home.client.start_notify.await_args.args
    callback(sender, bytearray(reply))


async def test_an_old_reply_never_decides_a_toggle(hass, home, monkeypatch):
    """The reply to an interrupted refresh still says that heating was on."""
    monkeypatch.setattr(app, "REPLY_SECONDS", 5)
    await home.set("power", True)
    home.topper.heat = 1
    old = home.topper.status(0)
    home.topper.heat = 0
    home.coordinator.controller._link.unanswered = 1  # noqa: SLF001
    home.client.write_gatt_char.reset_mock()
    off = hass.async_create_task(home.set("heating", False))
    await asyncio.sleep(0.01)
    # Nothing is asked while that reply is open, so no order of replies can mislead.
    assert home.client.write_gatt_char.await_count == 0
    _push(home, old)
    assert await off == []
    assert (home.topper.heat, home.states("heating")) == (0, ["off"])


@pytest.mark.parametrize("name", ["heating", "pause"])
async def test_a_missing_reply_needs_a_new_connection(home, name):
    """Whichever reply is missing, the next one could be the old one."""
    await home.set("power", True)
    setattr(home.topper, "heat" if name == "heating" else "paused", 1)
    old = home.topper.status(0)
    home.topper.heat = home.topper.paused = 0
    write = home.topper.write

    def silent(data):
        if data == wire.STATUS:
            return None
        return write(data)

    home.topper.write = silent
    await home.poll()
    home.topper.write = write
    with pytest.raises(HomeAssistantError, match="in time|respond"):
        await home.set(name, False)
    _push(home, old)
    assert home.writes == []
    # The next command starts on a new link, where every reply is known to be new.
    connections = home.client.start_notify.await_count
    assert _toggles(await home.set(name, False)) == []
    assert _toggles(await home.set(name, True)) == _keys(
        Key.HEATING if name == "heating" else Key.PAUSE
    )
    assert home.client.start_notify.await_count == connections + 1


def _toggles(frames) -> list[str]:
    return [frame for frame in frames if frame in _keys(Key.HEATING, Key.PAUSE)]


@pytest.mark.parametrize("control", ["stop", "power"])
async def test_a_doubtful_link_still_turns_off(home, control):
    """Off goes out on the link there is. It does not wait for a new one."""
    await home.start()
    write = home.topper.write
    home.topper.write = lambda data: None if data == wire.STATUS else write(data)
    with pytest.raises(HomeAssistantError):
        await home.set("heating", False)
    assert home.writes == []
    home.topper.write = write
    connections = home.client.start_notify.await_count
    assert await home.set(control, False) == _keys(Key.OFF)
    assert home.client.start_notify.await_count == connections
    assert home.topper.power == 0
    # The next toggle still needs a new one.
    with pytest.raises(ServiceValidationError, match="Turn on"):
        await home.set("heating", True)
    assert home.client.start_notify.await_count == connections + 1


async def test_power_off_queued_while_connecting(hass, home):
    """The connection brings a new controller. Off still goes out on it, not on the next one."""
    await home.start()
    await home.coordinator.async_disconnect()
    subscribe, connecting, go = home.client.start_notify.side_effect, asyncio.Event(), asyncio.Event()

    async def slow(char, callback):
        connecting.set()
        await go.wait()
        await subscribe(char, callback)

    home.client.start_notify.side_effect = slow
    connections = home.client.start_notify.await_count
    write = home.topper.write

    def silent(data):
        if data == wire.STATUS and home.topper.power:
            return None
        return write(data)

    home.topper.write = silent
    heating = hass.async_create_task(home.set("heating", False))
    await connecting.wait()
    off = hass.async_create_task(home.set("power", False))
    await asyncio.sleep(0)
    go.set()
    with pytest.raises(HomeAssistantError):
        await heating
    assert (await off)[-1] == v.KEYS[Key.OFF]
    assert home.topper.power == 0
    assert home.client.start_notify.await_count == connections + 1


async def test_start_confirms_the_heating_too(home):
    await home.start(program="wave", heating=True)
    # The topper ignores the frame, and the program it already ran is the one asked for.
    write = home.topper.write
    home.topper.write = lambda data: None if data[5] == 5 else write(data)
    with pytest.raises(HomeAssistantError, match="did not confirm"):
        await home.start(program="wave", heating=False)
    assert len(home.writes) == 1
    assert home.states("heating") == ["on"]


async def test_a_failing_refresh_leaves_nothing_known(home):
    await home.start()
    await home.poll()
    assert home.states("heating") == ["on"]
    home.client.write_gatt_char.side_effect = BleakError("lost")
    with pytest.raises(HomeAssistantError):
        await home.poll()
    await home.hass.async_block_till_done()
    assert home.states("power", "heating", "temperature") == ["unknown"] * 3


async def test_a_failed_clock_does_not_block_power_off(home):
    await home.start()
    await home.coordinator.async_disconnect()
    send = home.client.write_gatt_char.side_effect

    async def no_clock(char, data, *, response):
        if data[5] == 4:
            raise BleakError("refused")
        await send(char, data, response=response)

    home.client.write_gatt_char.side_effect = no_clock
    assert (await home.set("power", False))[-1] == v.KEYS[Key.OFF]
    assert home.topper.power == 0


async def test_stop_ends_the_steps(hass, home, monkeypatch):
    await home.start(vibration=0)
    monkeypatch.setattr(app, "WRITE_GAP", 0.05)
    pressed = asyncio.Event()
    press = home.topper.press

    def first(key):
        press(key)
        pressed.set()

    monkeypatch.setattr(home.topper, "press", first)
    home.client.write_gatt_char.reset_mock()
    platform, key = SETTINGS["vibration"]
    climb = hass.async_create_task(
        hass.services.async_call(
            platform,
            "set_value",
            {"entity_id": home.rows[platform, key].entity_id, "value": 3},
            blocking=True,
        )
    )
    async with asyncio.timeout(5):
        await pressed.wait()
    await hass.services.async_call(
        "button", "press", {"entity_id": home.rows["button", "stop"].entity_id}, blocking=True
    )
    await climb
    assert home.writes[-1] == v.KEYS[Key.OFF]
    assert 1 <= home.writes.count(v.KEYS[Key.VIBRATION]) < 3
    assert home.topper.power == 0


async def test_settings_changed_together_all_arrive(hass, home):
    """A scene sets several values at once. A later one must not cut off the steps of another."""
    await home.start(vibration=0, heating=False, intensity=1, duration=10)
    values = {"vibration": 3, "intensity": 3, "timer": "30 min", "heating": True}
    await asyncio.gather(*(home.set(name, value) for name, value in values.items()))
    assert home.states(*values) == ["3", "3", "30 min", "on"]


async def test_values_are_unknown_without_the_topper(hass, home):
    names = [name for name in SETTINGS if name != "stop"]
    await home.start()
    await home.poll()
    assert "unknown" not in home.states(*names)
    # The link is there, but the topper no longer answers.
    answer = home.topper.write
    home.topper.write = lambda _data: None
    await home.poll()
    assert home.states(*names) == ["unknown"] * len(names)
    home.topper.write = answer
    await home.poll()
    assert home.states("heating") == ["on"]
    home.client.write_gatt_char.reset_mock()
    await home.coordinator.async_disconnect()
    await hass.async_block_till_done()
    assert set(home.states(*names)) <= {"unknown", "unavailable"}
    # Coming back sets the clock and reads. It restores nothing.
    home.topper.off()
    assert await home.coordinator.async_connect()
    await home.poll()
    assert [frame[10:14] for frame in home.writes] == ["0407"]
    assert home.states("power", "heating") == ["off", "off"]


async def test_the_clock_is_sent_in_utc(home, monkeypatch):
    assert home.topper.utc is not None  # Set on connecting, as the app does.
    dt_util.set_default_time_zone(await dt_util.async_get_time_zone("Asia/Kathmandu"))
    for at, frame in (
        ("2026-12-23 14:05:09+00:00", "51980001000407ea070c170e0509"),
        ("2027-01-01 00:00:59+00:00", "51980001000407eb07010100003b"),
    ):
        now = datetime.fromisoformat(at)
        monkeypatch.setattr(dt_util, "utcnow", lambda now=now: now)
        (device,) = dr.async_entries_for_config_entry(
            dr.async_get(home.hass), home.coordinator.entry.entry_id
        )
        assert await home.call(DOMAIN, "sync_clock", device_id=device.id) == [frame]


async def test_other_devices_are_refused(home):
    services = home.client.services
    home.client.services = FakeServices(case("intex")[1])
    await home.coordinator.async_disconnect()
    assert not await home.coordinator.async_connect()
    home.client.services = services


def test_temperature_layout():
    reply = bytes.fromhex("5198000100000b") + struct.pack("<f", -4.25) + bytes(7)
    status = wire.parse(reply)
    assert status is not None and status.celsius == -4.25
