"""SHUS feedback and command ownership exercised through an offline BLE client."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from typing import Literal
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from bleak.backends.bluezdbus.utils import assert_gatt_reply
from bleak.exc import BleakDBusError, BleakGATTProtocolError
from dbus_fast import Message
from homeassistant.components import number, select, switch
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.shus import controller as runtime
from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, _should_add_button
from custom_components.adjustable_bed.codec import shus as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_SHUS,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_MOTOR_COUNT,
    CONF_PRODUCT_TYPE,
    CONF_READ_POSITIONS,
    CONF_SHUS_LIFT_LAYOUT,
    DOMAIN,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type, get_bed_type_options
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.pairing import build_pair_entry_data, effective_child_data
from custom_components.adjustable_bed.profiles import shus as app
from custom_components.adjustable_bed.select import AdjustableBedControllerSelect
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_questions import REQUIRED, setup_profile_for
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from scripts.wire_snapshot import FakeClock, virtual_time

_ADDR = "AA:BB:CC:DD:EE:FF"
_NOW = datetime(2026, 12, 2, 8, 9, 10)


@dataclass
class Characteristic:
    uuid: str
    handle: int
    properties: tuple[str, ...]


def _body(left: int = 40, right: int = 60, current: int = 19) -> bytes:
    return bytes.fromhex("bb 12 31 01 03") + bytes((left, right, 25, 35, current, 29, *([0] * 7)))


def _waist(left: int = 20, right: int = 15) -> bytes:
    return bytes.fromhex("bb 0b 31 06") + bytes((left, right, 20, 25, 21, 22, 126))


def _settings(
    mode: int = 1, hour: int = 8, minute: int = 15, days: int = 1,
    *, positions: tuple[int, int, int, int] = (3, 7, 9, 10),
) -> bytes:
    return (
        bytes.fromhex("bb 12 31 05") + bytes(positions)
        + bytes((mode, hour, minute, days))
        + bytes.fromhex("00 77 06 1e 1f aa")
    )


class Client:
    address = _ADDR
    is_connected = True

    def __init__(self, response_only: bool = False) -> None:
        properties = ("write",) if response_only else ("write", "write-without-response")
        self.writer = Characteristic(codec.WRITE_UUID, 12, properties)
        self.notifier = Characteristic(codec.NOTIFY_UUID, 31, ("notify",))
        # The app walks the full table. These are separate arbitrary test services.
        self.services = [
            SimpleNamespace(characteristics=[item]) for item in (self.writer, self.notifier)
        ]
        self.callback: Callable | None = None
        self.writes = []
        self.on_write: Callable[[bytes], None] | None = None

    async def start_notify(self, characteristic, callback) -> None:
        assert characteristic is self.notifier
        self.callback = callback

    async def stop_notify(self, characteristic) -> None:
        assert characteristic is self.notifier

    async def write_gatt_char(self, characteristic, data, *, response) -> None:
        assert characteristic is self.writer
        self.writes.append((bytes(data), response))
        if self.on_write is not None:
            self.on_write(data)

    def report(self, data: bytes, sender: Characteristic | None = None) -> None:
        assert self.callback is not None
        self.callback(sender or self.notifier, bytearray(data))


class _ObservedLock(asyncio.Lock):
    """Signal that an operation is waiting for the actual GATT writer."""

    def __init__(self):
        super().__init__()
        self.queued = asyncio.Event()

    async def acquire(self) -> Literal[True]:
        if self.locked():
            self.queued.set()
        return await super().acquire()


@pytest.fixture
async def rig(monkeypatch):
    monkeypatch.setattr(app, "CLOCK_DELAY", 100)
    monkeypatch.setattr(app, "HEARTBEAT_START", 100)
    monkeypatch.setattr(app, "FEEDBACK_WAIT", 0.025)
    monkeypatch.setattr(runtime.dt_util, "now", lambda: _NOW)
    owners = []

    def make(layout=app.Layout.ONE, *, response_only=False, lift=app.LiftLayout.NONE):
        client = Client(response_only=response_only)
        tasks = []

        def launch(hass, coro, *, name):
            task = asyncio.create_task(coro, name=name)
            tasks.append(task)
            return task

        coordinator = SimpleNamespace(
            address=_ADDR,
            client=client,
            cancel_command=asyncio.Event(),
            command_scheduler=SimpleNamespace(
                active=None, has_pending=False, has_pending_stop=False
            ),
            record_command_trace=Mock(),
            save_app_state=Mock(),
            handle_controller_state_updates=Mock(),
            entry=SimpleNamespace(async_create_background_task=launch),
            hass=object(),
        )
        bed = runtime.ShusController(coordinator, layout, lift)
        coordinator.controller = bed
        owners.append((bed, tasks))
        return bed, coordinator, client

    yield make

    for bed, tasks in owners:
        bed.on_disconnect()
        await asyncio.gather(*tasks, return_exceptions=True)


def test_shus_only_has_the_explicit_setup_choices():
    profile = setup_profile_for({CONF_BED_TYPE: BED_TYPE_SHUS})
    question, lift, read = profile.questions
    assert question.key == CONF_PRODUCT_TYPE
    assert question.default_for({}) is REQUIRED
    assert set(question.options({})) == set(app.Layout)
    assert question.default_for({CONF_PRODUCT_TYPE: "two"}) is REQUIRED
    assert lift.key == CONF_SHUS_LIFT_LAYOUT
    assert lift.default_for({}) == app.LiftLayout.NONE
    assert set(lift.options({})) == set(app.LiftLayout)
    assert not read.asked({})
    assert read.asked({CONF_SHUS_LIFT_LAYOUT: app.LiftLayout.SPLIT})
    assert read.default_for({CONF_DISABLE_ANGLE_SENSING: True}) is False
    split = profile.settled({CONF_SHUS_LIFT_LAYOUT: app.LiftLayout.SPLIT})
    assert CONF_DISABLE_ANGLE_SENSING not in split
    assert split[CONF_MOTOR_COUNT] == 3
    assert not reads_positions({CONF_BED_TYPE: BED_TYPE_SHUS})
    assert reads_positions({CONF_BED_TYPE: BED_TYPE_SHUS, CONF_SHUS_LIFT_LAYOUT: "split"})
    assert any(row["value"] == "shus" for row in get_bed_type_options())
    advertisement = SimpleNamespace(
        name="SHUS-03",
        address=_ADDR,
        service_uuids=[codec.WRITE_UUID, codec.NOTIFY_UUID],
        service_data={},
        manufacturer_data={},
        connectable=True,
    )
    assert detect_bed_type(advertisement) != "shus"


@pytest.mark.parametrize("read", (None, False), ids=("default", "disabled"))
async def test_shus_paired_lift_setting_uses_the_sides_position_choice(
    hass, enable_custom_integrations, read,
):
    receiver = {CONF_BED_TYPE: BED_TYPE_SHUS, CONF_PRODUCT_TYPE: app.Layout.ONE}
    left = {**receiver, CONF_ADDRESS: _ADDR, CONF_DISABLE_ANGLE_SENSING: True}
    right = {
        **receiver, CONF_ADDRESS: "AA:BB:CC:DD:EE:01",
        CONF_SHUS_LIFT_LAYOUT: app.LiftLayout.WHOLE,
    }
    entry = MockConfigEntry(
        domain=DOMAIN, data=build_pair_entry_data(left, right, name="SHUS"),
        version=5, minor_version=11,
    )
    entry.add_to_hass(hass)
    options = hass.config_entries.options
    menu = await options.async_init(entry.entry_id)
    form = await options.async_configure(menu["flow_id"], {"next_step_id": "left_settings"})
    answers = {CONF_SHUS_LIFT_LAYOUT: app.LiftLayout.SPLIT}
    if read is not None:
        answers[CONF_READ_POSITIONS] = read
    result = await options.async_configure(form["flow_id"], answers)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    saved_left = effective_child_data(entry.data, SIDE_LEFT, entry.options)
    saved_right = effective_child_data(entry.data, SIDE_RIGHT, entry.options)
    assert saved_left[CONF_SHUS_LIFT_LAYOUT] == app.LiftLayout.SPLIT
    assert (CONF_DISABLE_ANGLE_SENSING in saved_left) is (read is False)
    assert reads_positions(saved_left) is (read is None)
    assert saved_right[CONF_SHUS_LIFT_LAYOUT] == app.LiftLayout.WHOLE
    assert reads_positions(saved_right)


@pytest.mark.parametrize(
    ("lift", "position", "flat", "tv", "memory"),
    [
        (app.LiftLayout.WHOLE, "aa08c70a0a0a0a1412", "aa08c7000000001412",
         "aa08c7140914091412", "aa08c7070a070a1412"),
        (app.LiftLayout.SPLIT, "aa08c70a0a070a1412", "aa08c7000007001412",
         "aa08c7140907091412", "aa08c7030a070a1412"),
    ],
)
async def test_lift_targets_presets_and_local_memory(rig, lift, position, flat, tv, memory):
    bed, coordinator, client = rig(lift=lift)
    feedback = Mock()
    await bed.start_notify(feedback)
    client.report(_settings())
    # The app's page for one lift reads byte 5, beside the foot. Byte 4 is a left half.
    feedback.assert_any_call("back", 35 if lift is app.LiftLayout.WHOLE else 15)
    feedback.assert_any_call("legs", 50)
    assert [spec.native_max_value for spec in bed.position_number_specs] == (
        [100, 90] if lift is app.LiftLayout.WHOLE else [100, 100, 90]
    )
    slots = (1,) if lift is app.LiftLayout.WHOLE else (1, 2)
    assert {
        description.key
        for description in BUTTON_DESCRIPTIONS
        if description.memory_slot is not None and _should_add_button(description, bed, False)
    } == {f"{action}_memory_{slot}" for slot in slots for action in ("preset", "program")}
    await bed.set_motor_position("back", 52)
    await bed.preset_flat()
    await bed.preset_tv()
    await bed.program_memory(1)
    coordinator.save_app_state.assert_called_once_with(bed)
    restored = bed.persisted_app_state
    bed.restore_persisted_app_state(restored)
    await bed.preset_memory(1)
    assert [frame.hex() for frame, _ in client.writes] == [position, flat, tv, memory]


async def test_timed_move_releases_on_deadline_with_slow_writes(rig, monkeypatch):
    bed, _, client = rig(lift=app.LiftLayout.WHOLE, response_only=True)
    await bed.start_notify()
    motor = bed.motor_control_specs[0]
    assert motor.timed_move_fn is not None
    submitted_ms = []
    original_write = client.write_gatt_char

    async def slow_write(characteristic, data, *, response):
        submitted_ms.append(round((loop.time() - started) * 1000))
        await original_write(characteristic, data, response=response)
        await asyncio.sleep(0.4)

    monkeypatch.setattr(client, "write_gatt_char", slow_write)
    with virtual_time(FakeClock()):
        client.report(_settings())
        loop = asyncio.get_running_loop()
        started = loop.time()
        await motor.timed_move_fn(bed, True, 1000)

    assert submitted_ms == [0, 400, 800, 1000]
    assert client.writes[-1] == client.writes[-2]


@pytest.mark.parametrize(
    ("positions", "correction"),
    [
        ((7, 12, 9, 14), "aa08c70a0a0a0a1412"),
        ((7, 12, 9, 8), "aa08c70a080a081412"),
        ((7, 8, 9, 14), "aa08c7080a080a1412"),
        ((7, 10, 9, 14), None),
    ],
)
async def test_pregnancy_correction_respects_the_app_branches(rig, positions, correction):
    bed, _, client = rig(lift=app.LiftLayout.WHOLE)
    await bed.start_notify()
    client.report(_settings(positions=positions))
    await bed.set_mode("pregnancy")
    assert [frame.hex() for frame, _ in client.writes] == [
        "aa0ad8080000000000", *([correction] if correction else []),
    ]


async def test_lift_cancel_replays_only_the_last_submitted_target(rig):
    bed, coordinator, client = rig(lift=app.LiftLayout.SPLIT)
    await bed.start_notify()
    client.report(_settings())
    client.on_write = lambda _: coordinator.cancel_command.set()
    motor = next(spec for spec in bed.motor_control_specs if spec.key == "right_back")
    with pytest.raises(asyncio.CancelledError):
        await motor.close_fn(bed)
    assert [frame.hex() for frame, _ in client.writes] == ["aa08c7030a060a1412"] * 2


@pytest.mark.parametrize("active", [True, False])
async def test_first_split_arrow_uses_feedback_received_while_queued_and_keeps_live_targets(
    rig, monkeypatch, active,
):
    bed, _, client = rig(lift=app.LiftLayout.SPLIT)
    monkeypatch.setattr(bed, "motor_pulse_settings", lambda: (1, app.LIFT_STEP_MS))
    await bed.start_notify()
    client.report(_settings())
    if active:
        await bed.preset_tv()
        client.writes.clear()
    bed._ble_lock = lock = _ObservedLock()
    async with lock:
        move = asyncio.create_task(bed._move_lift(("right_back",), -1))
        await lock.queued.wait()
        client.report(_settings(positions=(12, 9, 1, 6)))
    await move
    # TV's left head and foot can still be travelling. Without TV, keep the new readings.
    expected = "aa08c7140908091412" if active else "aa08c70c0608061412"
    assert [frame.hex() for frame, _ in client.writes] == [expected, expected]


@pytest.mark.parametrize("arrow", [True, False])
async def test_child_mode_drops_queued_lifts_even_if_unlocked_in_the_same_notification(rig, arrow):
    bed, _, client = rig(lift=app.LiftLayout.SPLIT)
    await bed.start_notify()
    client.report(_settings())
    bed._ble_lock = lock = _ObservedLock()
    async with lock:
        move = asyncio.create_task(bed.move_back_down() if arrow else bed.preset_tv())
        await lock.queued.wait()
        client.report(_settings(4) + _settings(1))
    with pytest.raises(ServiceValidationError, match="Child mode"):
        await move
    assert not client.writes
    await bed.preset_flat()
    assert [frame.hex() for frame, _ in client.writes] == ["aa08c7000007001412"]


async def test_child_mode_holds_back_the_next_step_and_target_replay_but_keeps_a_sent_target(rig):
    bed, _, client = rig(lift=app.LiftLayout.SPLIT)
    await bed.start_notify()
    with virtual_time(FakeClock()):
        client.report(_settings())
        client.on_write = lambda _: client.report(_settings(4))
        with pytest.raises(ServiceValidationError, match="Child mode"):
            await bed.move_back_down()
        with pytest.raises(ServiceValidationError, match="Child mode"):
            await bed.preset_flat()
        client.on_write = None
        client.report(_settings(1))
        await bed._preset("tv", "right_back")
    assert [frame.hex() for frame, _ in client.writes] == [
        "aa08c7020a070a1412", "aa08c7020914091412",
    ]


async def test_split_presets_preserve_previous_target_until_feedback_matches(rig):
    bed, _, client = rig(lift=app.LiftLayout.SPLIT)
    await bed.start_notify()
    client.report(_settings())

    await bed.preset_tv()
    await bed._preset("relax", "right_back")
    client.report(_settings(positions=(20, 10, 9, 9)))
    client.report(_settings(positions=(14, 10, 9, 9)))
    await bed._preset("flat", "right_back")

    assert [frame.hex() for frame, _ in client.writes] == [
        "aa08c7140907091412",
        "aa08c714090a091412",
        "aa08c70e0000001412",
    ]


@pytest.mark.parametrize(
    "problem", ["address", "duplicate", "read_only", "no_notify", "same_handle"]
)
async def test_wrong_route_never_subscribes_or_writes(rig, problem):
    bed, _, client = rig()
    if problem == "address":
        client.address = "AA:BB:CC:DD:EE:00"
    elif problem == "duplicate":
        other = Characteristic(codec.WRITE_UUID, 32, ("read",))
        client.services.append(SimpleNamespace(characteristics=[other]))
    elif problem == "read_only":
        client.writer.properties = ("read",)
    elif problem == "no_notify":
        client.notifier.properties = ("indicate",)
    else:
        client.notifier.handle = client.writer.handle

    with pytest.raises(BedNotConnectedError):
        await bed.start_notify()
    assert client.callback is None
    assert client.writes == []


@pytest.mark.parametrize("notify", [True, False])
async def test_setup_probe_qualifies_gatt_without_subscribing_or_writing(hass, monkeypatch, notify):
    from custom_components.adjustable_bed import config_flow
    from tests.test_config_flow import _fresh_gate

    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    client = Client()
    if not notify:
        client.notifier.properties = ("read",)
    client.disconnect = AsyncMock()
    info = AsyncMock()
    establish = AsyncMock(return_value=client)
    freshness, device = _fresh_gate("hci0", -55)
    monkeypatch.setattr(
        config_flow, "async_gate_connection", lambda *_a, **_kw: (freshness, device)
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    monkeypatch.setattr(config_flow, "read_ble_device_info", info)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)

    report = await flow._probe_capabilities(_ADDR, "auto", BED_TYPE_SHUS)

    assert report.connected is notify
    assert bool(report.error) is not notify
    assert establish.await_args.kwargs["use_services_cache"] is False
    assert client.callback is None
    assert client.writes == []
    info.assert_not_awaited()
    client.disconnect.assert_awaited_once()


@pytest.mark.parametrize("response", [False, True])
async def test_heat_without_layout_or_telemetry(rig, response):
    bed, _, client = rig(app.Layout.HEAT, response_only=response)
    await bed.start_notify()
    assert not bed.supports_motor_control
    assert not bed.motor_control_specs
    assert not bed.supports_preset_flat
    assert not bed.supports_stop_all
    assert not bed.supports_memory_presets
    assert bed.memory_slot_count == 0
    assert [spec.key for spec in bed.controller_number_specs] == ["shus_heat"]
    for method, argument in ((bed.set_heat, 6), (bed.set_heat, 1.5), (bed.set_heat, True)):
        with pytest.raises(ServiceValidationError):
            await method(argument)
    with pytest.raises(ServiceValidationError, match="selected SHUS lift layout"):
        await bed.write_command(codec.motor_vector(0, 0, 0, 0))
    await bed.set_heat(5)
    await bed.set_heat(0)
    assert client.writes == [(bytes.fromhex(data), response) for data in ("aa05c405", "aa05c400")]


async def test_one_waits_and_preserves_latest_reported_opposite_firmness(rig):
    bed, _, client = rig()
    await bed.start_notify()
    pending = asyncio.create_task(bed.set_firmness(1, 55))
    await asyncio.sleep(0)
    client.report(_body(left=139), sender=client.writer)
    assert client.writes == []
    client.report(_body(left=139))
    await pending
    assert client.writes == [(bytes.fromhex("aa06c58b37"), False)]
    client.report(_body(left=139, right=60))
    with pytest.raises(ServiceValidationError, match="up-to-date feedback"):
        await bed.set_firmness(0, 40)
    client.report(_body(left=139, right=55))
    await bed.set_firmness(0, 40)
    assert client.writes[-1][0] == bytes.fromhex("aa06c52837")


async def test_two_requires_two_fresh_reports_and_preserves_raw_sections(rig, monkeypatch):
    bed, _, client = rig(app.Layout.TWO)
    await bed.start_notify()
    client.report(_body())
    with pytest.raises(ServiceValidationError, match="up-to-date feedback"):
        await bed.set_firmness(2, 160)
    with pytest.raises(ServiceValidationError):
        await bed.set_firmness(2, 159)
    assert client.writes == []
    client.report(_waist(right=137))
    await bed.set_firmness(2, 160)
    assert client.writes[-1][0] == bytes.fromhex("aa08c5283ca089")
    client.report(_waist(left=160, right=137))
    monkeypatch.setattr(app, "FEEDBACK_MAX_AGE", 0)
    with pytest.raises(ServiceValidationError, match="up-to-date feedback"):
        await bed.set_firmness(1, 45)
    assert len(client.writes) == 1


async def test_disconnect_invalidates_callback_parser_state_and_pending_write(rig):
    bed, coordinator, old = rig()
    await bed.start_notify()
    old.report(_body()[:7])
    waiting = asyncio.create_task(bed.set_firmness(0, 50))
    await asyncio.sleep(0)
    await bed.stop_notify()
    new = coordinator.client = Client()
    await bed.start_notify()
    old.report(_body())
    new.report(_body()[7:])
    with pytest.raises(BedNotConnectedError):
        await waiting
    with pytest.raises(ServiceValidationError, match="up-to-date feedback"):
        await bed.set_firmness(0, 50)
    assert old.writes == new.writes == []
    new.report(_body())
    await bed.set_firmness(0, 50)
    assert new.writes[-1][0] == bytes.fromhex("aa06c5323c")


async def test_no_write_from_old_link_after_gatt_lane_wait(rig):
    bed, coordinator, old = rig()
    await bed.start_notify()
    old.report(_body())
    async with bed._ble_lock:
        waiting = asyncio.create_task(bed.set_firmness(0, 50))
        await asyncio.sleep(0)
        new = coordinator.client = Client()
        bed.on_disconnect()
        await bed.start_notify()
        new.report(_body())
    with pytest.raises(ConnectionError):
        await waiting
    assert old.writes == new.writes == []


async def test_traction_value_and_alternating_end_ownership(rig):
    bed, _, client = rig(app.Layout.THREE)
    await bed.start_notify()
    client.report(_body())
    client.report(_waist())
    await bed.set_traction(1, start=True)
    assert client.writes[-1][0] == bytes.fromhex("aa08c5283c14a0")
    client.report(_waist(right=160))
    await bed.set_traction(1, start=False)
    client.report(_waist(right=5))
    await bed.set_traction(1, start=True)
    client.report(_waist(right=160))
    await bed.set_traction(1, start=False)
    assert [payload[-1] for payload, _ in client.writes] == [160, 5, 160, 10]
    with pytest.raises(ServiceValidationError):
        await bed.set_firmness(2, 160)
    with pytest.raises(ServiceValidationError):
        await bed.run_gauge(0, 55)


@pytest.mark.parametrize("mode", [2, 3, 255])
async def test_mode_refuses_privacy_and_unknown_state(rig, mode):
    bed, _, client = rig(app.Layout.HEAT)
    await bed.start_notify()
    client.report(_settings(mode))
    with pytest.raises(ServiceValidationError, match="unsupported bed mode"):
        await bed.set_mode("off")
    assert client.writes == []
    client.report(_settings(1))
    await bed.set_mode("child")
    assert client.writes == [(bytes.fromhex("aa0ad8040000000000"), False)]


async def test_mode_rechecks_feedback_at_dispatch(rig):
    bed, _, client = rig()
    await bed.start_notify()
    client.report(_settings())
    async with bed._ble_lock:
        pending = asyncio.create_task(bed.set_mode("off"))
        await asyncio.sleep(0)
        client.report(_settings(3))
    with pytest.raises(ServiceValidationError, match="unsupported bed mode"):
        await pending
    assert not client.writes


async def test_schedules_only_write_on_explicit_calls_and_keep_time_on_disable(rig):
    bed, _, client = rig()
    await bed.start_notify()
    client.report(_settings())
    await asyncio.sleep(0)
    assert client.writes == []
    for bad in (
        AlarmRequest(enabled=True, hour=6, minute=30, reference_time=_NOW),
        AlarmRequest(enabled=False, time_provided=False, reference_time=_NOW),
    ):
        with pytest.raises(ServiceValidationError):
            await bed.configure_alarm(bad)
    assert client.writes == []
    await bed.configure_alarm(
        AlarmRequest(enabled=True, hour=6, minute=30, weekdays=(0, 1, 2, 3, 4), reference_time=_NOW)
    )
    await bed.configure_alarm(AlarmRequest(enabled=False, hour=6, minute=30, reference_time=_NOW))
    await bed.set_inflation(enabled=True, hour=8, minute=15, weekdays=(0,))
    client.report(_settings())
    await bed.set_inflation(enabled=False, hour=None, minute=None, weekdays=())
    assert [frame.hex() for frame, _ in client.writes] == [
        "aa08d1061e1f00de",
        "aa08d1061e0000c1",
        "aa08c8080f0100c6",
        "aa08c8080f0000c7",
    ]


async def test_failed_notify_does_not_start_session(rig):
    bed, _, client = rig()
    client.start_notify = AsyncMock(side_effect=RuntimeError("subscription failed"))
    with pytest.raises(RuntimeError):
        await bed.start_notify()
    with pytest.raises(BedNotConnectedError):
        await bed.set_heat(1)
    assert client.writes == []


async def test_heartbeat_idle_ticks_clock_once_and_no_old_link_frames(rig, monkeypatch):
    monkeypatch.setattr(app, "HEARTBEAT_START", 0.001)
    monkeypatch.setattr(app, "HEARTBEAT_INTERVAL", 0.012)
    monkeypatch.setattr(app, "CLOCK_DELAY", 0.018)
    bed, owner, client = rig()
    await bed.start_notify()
    first = asyncio.Event()
    client.on_write = lambda _: first.set()
    async with asyncio.timeout(1):
        await first.wait()
    assert client.writes[0][0] == codec.heartbeat()
    await bed.set_heat(1)
    owner.command_scheduler.active = object()
    await asyncio.sleep(0.027)
    assert [frame[2] for frame, _ in client.writes] == [0xC9, 0xC4]
    owner.command_scheduler.active = None
    # Startup clock retries its lane after the foreground reservation ends.
    await asyncio.sleep(0.14)
    assert [frame for frame, _ in client.writes].count(codec.clock(_NOW)) == 1
    assert {frame[2] for frame, _ in client.writes} == {0xC3, 0xC4, 0xC9}
    await bed.stop_notify()
    before = list(client.writes)
    await asyncio.sleep(0.025)
    assert client.writes == before
    await bed.start_notify()
    await asyncio.sleep(0.025)
    assert [frame for frame, _ in client.writes].count(codec.clock(_NOW)) == 1


async def test_gauge_uses_signed_current_and_times_out_without_extra_packets(rig, monkeypatch):
    monkeypatch.setattr(app, "GAUGE_INTERVAL", 0.002)
    monkeypatch.setattr(app, "GAUGE_TICKS", 5)
    bed, _, client = rig()
    await bed.start_notify()
    client.report(_body())
    client.on_write = lambda frame: client.report(_body(left=frame[3], current=254))
    with pytest.raises(ServiceValidationError, match="ended before"):
        await bed.run_gauge(0, 55)
    assert [frame.hex() for frame, _ in client.writes] == ["aa06c5643c"]


async def test_gauge_exact_workflow_and_explicit_cancel(rig, monkeypatch):
    monkeypatch.setattr(app, "GAUGE_INTERVAL", 0.002)
    monkeypatch.setattr(app, "GAUGE_TICKS", 30)
    bed, _, client = rig()
    await bed.start_notify()
    client.report(_body())

    current = {100: 98, 20: 25, 80: 81, 30: 35, 55: 55}
    client.on_write = lambda frame: client.report(_body(left=frame[3], current=current[frame[3]]))
    await bed.run_gauge(0, 55)
    assert [frame.hex() for frame, _ in client.writes] == [
        "aa06c5643c",
        "aa06c5143c",
        "aa06c5503c",
        "aa06c51e3c",
        "aa06c5373c",
    ]

    submitted = asyncio.Event()
    client.on_write = lambda _: submitted.set()
    running = asyncio.create_task(bed.run_gauge(0, 55))
    await submitted.wait()
    bed.cancel_gauge()
    await running
    await asyncio.sleep(0.01)
    assert len(client.writes) == 6


@pytest.mark.parametrize("boundary", ["cancel", "deadline"])
async def test_gauge_cannot_submit_when_lock_opens_in_same_turn_as_boundary(
    rig,
    monkeypatch,
    boundary,
):
    bed, _, client = rig()
    await bed.start_notify()
    client.report(_body())
    lock = bed._ble_lock = _ObservedLock()
    loop = asyncio.get_running_loop()
    original_time = loop.time
    elapsed = 0.0
    monkeypatch.setattr(loop, "time", lambda: original_time() + elapsed)
    monkeypatch.setattr(app, "GAUGE_TICKS", 1)
    monkeypatch.setattr(app, "GAUGE_INTERVAL", 1.0)

    async with lock:
        task = asyncio.create_task(bed.run_gauge(0, 55))
        await asyncio.wait_for(lock.queued.wait(), 1)
        # Wake the lock waiter before either asyncio cancellation callback can run.
        if boundary == "cancel":
            bed.cancel_gauge()
        else:
            elapsed = 2.0

    if boundary == "cancel":
        await task
    else:
        with pytest.raises(ServiceValidationError, match="ended before"):
            await task
    assert not client.writes
    await bed.set_firmness(0, 55)
    assert [frame.hex() for frame, _ in client.writes] == ["aa06c5373c"]


@pytest.mark.parametrize("setting", ["heat", "mode"])
async def test_ha_settings_do_not_replace_pending_traction_end(hass, rig, monkeypatch, setting):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ADDRESS: _ADDR, CONF_BED_TYPE: BED_TYPE_SHUS},
    )
    entry.add_to_hass(hass)
    _, _, client = rig()
    owner = AdjustableBedCoordinator(hass, entry)
    bed = runtime.ShusController(owner, app.Layout.THREE)
    owner._client = client
    owner._controller = bed
    owner._link_ready = True
    monkeypatch.setattr(owner, "async_ensure_connected", AsyncMock(return_value=True))
    assert await async_setup_component(hass, "switch", {})
    domain, service = ("number", "set_value") if setting == "heat" else ("select", "select_option")
    assert await async_setup_component(hass, domain, {})
    end_spec = next(
        spec for spec in bed.controller_switch_specs if spec.key == "shus_right_traction"
    )
    end = AdjustableBedControllerSwitch(owner, end_spec)
    if setting == "heat":
        entity = AdjustableBedControllerNumber(owner, bed.controller_number_specs[0])
        component = number.DATA_COMPONENT
        data = {"value": 5}
        expected = "aa05c405"
    else:
        entity = AdjustableBedControllerSelect(owner, bed.controller_select_specs[0])
        component = select.DATA_COMPONENT
        data = {"option": "child"}
        expected = "aa0ad8040000000000"
    await hass.data[switch.DATA_COMPONENT].async_add_entities([end])
    await hass.data[component].async_add_entities([entity])
    await bed.start_notify()
    client.report(_body() + _waist(right=160) + _settings())
    lock = bed._ble_lock = _ObservedLock()
    try:
        async with lock:
            ending = asyncio.create_task(
                hass.services.async_call(
                    "switch",
                    "turn_off",
                    {"entity_id": end.entity_id},
                    blocking=True,
                )
            )
            await asyncio.wait_for(lock.queued.wait(), 1)
            setting_admitted = asyncio.Event()
            enqueue = owner.command_scheduler.enqueue

            async def observe_enqueue(*args, **kwargs):
                handle = await enqueue(*args, **kwargs)
                setting_admitted.set()
                return handle

            monkeypatch.setattr(owner.command_scheduler, "enqueue", observe_enqueue)
            updating = asyncio.create_task(
                hass.services.async_call(
                    domain,
                    service,
                    {"entity_id": entity.entity_id, **data},
                    blocking=True,
                )
            )
            await asyncio.wait_for(setting_admitted.wait(), 1)
        await asyncio.gather(ending, updating)
        assert [frame.hex() for frame, _ in client.writes] == ["aa08c5283c1405", expected]
    finally:
        await bed.stop_notify()
        owner._client = None
        await owner.async_shutdown()


def _reject_write_from_bluez(message: str) -> None:
    call = Message(path="/org/bluez/test", member="WriteValue", serial=1)
    assert_gatt_reply(Message.new_error(call, "org.bluez.Error.NotPermitted", message))


@pytest.mark.parametrize("setting", ["mode", "inflation"])
@pytest.mark.parametrize("definite", [True, False])
async def test_settings_retry_only_after_definite_write_rejection(rig, setting, definite):
    bed, _, client = rig(app.Layout.HEAT)
    await bed.start_notify()
    client.report(_settings())

    async def enable():
        if setting == "mode":
            await bed.set_mode("child")
        else:
            await bed.set_inflation(enabled=True, hour=7, minute=30, weekdays=(0,))

    async def disable():
        if setting == "mode":
            await bed.set_mode("off")
        else:
            await bed.set_inflation(enabled=False, hour=None, minute=None, weekdays=())

    def fail(_frame):
        if definite:
            _reject_write_from_bluez("Write not permitted")
        raise TimeoutError("delivery unknown")

    client.on_write = fail
    with pytest.raises(BleakGATTProtocolError if definite else TimeoutError):
        await enable()
    client.on_write = None
    client.report(_settings())
    if definite:
        await disable()
        expected = "aa0ad8000000000000" if setting == "mode" else "aa08c8080f0000c7"
        assert len(client.writes) == 2 and client.writes[-1][0].hex() == expected
    else:
        with pytest.raises(ServiceValidationError, match="up-to-date feedback"):
            await disable()
        assert len(client.writes) == 1


@pytest.mark.parametrize("confirmed_during_write", [False, True])
async def test_rejected_inflation_write_preserves_earlier_uncertainty(rig, confirmed_during_write):
    bed, _, client = rig(app.Layout.HEAT)
    await bed.start_notify()
    client.report(_settings())

    def fail(_frame):
        raise TimeoutError("delivery unknown")

    client.on_write = fail
    with pytest.raises(TimeoutError, match="delivery unknown"):
        await bed.set_inflation(enabled=True, hour=7, minute=30, weekdays=(0,))

    def reject(_frame):
        if confirmed_during_write:
            client.report(_settings(hour=7, minute=30))
        _reject_write_from_bluez("Write not permitted")

    client.on_write = reject
    with pytest.raises(BleakGATTProtocolError):
        await bed.set_inflation(enabled=True, hour=6, minute=45, weekdays=(0,))

    client.on_write = None
    if not confirmed_during_write:
        with pytest.raises(ServiceValidationError, match="up-to-date feedback"):
            await bed.set_inflation(enabled=False, hour=None, minute=None, weekdays=())
        assert len(client.writes) == 2
        client.report(_settings(hour=7, minute=30))
    await bed.set_inflation(enabled=False, hour=None, minute=None, weekdays=())
    assert client.writes[-1][0][3:6] == bytes((7, 30, 0))


@pytest.mark.parametrize(
    ("message", "error_type"),
    [("Write not permitted", BleakGATTProtocolError), ("Not paired", BleakDBusError)],
)
async def test_definite_firmness_rejection_allows_traction_end_after_new_reports(
    rig,
    message,
    error_type,
):
    bed, _, client = rig(app.Layout.THREE)
    await bed.start_notify()
    client.report(_body() + _waist(right=160))
    client.on_write = lambda _: _reject_write_from_bluez(message)
    with pytest.raises(error_type):
        await bed.set_firmness(0, 55)
    client.on_write = None
    client.report(_body(left=40, right=65) + _waist(left=25, right=160))
    await bed.set_traction(1, start=False)
    assert [frame.hex() for frame, _ in client.writes] == [
        "aa08c5373c14a0",
        "aa08c528411905",
    ]


async def test_definite_rejection_leaves_a_different_submission_marker(rig):
    bed, _, client = rig(app.Layout.THREE)
    await bed.start_notify()
    client.report(_body() + _waist(right=160))
    link = bed._link
    assert link is not None
    later_marker = (0, 55)

    def fail_after_marker_replaced(_frame):
        assert link.pending_firmness == later_marker
        assert link.pending_firmness is not later_marker
        link.pending_firmness = later_marker
        _reject_write_from_bluez("Write not permitted")

    client.on_write = fail_after_marker_replaced
    with pytest.raises(BleakGATTProtocolError):
        await bed.set_firmness(0, 55)
    assert link.pending_firmness is later_marker


@pytest.mark.parametrize("error_type", [TimeoutError, ConnectionError])
async def test_ambiguous_firmness_failure_keeps_coupled_writes_blocked(rig, error_type):
    bed, _, client = rig(app.Layout.THREE)
    await bed.start_notify()
    client.report(_body() + _waist(right=160))

    def fail(_frame):
        raise error_type("delivery unknown")

    client.on_write = fail
    with pytest.raises(error_type, match="delivery unknown"):
        await bed.set_firmness(0, 55)
    client.on_write = None
    client.report(_body() + _waist(right=160))
    with pytest.raises(ServiceValidationError, match="up-to-date feedback"):
        await bed.set_traction(1, start=False)
    assert len(client.writes) == 1


async def test_registered_alarm_inflation_and_clock_route_to_the_live_receiver(
    hass,
    rig,
    monkeypatch,
):
    bed, _, client = rig()
    await bed.start_notify()
    await async_register_services(hass)
    receiver = MagicMock(spec=AdjustableBedCoordinator)
    receiver.bed_type = BED_TYPE_SHUS
    receiver.capability_controller = receiver.controller = bed
    receiver.stop_epoch = 0

    async def execute(command, **kwargs):
        await command(bed)

    receiver.async_execute_controller_command = AsyncMock(side_effect=execute)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_args, **_kwargs: ([(receiver, SIDE_BOTH)], []),
    )

    async def call(service, **data):
        await hass.services.async_call(
            DOMAIN, service, {"device_id": "receiver", **data}, blocking=True
        )

    with pytest.raises(ServiceValidationError, match="at least one weekday"):
        await call("set_alarm", enabled=True, time="06:30:00")
    with pytest.raises(ServiceValidationError, match="at least one weekday"):
        await call("shus_set_inflation", enabled=True, hour=8, minute=15)
    assert client.writes == []

    await call("sync_clock")
    await call("set_alarm", enabled=True, time="06:30:00", weekdays=["monday"])
    await call("shus_set_inflation", enabled=True, hour=8, minute=15, weekdays=["monday"])
    assert [frame[2] for frame, _ in client.writes] == [0xC3, 0xD1, 0xC8]


async def test_global_stop_refuses_shus_without_connecting(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ADDRESS: _ADDR, CONF_BED_TYPE: BED_TYPE_SHUS},
    )
    bed = AdjustableBedCoordinator(hass, entry)
    bed.async_ensure_connected = AsyncMock()
    with pytest.raises(ServiceValidationError, match="selected SHUS lift layout"):
        await bed.async_stop_command()
    bed.async_ensure_connected.assert_not_awaited()


@pytest.mark.parametrize("layout", list(app.Layout))
async def test_sensors_show_the_reports_on_every_layout(
    hass,
    monkeypatch,
    layout,
    mock_coordinator_connected,
    mock_async_ble_device_from_address,
    mock_bleak_client,
    enable_custom_integrations,
):
    from homeassistant.helpers import entity_registry as er

    monkeypatch.setattr(app, "CLOCK_DELAY", 100)
    monkeypatch.setattr(app, "HEARTBEAT_START", 100)
    writer, notifier = MagicMock(), MagicMock()
    writer.uuid, writer.handle, writer.properties = (
        codec.WRITE_UUID, 12, ["write", "write-without-response"]
    )
    notifier.uuid, notifier.handle, notifier.properties = codec.NOTIFY_UUID, 31, ["notify"]
    services = [
        SimpleNamespace(uuid=f"0000ff{index}0-0000-1000-8000-00805f9b34fb", characteristics=[item])
        for index, item in enumerate((writer, notifier))
    ]
    mock_bleak_client.services.__iter__ = lambda _: iter(services)
    mock_bleak_client.services.__len__ = lambda _: len(services)
    mock_bleak_client.write_gatt_char.side_effect = None
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=5,
        minor_version=3,
        data={
            CONF_ADDRESS: _ADDR,
            "name": "SHUS",
            CONF_BED_TYPE: BED_TYPE_SHUS,
            CONF_PRODUCT_TYPE: layout,
            CONF_SHUS_LIFT_LAYOUT: app.LiftLayout.NONE,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.async_ensure_connected()
    report = mock_bleak_client.start_notify.await_args.args[1]
    registry = er.async_get(hass)

    def value(key):
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{_ADDR}_{key}")
        assert entity_id is not None, key
        return hass.states.get(entity_id).state

    sectional = layout is not app.Layout.HEAT
    # The app's 31/01 vector with left rates 62 and 14, and a right 31/03 report.
    report(notifier, bytearray.fromhex("bb 12 31 01 03 14 1e 19 23 13 1d 00 3e 0e 00 00 00 ff"))
    report(notifier, bytearray.fromhex("bb 13 31 03 00 00 00 00 00 48 10 00 00 00 00 00 00 00 ff"))
    report(notifier, bytearray(_waist()))
    await hass.async_block_till_done()
    assert [value(key) for key in (*runtime.HEART, *runtime.BREATH)] == ["62", "72", "14", "16"]
    for key in runtime.CURRENT_BODY:
        assert (registry.async_get_entity_id("sensor", DOMAIN, f"{_ADDR}_{key}") is not None) == sectional
    if sectional:
        assert [value(key) for key in runtime.CURRENT_BODY] == ["19", "29"]
    for key in runtime.CURRENT_WAIST:
        found = registry.async_get_entity_id("sensor", DOMAIN, f"{_ADDR}_{key}")
        assert (found is not None) == (layout is app.Layout.TWO)
        if found is not None:
            assert hass.states.get(found).state == "13"
    # A zero rate is no reading, and a disconnect clears the readings.
    report(notifier, bytearray.fromhex("bb 12 31 01 03 14 1e 19 23 13 1d 00 00 00 00 00 00 ff"))
    await hass.async_block_till_done()
    assert value(runtime.HEART[0]) == "unknown"
    coordinator.controller.on_disconnect()
    await hass.async_block_till_done()
    assert value(runtime.BREATH[1]) == "unknown"
    if sectional:
        assert value(runtime.CURRENT_BODY[0]) == "unknown"
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
