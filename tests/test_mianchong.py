"""Mianchong Sleep products, from discovery to the frames a user sends.

``scripts/wire_beds/mianchong.py`` is the receiver. It refuses every frame the app
does not send, firmware frames and the "uploaded" acknowledgements among them.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.mianchong.link import MianchongController
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles import mianchong as app
from custom_components.adjustable_bed.redaction import redact_data
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.mianchong import NOTIFY, WRITE, Base, Mattress, decode, encode
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import start_new_bed
from tests.test_detection import _make_service_info
from tests.test_mianchong_vectors import VECTORS

BED = "mianchong_sleep"
ADDRESS = "AA:BB:CC:DD:EE:FF"
FFF0 = "0000fff0-0000-1000-8000-00805f9b34fb"
LITERAL = {vector["id"]: bytes.fromhex(vector["expected_bytes"]) for vector in VECTORS}
NAMES = {"BR": "Bedstead_L", "BN": "MB-650"}
# The receiver's clock runs this much faster than the test.
SPEED = 100


class Link:
    """One Bluetooth connection."""

    def __init__(self, home: Home, on_disconnect: Callable[[Any], None]) -> None:
        self.home, self.on_disconnect = home, on_disconnect
        self.is_connected = True
        self.stalled = False
        self.address, self.mtu_size = ADDRESS, 517
        self.services = FakeServices(case(BED)[1])
        self.receive: Callable[[Any, bytearray], None] | None = None

    def _respond(self, action: str, uuid: str, data: bytes) -> None:
        now = int(asyncio.get_running_loop().time() * 1000 * SPEED)

        def notify(_uuid: str, value: bytes) -> None:
            if self.receive is not None and self.is_connected:
                self.receive(None, bytearray(value))

        self.home.product.respond(action, uuid, data, now, notify)

    async def start_notify(self, char, callback) -> None:
        assert char.uuid == NOTIFY
        self.receive = callback
        self._respond("subscribe", char.uuid, b"")

    async def stop_notify(self, _char) -> None:
        self.receive = None

    async def write_gatt_char(self, char, data, *, response) -> None:
        assert char.uuid == WRITE and response is False
        if not self.is_connected:
            raise BleakError("Not connected")
        if self.stalled:
            self.home.unanswered.append(bytes(data))
            await asyncio.Event().wait()
        if self.home.refuse(bytes(data)):
            raise BleakError("Refused")
        self.home.writes.append((self, bytes(data)))
        self.home.wrote.set()
        self._respond("write", char.uuid, bytes(data))
        await asyncio.sleep(0)

    def drop(self) -> None:
        if self.is_connected:
            self.is_connected = False
            self._respond("disconnect", "-", b"")
            self.on_disconnect(self)

    async def disconnect(self) -> None:
        self.drop()


class Home:
    """One configured product across all its connections."""

    def __init__(self, hass: HomeAssistant, product: Base | Mattress) -> None:
        self.hass, self.product = hass, product
        self.writes: list[tuple[Link, bytes]] = []
        self.wrote = asyncio.Event()
        self.unanswered: list[bytes] = []
        self.refuse: Callable[[bytes], bool] = lambda _frame: False
        self.link: Link | None = None
        self.entry: MockConfigEntry | None = None

    async def connect(self, *_args, disconnected_callback, **_kwargs) -> Link:
        self.link = Link(self, disconnected_callback)
        return self.link

    @property
    def frames(self) -> list[bytes]:
        """Everything that is not a query or the heartbeat."""
        quiet = {LITERAL[key] for key in ("S01", "BR01", "BN01", "A01", "M01", "D01")}
        return [frame for _, frame in self.writes if frame not in quiet]

    @property
    def runtime(self) -> Any:
        assert self.entry is not None
        return entry_runtime(self.hass, self.entry.entry_id)

    def row(self, platform: str, key: str) -> er.RegistryEntry:
        assert self.entry is not None
        rows = er.async_entries_for_config_entry(er.async_get(self.hass), self.entry.entry_id)
        ids = {f"{ADDRESS}_{key}", f"{ADDRESS}_controller_{platform}_{key}"}
        found = [row for row in rows if row.domain == platform and row.unique_id in ids]
        assert found, sorted(f"{row.domain} {row.unique_id}" for row in rows)
        return found[0]

    def state(self, platform: str, key: str) -> str:
        state = self.hass.states.get(self.row(platform, key).entity_id)
        assert state is not None, key
        return state.state

    async def call(self, platform: str, key: str, service: str, **data) -> list[bytes]:
        self.writes.clear()
        await self.hass.services.async_call(
            platform, service, {"entity_id": self.row(platform, key).entity_id, **data},
            blocking=True,
        )
        return self.frames

    async def act(self, action: str, name: str = BED, **data) -> Any:
        self.writes.clear()
        fields = {"action": action} if name == BED else {}
        return await self.hass.services.async_call(
            DOMAIN, name, {"device_id": self.row("button", self.button).device_id, **fields, **data},
            blocking=True, return_response=name == BED,
        )

    @property
    def button(self) -> str:
        return "mianchong_refresh" if isinstance(self.product, Base) else "mattress_refresh"

    async def poll(self) -> None:
        await self.runtime.async_execute_controller_command(
            lambda controller: controller.async_refresh_diagnostics()
        )
        await self.hass.async_block_till_done()

    async def until(self, *frames: bytes) -> None:
        async with asyncio.timeout(5):
            while any(frame not in self.frames for frame in frames):
                self.wrote.clear()
                await self.wrote.wait()

    def start(self, call: Callable[[Any], Any], **kwargs) -> asyncio.Task[Any]:
        self.writes.clear()
        return asyncio.create_task(self.runtime.async_execute_controller_command(call, **kwargs))


@pytest.fixture
def quick(monkeypatch, mock_coordinator_connected, enable_custom_integrations):
    """Shorten what the app times, and leave polling to each test."""
    for name, value in {
        "REPLY": 0.02, "STOP_REPLY": 0.02, "MODE_INTERVAL": 0.001, "MOVE_START": 0.05, "ALARM_INTERVAL": 0.005,
        "ALARM_ATTEMPTS": 5, "SLEEP_OFF_DELAY": 0, "PART_REPLY": 0.02,
    }.items():
        monkeypatch.setattr(app, name, value)
    monkeypatch.setattr(MianchongController.ask, "__kwdefaults__", {
        **MianchongController.ask.__kwdefaults__, "wait": 0.02,
    })
    monkeypatch.setattr(MianchongController.send, "__kwdefaults__", {
        **MianchongController.send.__kwdefaults__, "timeout": 0.05,
    })
    monkeypatch.setattr(MianchongController, "diagnostic_poll_interval", None)


@pytest.fixture
def attach(hass, monkeypatch, quick, mock_async_ble_device_from_address):
    async def run(product: Base | Mattress, name: str = "MB-650", **data) -> Home:
        home = Home(hass, product)
        monkeypatch.setattr(
            "custom_components.adjustable_bed.coordinator_connection.establish_connection",
            AsyncMock(side_effect=home.connect),
        )
        mock_async_ble_device_from_address.return_value.name = name
        variant = app.BASE if isinstance(product, Base) else app.MATTRESS
        home.entry = MockConfigEntry(
            domain=DOMAIN, title="Bed", unique_id=ADDRESS,
            data={
                "address": ADDRESS, "name": "Bed", "bed_type": BED, "protocol_variant": variant,
                "motor_count": 2, "has_massage": variant == app.BASE,
                "disable_angle_sensing": True, "preferred_adapter": "auto",
                "connection_mode": "idle", "motor_pulse_count": 1, "motor_pulse_delay_ms": 20,
            } | data,
        )
        home.entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(home.entry.entry_id)
        await hass.async_block_till_done()
        assert await home.runtime.async_connect()
        await hass.async_block_till_done()
        return home

    return run


async def bed(attach, prefix: str = "BR", **data) -> Home:
    return await attach(Base(0x52 if prefix == "BR" else 0), NAMES[prefix], **data)


# Discovery and setup


@pytest.mark.parametrize("name", app.BASE_NAMES)
@pytest.mark.parametrize("services", [[], [FFF0]])
def test_the_bedstead_names_are_this_app(name, services):
    result = detect_new_bed(_make_service_info(name=name, service_uuids=services))
    assert result.bed_type == BED and result.confidence >= 0.7


@pytest.mark.parametrize("name", ["MB-650", "MB-650-1234", "Ogawa MB-650"])
def test_the_shared_name_only_suggests_the_app(name):
    result = detect_new_bed(_make_service_info(name=name, service_uuids=[FFF0]))
    assert result.bed_type == BED and result.confidence < 0.7


@pytest.mark.parametrize("name", ["Bedstead", "bedstead_l", "MB-65", "Test Device", ""])
def test_the_shared_service_is_no_evidence(name):
    result = detect_new_bed(_make_service_info(name=name, service_uuids=[FFF0]))
    assert BED not in (result.bed_type, *(result.ambiguous_types or ()))


@pytest.mark.parametrize("name", ["Bedstead_L", "MB-650"])
def test_a_configured_bed_is_not_questioned(name):
    result = detect_bed_type_detailed(_make_service_info(name=name, service_uuids=[FFF0]))
    assert BED not in (result.bed_type, *(result.ambiguous_types or ()))


@pytest.mark.parametrize(("name", "answer"), [("Bedstead_R", app.BASE), ("MB-650", None)])
async def test_setup_asks_for_the_product(hass, name, answer):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = _make_service_info(name=name, service_uuids=[FFF0])
    form = await start_new_bed(flow, "discovered", BED)
    assert form["step_id"] == "profile_questions"
    (question,) = [key for key in form["data_schema"].schema if key == "protocol_variant"]
    assert set(form["data_schema"].schema[question].container) == set(app.CHOICES)
    default = question.default() if callable(question.default) else None
    assert default == answer


def test_two_bases_pair_and_a_mattress_does_not():
    def side(address: str, variant: str) -> dict[str, Any]:
        return {"address": address, "bed_type": BED, "protocol_variant": variant, "motor_count": 2}

    left, right = side(ADDRESS, app.BASE), side("AA:BB:CC:DD:EE:01", app.BASE)
    assert build_pair_entry_data(left, right, name="Pair")
    for other in (left | {"protocol_variant": app.MATTRESS}, left):
        with pytest.raises((ServiceValidationError, ValueError)):
            build_pair_entry_data(
                other, right | {"protocol_variant": app.MATTRESS}, name="Pair"
            )


# Connection


async def test_startup_sets_the_clock_and_pairs_once(hass, attach, freezer):
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to("2026-07-01T10:00:00+00:00")
    home = await bed(attach)
    assert [decode(frame)[0] for frame in home.frames] == [0x00, 0x01]
    # Local wall time, summer time included: 12:00.
    assert home.product.clocks == [1782907200]
    (code,) = home.product.codes
    assert len(code) == 12
    home.link.drop()
    home.writes.clear()
    assert await home.runtime.async_connect()
    assert [decode(frame)[0] for frame in home.frames] == [0x00]


async def test_a_refused_pairing_is_tried_again_on_the_next_link(attach, caplog):
    product = Base(0)
    product.accepts = False
    home = await attach(product)
    assert "did not accept pairing" in caplog.text
    await home.poll()
    assert len(product.codes) == 1
    home.link.drop()
    assert await home.runtime.async_connect()
    assert len(product.codes) == 2 and product.codes[0] == product.codes[1]


async def test_a_silent_bed_gets_the_startup_commands_six_times(attach):
    product = Base(0)
    product.silent = True
    home = await attach(product)
    for _ in range(8):
        await home.poll()
    commands = [decode(frame)[0] for _, frame in home.writes]
    assert commands.count(0x00) == commands.count(0x01) == app.ATTEMPTS


async def test_the_heartbeat_runs_while_connected(attach, monkeypatch):
    monkeypatch.setattr(app, "HEARTBEAT", 0.005)
    home = await bed(attach)
    async with asyncio.timeout(5):
        while home.product.beats < 3:
            await asyncio.sleep(0.005)
    home.link.drop()
    beats = home.product.beats
    await asyncio.sleep(0.02)
    assert home.product.beats == beats


async def test_another_fff0_device_is_refused(attach, monkeypatch):
    home = await bed(attach)
    link = Link(home, lambda _link: None)
    link.services = FakeServices({"services": {FFF0: [WRITE]}, "properties": {}})
    controller = home.runtime.controller
    controller.on_disconnect()
    monkeypatch.setattr(home.runtime, "_client", link)
    with pytest.raises(HomeAssistantError) as error:
        await controller.start_notify()
    assert error.value.translation_key == "mianchong_receiver"


# Bed base movement


@pytest.mark.parametrize("prefix", NAMES)
@pytest.mark.parametrize(("cover", "service", "start", "stop"), [
    ("back", "open_cover", "04", "05"), ("back", "close_cover", "06", "07"),
    ("legs", "open_cover", "08", "09"), ("legs", "close_cover", "10", "11"),
])
async def test_a_tap_starts_and_stops_a_motor(attach, prefix, cover, service, start, stop):
    home = await bed(attach, prefix)
    assert await home.call("cover", cover, service) == [
        LITERAL[prefix + start], LITERAL[prefix + stop]
    ]
    assert not home.product.running


@pytest.mark.parametrize("prefix", NAMES)
@pytest.mark.parametrize(("key", "vector"), [
    ("preset_flat", "03"), ("preset_zero_g", "13"), ("preset_memory_1", "15"),
    ("mianchong_entertainment", "12"), ("mianchong_get_up", "16"),
])
async def test_presets_run_until_the_bed_is_there(attach, prefix, key, vector):
    home = await bed(attach, prefix)
    assert await home.call("button", key, "press") == [LITERAL[prefix + vector]]
    assert not home.product.running
    assert not home.runtime.controller.owes_stop
    assert home.state("sensor", "mianchong_activity") == "idle"


@pytest.mark.parametrize("ending", ["stop", "caller", "lease", "unload"])
async def test_a_hold_that_ends_early_is_stopped(hass, attach, ending):
    home = await bed(attach)
    lease = {"lease": HoldLease("card", 1, "back_up", 0.05)} if ending == "lease" else {}
    hold = home.start(lambda c: c.hold_control("back_up", 9_000), **lease)
    await home.until(LITERAL["BR04"])
    async with asyncio.timeout(3):
        if ending == "stop":
            await home.runtime.async_stop_command()
        elif ending == "caller":
            hold.cancel()
        elif ending == "unload":
            await hass.config_entries.async_unload(home.entry.entry_id)
        await asyncio.wait((hold,))
    assert LITERAL["BR05"] in home.frames
    assert not home.product.running


@pytest.mark.parametrize("ending", ["stop", "caller", "unload"])
async def test_a_preset_that_ends_early_is_stopped(hass, attach, monkeypatch, ending):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    home = await bed(attach)
    move = home.start(lambda c: c.preset_zero_g())
    await home.until(LITERAL["BR13"])
    async with asyncio.timeout(3):
        if ending == "stop":
            await home.runtime.async_stop_command()
        elif ending == "caller":
            move.cancel()
        else:
            await hass.config_entries.async_unload(home.entry.entry_id)
        await asyncio.wait((move,))
    assert LITERAL["BR02"] in home.frames
    assert not home.product.running


async def test_another_movement_replaces_a_preset(attach, monkeypatch):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    home = await bed(attach)
    move = home.start(lambda c: c.preset_zero_g())
    await home.until(LITERAL["BR13"])
    await home.runtime.async_execute_controller_command(lambda c: c.move_legs_up())
    await move
    assert home.frames == [LITERAL["BR13"], LITERAL["BR08"], LITERAL["BR09"]]
    assert not home.product.running and not home.runtime.controller.owes_stop


async def test_a_preset_is_stopped_at_the_limit(attach, monkeypatch):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    monkeypatch.setattr(app, "MOVE_LIMIT", 0.05)
    home = await bed(attach)
    assert await home.call("button", "preset_zero_g", "press") == [LITERAL["BR13"], LITERAL["BR02"]]


@pytest.mark.parametrize(("platform", "key", "service", "data", "vector"), [
    ("switch", "mianchong_anti_snore", "turn_on", {}, "CR01"),
    ("switch", "automatic_light", "turn_on", {}, "CR03"),
    ("number", "massage_intensity", "set_value", {"value": 1}, "CR05"),
])
async def test_a_setting_does_not_end_a_preset(
    attach, monkeypatch, platform, key, service, data, vector
):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 20_000)
    home = await bed(attach)
    move = home.start(lambda c: c.preset_zero_g())
    await home.until(LITERAL["BR13"])
    await home.hass.services.async_call(
        platform, service, {"entity_id": home.row(platform, key).entity_id, **data}, blocking=True
    )
    await move
    # The setting took its turn, then followed the bed to its position.
    assert home.frames == [LITERAL["BR13"], LITERAL[vector]]
    assert not home.product.running and not home.runtime.controller.owes_stop


@pytest.mark.parametrize("read", [
    lambda c: c.alarm_list(), lambda c: c.sleep_history(), lambda c: c.sync_clock(),
    lambda c: c.refresh(),
])
async def test_reading_the_bed_does_not_end_a_preset(attach, monkeypatch, read):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 30_000)
    home = await bed(attach, connection_mode="release")
    move = home.start(lambda c: c.preset_zero_g())
    await home.until(LITERAL["BR13"])
    await home.runtime.async_execute_controller_command(read, cancel_running=False)
    await move
    assert LITERAL["BR02"] not in home.frames
    assert not home.product.running and not home.runtime.capability_controller.owes_stop


async def test_a_preset_nobody_follows_is_stopped_before_the_link_closes(attach, monkeypatch):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    home = await bed(attach)
    controller = home.runtime.controller
    monkeypatch.setattr(type(controller), "_yielded", lambda _self: True)
    await home.runtime.async_execute_controller_command(lambda c: c.preset_zero_g())
    assert home.product.running
    await home.runtime.async_disconnect()
    assert home.frames[-1] == LITERAL["BR02"] and not home.product.running


@pytest.mark.parametrize(("start", "stop"), [
    (lambda c: c.hold_control("legs_down", 9_000), "BR11"), (lambda c: c.preset_zero_g(), "BR02"),
])
async def test_a_lost_link_owes_the_stop(attach, monkeypatch, start, stop):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    home = await bed(attach)
    move = home.start(start)
    await home.until()
    async with asyncio.timeout(3):
        while not home.product.running:
            await asyncio.sleep(0.001)
        lost = home.link
        lost.drop()
        with pytest.raises(HomeAssistantError):
            await move
        assert not home.product.running
    after = [frame for link, frame in home.writes if link is not lost]
    assert after[0] == LITERAL[stop]


@pytest.mark.parametrize(("start", "started", "stop"), [
    (lambda c: c.hold_control("back_up", 200), "BR04", "BR05"),
    (lambda c: c.preset_zero_g(), "BR13", "BR02"),
])
@pytest.mark.parametrize("ending", ["end", "stop"])
async def test_a_stalled_link_is_replaced_to_stop(
    attach, monkeypatch, start, started, stop, ending
):
    """Writes never return, and the client still says it is connected."""
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    home = await bed(attach)
    move = home.start(start)
    await home.until(LITERAL[started])
    stalled = home.link
    stalled.stalled = True
    async with asyncio.timeout(3):
        if ending == "stop":
            await home.runtime.async_stop_command()
        await asyncio.wait((move,))
    # A preset reports the write that failed. It was stopped all the same.
    assert move.cancelled() or not isinstance(move.exception(), AssertionError)
    assert not home.product.running
    assert not stalled.is_connected and home.link is not stalled
    after = [frame for link, frame in home.writes if link is not stalled]
    assert after[0] == LITERAL[stop]
    # The dead link is not tried again while it is closed.
    assert home.unanswered.count(LITERAL[stop]) <= 1
    assert not home.runtime.controller.owes_stop


@pytest.mark.parametrize("how", ["button", "cover"])
async def test_stop_replaces_a_stalled_link(attach, how):
    """A phone started the motor, so nothing is owed that a new link would send."""
    home = await bed(attach)
    home.product.mode = 0x07
    stalled = home.link
    stalled.stalled = True
    async with asyncio.timeout(3):
        if how == "button":
            await home.call("button", "stop", "press")
        else:
            await home.call("cover", "back", "stop_cover")
    assert not home.product.running and home.link is not stalled


async def test_an_owed_stop_on_a_stalled_link_does_not_hold_back_stop(attach):
    home = await bed(attach)
    home.product.silent = True
    with pytest.raises(HomeAssistantError):
        await home.call("cover", "back", "open_cover")
    assert home.runtime.controller.owes_stop
    home.product.silent, home.product.mode = False, 0x05
    stalled = home.link
    stalled.stalled = True
    # No new movement may start before that stop.
    with pytest.raises((HomeAssistantError, TimeoutError)):
        await home.call("cover", "legs", "open_cover")
    assert LITERAL["BR08"] not in home.unanswered
    home.unanswered.clear()
    async with asyncio.timeout(3):
        await home.call("cover", "back", "stop_cover")
    assert not home.product.running and home.link is not stalled
    assert len(home.unanswered) == 1


async def test_a_bed_that_ignores_stop_keeps_its_working_link(attach, monkeypatch):
    home = await bed(attach)
    link = home.link
    monkeypatch.setattr(home.product, "operate", lambda _payload: bytes((0x52, 0, 0x05, 0)))
    for key, service in (("back", "open_cover"), ("back", "stop_cover")):
        with pytest.raises(HomeAssistantError) as error:
            await home.call("cover", key, service)
        assert error.value.translation_key == "bed_stop_unconfirmed"
    assert home.link is link and link.is_connected


async def test_a_refused_stop_is_repeated(attach):
    home = await bed(attach)
    refused = [LITERAL["BR05"]] * 2
    home.refuse = lambda frame: frame in refused and (refused.remove(frame) or True)
    await home.call("cover", "back", "open_cover")
    assert not refused and not home.product.running


async def test_stop_reads_what_a_phone_started(attach):
    home = await bed(attach)
    home.product.mode = 0x07
    assert LITERAL["BR09"] in await home.call("button", "stop", "press")
    assert not home.product.running
    # With nothing running, the brake is the app's only general stop.
    assert await home.call("button", "stop", "press") == [LITERAL["BR02"]]


MOTOR_STOPS = {0x05: "05", 0x06: "07", 0x07: "09", 0x08: "11"}


@pytest.mark.parametrize("silent", [True, False])
@pytest.mark.parametrize("prefix", NAMES)
@pytest.mark.parametrize("operation", [*MOTOR_STOPS, app.ZERO_GRAVITY])
async def test_stop_never_trusts_an_earlier_report(attach, monkeypatch, prefix, operation, silent):
    """A remote or phone starts something after the last poll saw an idle bed."""
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    home = await bed(attach, prefix)
    await home.poll()
    assert home.state("sensor", "mianchong_activity") == "idle"
    home.product.mode, home.product.silent = operation, silent
    own = LITERAL[prefix + MOTOR_STOPS.get(operation, "02")]
    if not silent:
        assert await home.call("button", "stop", "press") == [own]
        assert not home.product.running
        return
    with pytest.raises(HomeAssistantError) as error:
        await home.call("button", "stop", "press")
    assert error.value.translation_key == "bed_stop_unconfirmed"
    assert not home.product.running
    # One question, then every stop in a row, with nothing awaited in between.
    everything = [LITERAL[prefix + stop] for stop in (*MOTOR_STOPS.values(), "02")]
    assert [frame for _, frame in home.writes][1:6] == everything
    assert own in everything


@pytest.mark.parametrize("mode", [app.IDLE, app.SLEEP_PROGRAM])
async def test_a_silent_bed_still_gets_the_end_of_a_sleep_program(attach, mode):
    home = await bed(attach)
    home.product.mode, home.product.silent = mode, True
    with pytest.raises(HomeAssistantError) as error:
        await home.call("switch", "mianchong_sleep_program", "turn_off")
    assert error.value.translation_key == "bed_stop_unconfirmed"
    assert home.frames == [LITERAL["BR02"]] and home.product.mode == app.BRAKE


async def test_stop_without_a_report_stops_every_motor(attach):
    product = Base(0)
    product.silent = True
    home = await attach(product)
    with pytest.raises(HomeAssistantError) as error:
        await home.call("button", "stop", "press")
    assert error.value.translation_key == "bed_stop_unconfirmed"
    assert set(home.frames) >= {
        LITERAL[key] for key in ("BN02", "BN05", "BN07", "BN09", "BN11")
    }


async def test_a_stop_the_bed_ignores_is_reported(attach, monkeypatch):
    home = await bed(attach)
    working = home.product.operate
    monkeypatch.setattr(home.product, "operate", lambda _payload: bytes((0x52, 0, 0x05, 0)))
    with pytest.raises(HomeAssistantError) as error:
        await home.call("cover", "back", "open_cover")
    assert error.value.translation_key == "bed_stop_unconfirmed"
    assert home.frames.count(LITERAL["BR05"]) == app.STOP_ATTEMPTS
    # It stays owed until the bed reports the end, and holds back no command meanwhile.
    assert home.runtime.controller.owes_stop
    monkeypatch.setattr(home.product, "operate", working)
    home.writes.clear()
    await home.poll()
    assert home.frames == [LITERAL["BR05"]] and not home.runtime.controller.owes_stop


async def test_a_lost_stop_reply_keeps_the_stop_owed(attach):
    home = await bed(attach)
    hold = home.start(lambda c: c.hold_control("back_up", 9_000))
    await home.until(LITERAL["BR04"])
    home.product.silent = True
    with pytest.raises(HomeAssistantError):
        await home.runtime.async_stop_command()
    await hold  # The Stop command is the one that reports it.
    assert home.runtime.controller.owes_stop
    home.product.silent = False
    await home.poll()
    assert not home.runtime.controller.owes_stop


async def test_a_preset_without_reports_is_stopped(attach):
    home = await bed(attach)
    move = home.start(lambda c: c.preset_zero_g())
    await home.until(LITERAL["BR13"])
    home.product.silent = True
    with pytest.raises(HomeAssistantError):
        await move
    assert LITERAL["BR02"] in home.frames


async def test_a_movement_that_never_starts_leaves_no_preset_running(attach, monkeypatch):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    home = await bed(attach)
    move = home.start(lambda c: c.preset_zero_g())
    await home.until(LITERAL["BR13"])
    home.refuse = lambda frame: frame == LITERAL["BR08"]
    with pytest.raises(BleakError):
        await home.runtime.async_execute_controller_command(lambda c: c.move_legs_up())
    await move
    assert LITERAL["BR02"] in home.frames and not home.product.running


@pytest.mark.parametrize(("start", "vector"), [
    (lambda c: c.move_legs_up(), "BR08"), (lambda c: c.preset_flat(), "BR03"),
])
async def test_an_ignored_replacement_still_stops_the_preset(attach, monkeypatch, start, vector):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    home = await bed(attach)
    move = home.start(lambda c: c.preset_zero_g())
    await home.until(LITERAL["BR13"])
    working = home.product.operate
    ignored = decode(LITERAL[vector])[1]
    monkeypatch.setattr(
        home.product, "operate", lambda payload: payload if payload == ignored else working(payload)
    )
    await home.runtime.async_execute_controller_command(start)
    await move
    assert LITERAL[vector] in home.frames and LITERAL["BR02"] in home.frames
    assert not home.product.running and not home.runtime.controller.owes_stop


async def test_an_ignored_replacement_still_stops_flat(attach, monkeypatch):
    home = await bed(attach)
    working = home.product.operate
    ignored = decode(LITERAL["BR13"])[1]
    stopped = False

    def operate(payload: bytes) -> bytes:
        nonlocal stopped
        stopped = stopped or payload[1] == app.BRAKE
        if payload[1] == app.QUERY:
            return bytes((0x52, 0, app.BRAKE if stopped else app.RESETTING, 0))
        return payload if payload == ignored else working(payload)

    monkeypatch.setattr(home.product, "operate", operate)
    move = home.start(lambda c: c.preset_flat())
    await home.until(LITERAL["BR03"])
    await home.runtime.async_execute_controller_command(lambda c: c.preset_zero_g())
    await move
    assert home.frames == [LITERAL["BR03"], LITERAL["BR13"], LITERAL["BR02"]]


async def test_a_lost_history_reply_does_not_outlast_a_preset(attach, monkeypatch):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    monkeypatch.setattr(app, "PART_REPLY", 60)
    home = await bed(attach)
    move = home.start(lambda c: c.preset_zero_g())
    await home.until(LITERAL["BR13"])
    monkeypatch.setattr(home.product, "respond", _dropping(home.product, 0x11))

    async def read(controller):
        controller._preset_limit = asyncio.get_running_loop().time() + 0.1
        await controller.sleep_history()

    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError):
            await home.runtime.async_execute_controller_command(read, cancel_running=False)
        await move
    assert LITERAL["BR02"] in home.frames and not home.product.running


def _dropping(product: Base, command: int) -> Callable[..., bytes]:
    """The receiver without its replies to one command."""
    original = product.respond

    def respond(action, uuid, data, now, notify):
        lost = action == "write" and decode(data)[0] == command
        return original(action, uuid, data, now, (lambda *_: None) if lost else notify)

    return respond


async def test_a_long_read_does_not_extend_a_preset(attach, monkeypatch):
    monkeypatch.setattr("scripts.wire_beds.mianchong.PRESET_MS", 10**9)
    home = await bed(attach)
    move = home.start(lambda c: c.preset_zero_g())
    await home.until(LITERAL["BR13"])

    async def read(controller):
        controller._preset_limit = 0
        await controller.sleep_history()

    await home.runtime.async_execute_controller_command(read, cancel_running=False)
    await move
    commands = [decode(frame)[0] for frame in home.frames]
    assert commands.index(0x20, 1) < commands.index(0x10)
    assert not home.product.running


async def test_an_owed_stop_keeps_its_direction(attach, mock_async_ble_device_from_address):
    home = await bed(attach)
    hold = home.start(lambda c: c.hold_control("back_up", 9_000))
    await home.until(LITERAL["BR04"])
    mock_async_ble_device_from_address.return_value.name = "MB-650"
    home.product.any_direction = True
    home.link.drop()
    with pytest.raises(HomeAssistantError):
        await hold
    assert LITERAL["BR05"] in home.frames and LITERAL["BN05"] not in home.frames


# Saved position


async def test_saving_asks_first(hass, attach):
    home = await bed(attach)
    with pytest.raises(HomeAssistantError):
        await home.call("button", "program_memory_1", "press")
    with pytest.raises(HomeAssistantError):
        await home.act("", name="save_preset", preset=1)
    assert not home.frames
    home.product.position = [25, 5]
    await hass.services.async_call(
        DOMAIN, "press_confirmed",
        {"entity_id": home.row("button", "program_memory_1").entity_id, "confirmed": True},
        blocking=True,
    )
    assert home.frames == [LITERAL["BR14"]] and home.product.saved == (25, 5)


async def test_an_unconfirmed_save_is_an_error(attach):
    home = await bed(attach)
    home.product.silent = True
    with pytest.raises(HomeAssistantError) as error:
        await home.runtime.async_execute_controller_command(lambda c: c.program_memory_confirmed(1))
    assert error.value.translation_key == "mianchong_not_saved"


# Settings


@pytest.mark.parametrize("prefix", NAMES)
async def test_each_setting_keeps_the_others(hass, attach, prefix):
    home = await bed(attach, prefix)
    c = prefix.replace("B", "C")
    steps = (
        (0b0000, "switch", "mianchong_anti_snore", "turn_on", {}, "01"),
        (0b1111, "switch", "mianchong_anti_snore", "turn_off", {}, "02"),
        (0b0000, "switch", "automatic_light", "turn_on", {}, "03"),
        (0b1111, "switch", "automatic_light", "turn_off", {}, "04"),
        (0b0000, "number", "massage_intensity", "set_value", {"value": 1}, "05"),
        (0b0000, "number", "massage_intensity", "set_value", {"value": 2}, "06"),
        (0b0000, "number", "massage_intensity", "set_value", {"value": 3}, "07"),
        (0b1111, "number", "massage_intensity", "set_value", {"value": 0}, "08"),
        (0b0011, "number", "massage_intensity", "set_value", {"value": 3}, "09"),
    )
    for settings, platform, key, service, data, vector in steps:
        home.product.settings = settings
        assert await home.call(platform, key, service, **data) == [LITERAL[c + vector]]
    assert float(home.state("number", "massage_intensity")) == 3
    assert home.state("switch", "automatic_light") == "on"
    assert home.state("switch", "mianchong_anti_snore") == "on"


async def test_a_setting_needs_a_report(attach):
    home = await bed(attach)
    home.product.silent = True
    with pytest.raises(HomeAssistantError) as error:
        await home.call("switch", "mianchong_anti_snore", "turn_on")
    assert error.value.translation_key == "mianchong_silent" and not home.frames


@pytest.mark.parametrize("prefix", NAMES)
async def test_one_tap_sleep(attach, prefix):
    home = await bed(attach, prefix)
    key = "mianchong_sleep_program"
    # Off does nothing unless the program runs: the brake would stop something else.
    assert await home.call("switch", key, "turn_off") == []
    assert await home.call("switch", key, "turn_on") == [LITERAL[prefix + "17"]]
    assert home.state("switch", key) == "on"
    home.product.settings = 0b1111
    assert await home.call("switch", key, "turn_off") == [
        LITERAL[prefix + "02"], LITERAL[prefix.replace("B", "C") + "08"]
    ]
    assert home.state("switch", key) == "off"
    home.product.mode, home.product.settings = 0x11, 0b1111
    await home.poll()
    assert await home.call("button", "stop", "press") == [
        LITERAL[prefix + "02"], LITERAL[prefix.replace("B", "C") + "08"]
    ]


@pytest.mark.parametrize("late", ["silent", "idle"])
async def test_stop_ends_a_sleep_program_that_was_never_reported(attach, monkeypatch, late):
    home = await bed(attach)
    home.product.settings = 0b1111
    working = home.product.operate
    if late == "silent":
        home.product.silent = True
    else:
        # The report still shows the time before the start.
        monkeypatch.setattr(home.product, "operate", lambda payload: (
            working(payload) if payload[1] else bytes((0x52, 0, 2, 0b1111))
        ))
    await home.call("switch", "mianchong_sleep_program", "turn_on")
    assert home.product.mode == 0x11
    home.product.silent = False
    if late == "idle":
        assert home.state("switch", "mianchong_sleep_program") == "off"
    assert await home.call("button", "stop", "press") == [LITERAL["BR02"], LITERAL["CR08"]]


async def test_a_program_reported_only_while_stopping_still_ends_its_vibration(
    attach, monkeypatch
):
    home = await bed(attach)
    home.product.mode, home.product.settings = 0x11, 0b1111
    working, ignored = home.product.operate, [app.BRAKE]

    def operate(payload: bytes) -> bytes:
        if payload[1] in ignored:
            ignored.clear()
            return payload
        return working(payload)

    monkeypatch.setattr(home.product, "operate", operate)
    assert await home.call("button", "stop", "press") == [
        LITERAL["BR02"], LITERAL["BR02"], LITERAL["CR08"]
    ]


async def test_stop_ends_a_vibration_chosen_during_the_program(attach):
    home = await bed(attach)
    await home.call("switch", "mianchong_sleep_program", "turn_on")
    await home.call("number", "massage_intensity", "set_value", value=2)
    await home.call("button", "stop", "press")
    assert home.product.settings == 0 and home.product.mode == app.BRAKE


async def test_an_unanswered_end_of_a_program_is_reported_and_kept(attach, monkeypatch):
    home = await bed(attach)
    home.product.settings = 0b1111
    await home.call("switch", "mianchong_sleep_program", "turn_on")
    original = home.product.operate

    def operate(payload: bytes) -> bytes:
        home.product.silent = payload[1] == app.QUERY and home.product.mode == app.BRAKE
        return original(payload)

    monkeypatch.setattr(home.product, "operate", operate)
    with pytest.raises(HomeAssistantError) as error:
        await home.call("switch", "mianchong_sleep_program", "turn_off")
    assert error.value.translation_key == "bed_stop_unconfirmed"
    monkeypatch.setattr(home.product, "operate", original)
    home.product.silent = False
    assert (await home.call("button", "stop", "press"))[-1] == LITERAL["CR08"]


async def test_a_stuck_history_write_is_not_blamed_on_the_bed(attach, monkeypatch):
    home = await bed(attach)
    controller = home.runtime.controller
    monkeypatch.setattr(type(controller), "ask", AsyncMock(side_effect=TimeoutError))
    with pytest.raises(TimeoutError):
        await controller._get(controller.live(), 0x10, b"")
    assert controller.ask.await_count == 1


# Alarms


STORED = [bytes((7, 30, 0xFC, 1)), bytes((22, 59, 0x7F, 2))]


async def _alarm(home: Home, slot: int, enabled: bool = True, **data) -> list[bytes]:
    await home.act("", name="set_alarm", slot=slot, enabled=enabled, **data)
    return home.frames


async def test_one_alarm_changes_and_the_others_stay(attach):
    home = await bed(attach)
    await _alarm(home, 1, time="08:00", weekdays=["monday", "saturday"])
    assert home.product.alarms == [bytes((8, 0, 0xC2, 1)), STORED[1]]
    await _alarm(home, 1, enabled=False)
    assert home.product.alarms == [bytes((8, 0, 0x42, 1)), STORED[1]]
    await _alarm(home, 3, enabled=False, time="06:00", weekdays=["sunday"])
    assert home.product.alarms == [bytes((8, 0, 0x42, 1)), STORED[1], bytes((6, 0, 0x01, 3))]
    await home.act("toggle", slot=2, enabled=True)
    assert home.product.alarms[1] == bytes((22, 59, 0xFF, 2))
    await home.act("delete", slot=1, confirmed=True)
    assert home.product.alarms == [bytes((22, 59, 0xFF, 1)), bytes((6, 0, 0x01, 2))]
    assert await home.act("alarms") == {"alarms": [
        {"slot": 1, "enabled": True, "time": "22:59", "weekdays": [
            "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]},
        {"slot": 2, "enabled": False, "time": "06:00", "weekdays": ["sunday"]},
    ]}


@pytest.mark.parametrize(("rows", "call", "vector"), [
    ([], {"slot": 1, "time": "07:30",
          "weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"]}, "A02"),
    ([], {"slot": 1, "enabled": False, "time": "08:00", "weekdays": [
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]}, "A05"),
])
async def test_alarm_frames(attach, rows, call, vector):
    home = await bed(attach)
    home.product.alarms = rows
    assert await _alarm(home, **call) == [LITERAL[vector]]


@pytest.mark.parametrize(("call", "key"), [
    ({"slot": 1, "time": "08:00"}, "mianchong_alarm_days"),
    ({"slot": 5, "time": "08:00", "weekdays": ["monday"]}, "mianchong_alarm_next"),
    ({"slot": 1, "time": "22:59", "weekdays": ["monday"]}, "mianchong_alarm_time"),
    ({"slot": 4, "enabled": False}, "mianchong_alarm_missing"),
    ({"time": "08:00", "weekdays": ["monday"]}, "alarm_slot_required"),
])
async def test_alarm_requests_the_bed_cannot_store(attach, call, key):
    home = await bed(attach)
    with pytest.raises(ServiceValidationError) as error:
        await home.act("", name="set_alarm", **{"enabled": True} | call)
    assert error.value.translation_key == key
    assert not home.frames and home.product.alarms == STORED


@pytest.mark.parametrize(("call", "key"), [
    ({"action": "delete", "slot": 1}, "confirmation_required"),
    ({"action": "delete", "confirmed": True}, "mianchong_alarm_slot"),
    ({"action": "toggle", "slot": 1}, "mianchong_alarm_enabled"),
    ({"action": "toggle", "slot": 3, "enabled": True}, "mianchong_alarm_missing"),
])
async def test_alarm_actions_check_their_fields(attach, call, key):
    home = await bed(attach)
    with pytest.raises(ServiceValidationError) as error:
        await home.act(**call)
    assert error.value.translation_key == key and home.product.alarms == STORED


async def test_an_unread_table_is_never_replaced(attach):
    home = await bed(attach)
    home.product.silent = True
    with pytest.raises(HomeAssistantError):
        await _alarm(home, 1, time="08:00", weekdays=["monday"])
    assert not home.frames


async def test_an_unconfirmed_alarm_is_an_error(attach, monkeypatch):
    home = await bed(attach)
    original = home.product.command
    monkeypatch.setattr(
        home.product, "command", lambda command, data: original(command, data) if command != 0x21 else []
    )
    with pytest.raises(HomeAssistantError) as error:
        await _alarm(home, 1, time="08:00", weekdays=["monday"])
    assert error.value.translation_key == "mianchong_not_saved"
    assert len(home.frames) == app.ALARM_ATTEMPTS


# Sleep sensor


@pytest.mark.parametrize(("reading", "in_bed", "moving", "heart", "breath", "snoring"), [
    ((4, 62, 14, 1), "on", "off", "62", "14", "on"),
    ((1, 62, 14, 0), "on", "on", "62", "14", "off"),
    ((3, 0, 0, 0), "on", "off", "unknown", "unknown", "off"),
    ((2, 62, 14, 1), "off", "off", "unknown", "unknown", "unknown"),
    ((0, 62, 14, 1), "unknown", "unknown", "unknown", "unknown", "unknown"),
])
async def test_sleep_readings(attach, reading, in_bed, moving, heart, breath, snoring):
    home = await bed(attach)
    home.product.vitals = bytes(reading)
    await home.poll()
    assert home.state("binary_sensor", "mianchong_bed_presence") == in_bed
    assert home.state("binary_sensor", "mianchong_body_movement") == moving
    assert home.state("binary_sensor", "mianchong_snoring") == snoring
    assert home.state("sensor", "mianchong_heart_rate") == heart
    assert home.state("sensor", "mianchong_breathing_rate") == breath


async def test_health_data_and_alarm_times_stay_private(attach, caplog):
    caplog.set_level(logging.DEBUG)
    home = await bed(attach)
    raw: list[bytes] = []
    home.runtime.controller.set_raw_notify_callback(lambda _uuid, data: raw.append(data))
    await home.poll()
    await home.act("history")
    await _alarm(home, 1, time="08:00", weekdays=["monday"])
    commands = {data[5] for data in raw}
    assert 0x20 in commands and not commands & {0x10, 0x11, 0x13, 0x14, 0x15, 0x16, 0x18, 0x22}
    secrets = [encode(0x14, home.product.vitals), encode(0x01, home.product.codes[0]), home.frames[-1]]
    for secret in secrets:
        assert secret.hex() not in caplog.text
    trace = str(home.runtime.command_trace) if hasattr(home.runtime, "command_trace") else ""
    assert not any(secret.hex() in trace for secret in secrets)
    shown = redact_data(dict(home.runtime.controller_state))
    assert shown["mianchong_heart_rate"] == shown["mianchong_breathing_rate"] == "<int>"
    assert shown["mianchong_bed_presence"] == shown["mianchong_snoring"] == "<bool>"
    assert shown["mianchong_body_movement"] == "<bool>"


async def test_stored_days(hass, attach, freezer):
    freezer.move_to("2026-01-02T09:00:00+00:00")
    home = await bed(attach)
    first, today = (await home.act("history"))["days"]
    assert (first["date"], today["date"]) == ("2026-01-01", "2026-01-02")
    assert first["stage_codes"] == [2] * 1440 and first["snoring"] == [0] * 1440
    assert first["heart_rate"] == [58] * 1440 and today["breathing_rate"] == [15] * 1440
    # Reading never tells the bed that a server has the data.
    assert not {decode(frame)[0] for _, frame in home.writes} & {0x12, 0x17}


async def test_a_part_out_of_order_is_refused(attach, monkeypatch):
    home = await bed(attach)
    original = home.product.history

    def late(command: int, payload: bytes) -> bytes:
        reply = original(command, payload)
        return reply[:1] + b"\x00" + reply[2:] if command == 0x13 and payload == b"\x01" else reply

    monkeypatch.setattr(home.product, "history", late)
    with pytest.raises(HomeAssistantError) as error:
        await home.act("history")
    assert error.value.translation_key == "mianchong_history"


async def test_a_raw_capture_hides_the_replies(hass, monkeypatch):
    """The shared capture already hides this channel, which other private devices use too."""
    from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner

    runner = BLEDiagnosticRunner(hass, ADDRESS)
    monkeypatch.setattr(runner, "_safe_services", lambda: list(FakeServices(case(BED)[1])))
    for frame in (encode(0x14, bytes((4, 62, 14, 0))), encode(0x22, bytes(20))):
        await runner._handle_notification(NOTIFY, frame)
    assert len(runner._notifications) == 2
    assert not any("7eaaaa" in str(notification) for notification in runner._notifications)


async def test_older_firmware_stores_no_rates(attach, monkeypatch):
    monkeypatch.setattr("scripts.wire_beds.mianchong.VERSION", b"MODEL_V1.0_V1.0.4_X")
    home = await bed(attach)
    days = (await home.act("history"))["days"]
    assert all("heart_rate" not in day for day in days)
    assert not {decode(frame)[0] for _, frame in home.writes} & {0x15, 0x16, 0x18}


# Air mattress


async def mattress(attach, **state) -> Home:
    product = Mattress()
    for key, value in state.items():
        setattr(product, key, value)
    home = await attach(product)
    await home.poll()
    return home


def sent(home: Home) -> list[bytes]:
    return [decode(frame)[1] for frame in home.frames]


@pytest.mark.parametrize(("work", "vectors"), [
    (0, {"firm": "M07"}), (1, {"soft": "M04", "medium": "M05", "firm": "M06"}),
    (3, {"firm": "M06"}),
])
async def test_firmness_keeps_the_mode(attach, work, vectors):
    home = await mattress(attach, work=work)
    for option, vector in vectors.items():
        assert await home.call(
            "select", "mianchong_firmness", "select_option", option=option
        ) == [LITERAL[vector]]
        assert home.state("select", "mianchong_firmness") == option


async def test_firmness_keeps_a_running_sleep_aid(attach):
    home = await mattress(attach, work=0)
    select = "select_option"
    # Without a chosen time.
    assert await home.call("select", "mianchong_sleep_aid", select, option="wave") == [LITERAL["M09"]]
    assert await home.call("select", "mianchong_firmness", select, option="firm") == [LITERAL["M20"]]
    assert home.state("select", "mianchong_sleep_aid") == "wave"
    # With the time this controller sent, not the time that is left.
    home.product.firmness = 1
    assert await home.call("select", "mianchong_sleep_aid_timer", select, option="15") == [LITERAL["M10"]]
    assert float(home.state("sensor", "mianchong_sleep_aid_left")) == 15
    assert await home.call("select", "mianchong_firmness", select, option="firm") == [LITERAL["M19"]]
    # It is still sent after a reconnect.
    home.link.drop()
    assert await home.runtime.async_connect()
    await home.poll()
    home.product.firmness = 1
    assert await home.call("select", "mianchong_firmness", select, option="firm") == [LITERAL["M19"]]
    home.product.firmness = 1
    assert await home.call("select", "mianchong_sleep_aid", select, option="off") == [LITERAL["M13"]]
    assert await home.call("select", "mianchong_sleep_aid", select, option="off") == []


async def test_the_timer_waits_for_a_sleep_aid(attach):
    home = await mattress(attach, work=0)
    select = "select_option"
    assert await home.call("select", "mianchong_sleep_aid_timer", select, option="20") == []
    assert home.state("select", "mianchong_sleep_aid_timer") == "20"
    assert await home.call("select", "mianchong_sleep_aid", select, option="breath") == [LITERAL["M11"]]
    assert await home.call("select", "mianchong_firmness", select, option="soft") == [LITERAL["M21"]]
    home.product.firmness = 2
    assert await home.call("select", "mianchong_sleep_aid_timer", select, option="30") == [LITERAL["M26"]]


async def test_a_sleep_aid_on_the_phones_manual_mode_ends_alone(attach):
    home = await mattress(attach, work=6, firmness=2, aid=1)
    assert await home.call(
        "select", "mianchong_sleep_aid", "select_option", option="off"
    ) == [LITERAL["M25"]]


async def test_adaptive_adjustment(attach):
    home = await mattress(attach, work=0)
    key = "mianchong_adaptive"
    assert await home.call("switch", key, "turn_on") == [LITERAL["M02"]]
    assert home.state("switch", key) == "on" and home.state("sensor", "mianchong_mode") == "adaptive"
    assert await home.call("switch", key, "turn_on") == []
    assert await home.call("switch", key, "turn_off") == [LITERAL["M03"]]
    # Off never ends the manual mode.
    home.product.work = 6
    assert await home.call("switch", key, "turn_off") == []


async def test_zones_send_the_reported_levels(attach):
    home = await mattress(attach, work=6, zones=[1, 2, 3, 4, 5, 6])
    assert await home.call("number", "mianchong_zone_1", "set_value", value=10) == [LITERAL["M24"]]
    assert float(home.state("number", "mianchong_zone_1")) == 10
    home.product.zones = [1, 2, 3, 4, 5, 6]
    # Firmness keeps the zones here, as the app's manual page does.
    assert await home.call(
        "select", "mianchong_firmness", "select_option", option="soft"
    ) == [LITERAL["M16"]]
    home.product.firmness, home.product.zones = 1, [1, 2, 3, 4, 5, 6]
    assert await home.call(
        "select", "mianchong_firmness", "select_option", option="firm"
    ) == [LITERAL["M22"]]
    home.product.firmness, home.product.zones = 1, [5] * 6
    assert await home.call("number", "mianchong_zone_6", "set_value", value=1) == [LITERAL["M15"]]


async def test_a_zone_leaves_adaptive_mode_first(attach):
    home = await mattress(attach, work=1)
    assert await home.call("number", "mianchong_zone_1", "set_value", value=10) == [
        LITERAL["M03"], LITERAL["M14"]
    ]


async def test_a_zone_never_ends_a_sleep_aid(attach):
    home = await mattress(attach, work=0, aid=2)
    with pytest.raises(ServiceValidationError) as error:
        await home.call("number", "mianchong_zone_3", "set_value", value=9)
    assert error.value.translation_key == "mianchong_sleep_aid_on"
    assert not home.frames and home.product.aid == 2


async def test_a_sleep_aid_that_starts_meanwhile_is_kept(attach, monkeypatch):
    home = await mattress(attach, work=1)
    original = home.product.command

    def started(command: int, payload: bytes) -> list[bytes]:
        reply = original(command, payload)
        if command == 0x20:
            home.product.aid = 1
        return reply

    monkeypatch.setattr(home.product, "command", started)
    with pytest.raises(ServiceValidationError):
        await home.call("number", "mianchong_zone_1", "set_value", value=10)
    assert home.frames == [LITERAL["M03"]] and home.product.aid == 1


@pytest.mark.parametrize("state", [{"silent": True}, {"work": 9}, {"firmness": 3}, {"aid": 3}])
async def test_nothing_is_sent_from_an_unknown_state(attach, state):
    home = await mattress(attach)
    for key, value in state.items():
        setattr(home.product, key, value)
    for platform, key, service, data in (
        ("select", "mianchong_firmness", "select_option", {"option": "firm"}),
        ("select", "mianchong_sleep_aid", "select_option", {"option": "wave"}),
        ("switch", "mianchong_adaptive", "turn_off", {}),
        ("number", "mianchong_zone_1", "set_value", {"value": 3}),
    ):
        with pytest.raises(HomeAssistantError) as error:
            await home.call(platform, key, service, **data)
        assert error.value.translation_key == "mianchong_silent" and not home.frames


async def test_mattress_readings(attach):
    home = await mattress(attach, work=5, faults=0b101, since=10**12)
    values = {part: home.state("sensor", f"mianchong_{part}_pressure") for part in app.PRESSURES}
    assert [float(value) for value in values.values()] == [10, 20, 30, 40, 50, 60]
    assert home.state("sensor", "mianchong_mode") == "manual"
    assert home.state("binary_sensor", "mianchong_adjusting") == "on"
    assert home.state("binary_sensor", "mianchong_fault_overheated") == "on"
    assert home.state("binary_sensor", "mianchong_fault_pump") == "off"
    assert home.state("binary_sensor", "mianchong_fault_leak") == "on"
    rows = er.async_entries_for_config_entry(er.async_get(home.hass), home.entry.entry_id)
    assert not [row for row in rows if row.domain == "cover" or "position" in row.unique_id]


async def test_the_actions_need_a_bed_base(attach):
    home = await mattress(attach)
    for name, data in ((BED, {"action": "history"}), ("set_alarm", {"slot": 1, "enabled": False})):
        with pytest.raises(HomeAssistantError):
            await home.hass.services.async_call(
                DOMAIN, name,
                {"device_id": home.row("button", home.button).device_id, **data},
                blocking=True, return_response=name == BED,
            )
    assert not home.frames[2:]


def test_a_named_bed_keeps_its_direction():
    """The byte belongs to the name. A nameless sighting keeps the one setup saw."""
    from custom_components.adjustable_bed.beds.mianchong.controller import build_controller

    def built(stored: str | None, *live: str | None) -> int:
        coordinator = SimpleNamespace(hass=SimpleNamespace(data={}), address=ADDRESS)
        context = SimpleNamespace(
            coordinator=coordinator, variant=app.BASE, data={"ble_device_name": stored},
            live_device_name=live[0], advertisement_local_name=live[1], advertisement_name=live[2],
        )
        return asyncio.run(build_controller(context))._direction

    assert built(None, "Bedstead_L", None, None) == 0x52
    assert built(None, None, "Bedstead_R", None) == 0x52
    assert built("Bedstead_L", "MB-650", None, None) == 0
    assert built("Bedstead_R", ADDRESS, None, ADDRESS) == 0x52
    assert built(None, "Bedstead_l", None, None) == 0
