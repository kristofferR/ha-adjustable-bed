"""meise.motion literals, manual setup, and original-link cleanup."""

from __future__ import annotations

import asyncio
import csv
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.meise_motion import controller as runtime
from custom_components.adjustable_bed.beds.meise_motion import history
from custom_components.adjustable_bed.binary_sensor import AdjustableBedControllerStateBinarySensor
from custom_components.adjustable_bed.codec import mline as wire
from custom_components.adjustable_bed.const import (
    BED_TYPE_MEISE_MOTION,
    CONF_BED_TYPE,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PAIR_ID,
    CONF_PRODUCT_TYPE,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.entity_sweep import async_sweep_after_setup
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.paired_devices import async_register_children
from custom_components.adjustable_bed.profiles import meise_motion as app
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from tests.hold_lease_wire import virtual_clock
from tests.test_mline import frames, gatt

VECTORS = Path(__file__).parent / "fixtures" / "meise_motion_vectors.tsv"
PRESETS = {
    "flat": "flat",
    "anti_snore_recall": "anti_snore",
    "zg_recall": "zero_g",
    "m1_recall": "memory_1",
    "m2_recall": "memory_2",
    "tv_recall": "tv",
}
MASSAGE = {
    "massage_start": "massageAll",
    "massage_stop": "massageStopAll",
    "massage_wave": "waveAdd",
    "massage_strength": "meanwhileStrengthAdd",
    "massage_timer": "timerSwitch",
}
AUXILIARY = {
    "state_query": "checkState",
    "history_new": "gainNewHistoricalData",
    "history_confirm": "confirmGainHistoryData",
    "history_all": "gainAllHistoricalData",
}
AXES = {"head": "back", "foot": "legs", "motor3": "neck", "motor4": "lumbar", "lift": "bed_height"}

with VECTORS.open() as source:
    COMMANDS = [
        pytest.param(row["action"], row["format"], row["final_hex"], id=f"{row['action']}-{row['format']}")
        for row in csv.DictReader(source, delimiter="\t")
    ]


@pytest.mark.parametrize(("action", "format_key", "expected"), COMMANDS)
def test_app_command_vectors(action: str, format_key: str, expected: str) -> None:
    variant: wire.Protocol = "okin" if format_key.startswith("okin") else "sleep"
    movement, _, direction = action.rpartition("_")
    if action.startswith("six_"):
        _, group, axis = movement.split("_")
        variant = "sleep" if group == "sleep" else "okin"
        actual = app.Profile(app.LAYOUTS["six"], variant).motor(cast(app.Axis, axis), direction == "up")
    elif movement in AXES:
        actual = app.Profile(app.LAYOUTS["four"], variant).motor(
            cast(app.Axis, AXES[movement]), direction == "up"
        )
    elif action in PRESETS:
        actual = app.Profile(app.LAYOUTS["lift"], variant).preset(PRESETS[action])
    elif action in MASSAGE:
        actual = wire.control(MASSAGE[action], variant)
    elif action in AUXILIARY:
        actual = wire.AUXILIARY[AUXILIARY[action]]
    elif action == "alarm_query":
        actual = app.Profile(app.LAYOUTS["six"], variant).alarm_query
    elif action == "alarm_clear":
        actual = app.Profile(app.LAYOUTS["six"], variant).alarm_clear
    else:
        actual = wire.control("light" if action == "light" else "stopCommand", variant)
    assert actual.hex() == expected


@pytest.mark.parametrize(
    ("variant", "expected"),
    (
        ("okin", "e780017e0b06132a23a8 e780017e0b06132a23a8"),
        ("smartsainuo", "070426120600194235 00b0 00b0"),
        ("smart", "07041a0b0607132a23 00b0 00b0"),
        ("sleep", "07047e0b0606132a23 00b0 00b0"),
    ),
)
async def test_clock_calls_after_subscribe(bed, monkeypatch, variant, expected):
    c, _, client = bed
    c.profile = app.Profile(app.LAYOUTS["four"], variant)
    monkeypatch.setattr(runtime.dt_util, "now", lambda: datetime(2026, 12, 6, 19, 42, 35))
    await c.async_discover_capabilities()
    await c.async_on_connect(SimpleNamespace(async_start_notify=c.start_notify))
    with virtual_clock():
        await c.async_after_connect(MagicMock())
    assert frames(client) == [bytes.fromhex(payload) for payload in expected.split()]
    assert all(call.kwargs == {"response": False} for call in client.write_gatt_char.call_args_list)
    assert client.read_gatt_char.await_count == (2 if variant == "sleep" else 0)


@pytest.fixture
def bed():
    client = MagicMock(is_connected=True, services=gatt())
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.read_gatt_char = AsyncMock(side_effect=[b"1.1", b"SENSOR_VOICE"])
    co = MagicMock(client=client, cancel_command=asyncio.Event(), motor_pulse_count=1)
    co.entry.data = {CONF_HAS_LIGHT: True, CONF_HAS_MASSAGE: True}
    co.controller_state = ControllerState()
    co.handle_controller_state_updates.side_effect = lambda *updates: co.controller_state.update(
        (item.key, item.value) for item in updates
    )
    return runtime.MeiseMotionController(co, app.Profile(app.LAYOUTS["four"], "sleep")), co, client


@pytest.fixture
async def connected_bed(hass, bed, monkeypatch):
    _, _, client = bed
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="meise.motion",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:14:82",
            CONF_BED_TYPE: BED_TYPE_MEISE_MOTION,
            CONF_PRODUCT_TYPE: "four",
            "connection_mode": "always",
        },
    )
    entry.add_to_hass(hass)
    co = AdjustableBedCoordinator(hass, entry)
    c = runtime.MeiseMotionController(co, app.Profile(app.LAYOUTS["four"], "sleep"))
    co._client, co._controller = client, c
    await c.async_discover_capabilities()
    await c.start_notify()
    monkeypatch.setattr(co, "async_ensure_connected", AsyncMock(return_value=True))
    await async_register_services(hass)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *args, **kwargs: ([(co, "both")], []),
    )
    try:
        yield c, co, client
    finally:
        await co.async_shutdown()


async def test_manual_flow_explicit_layout_and_live_classifier(hass, bed):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    _, co, client = bed
    co.hass = hass
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._manual_data = {CONF_ADDRESS: "AA:BB:CC:DD:EE:FF", CONF_BED_TYPE: BED_TYPE_MEISE_MOTION}
    with patch.object(flow, "_async_finish_family_route", new=AsyncMock()):
        await flow.async_step_profile_questions({
            CONF_PRODUCT_TYPE: "six", CONF_HAS_LIGHT: True, CONF_HAS_MASSAGE: True,
        })
    co.entry.data = flow._manual_data
    assert co.entry.data[CONF_PRODUCT_TYPE] == "six"
    assert co.entry.data[CONF_MOTOR_COUNT] == 4
    choices = {option["value"]: option["label"] for option in get_bed_type_options()}
    assert choices[BED_TYPE_MEISE_MOTION] == "meise.motion app"
    c = await create_controller(
        co, BED_TYPE_MEISE_MOTION, None, client,
        device_name="Sleep SmartBed", manufacturer_data={89: bytes.fromhex("0000000005")},
    )
    assert isinstance(c, runtime.MeiseMotionController)
    assert c.profile.protocol == "smartsainuo"
    assert c.profile.layout is app.LAYOUTS["six"]
    assert tuple(spec.key for spec in c.motor_control_specs) == app.LAYOUTS["six"].axes
    assert c.held_control_options[-4:] == ("flat", "zero_g", "memory_1", "tv")
    assert c.supports_memory_programming and c.supports_preset_tv
    assert c.alarm_capability.wake_actions == ("memory_1",)
    assert not c.supports_lights
    assert not c.supports_single_address_pairing


async def test_exact_live_roles_and_no_writes_until_subscribed(bed):
    c, _, client = bed
    latest = client.services[1].characteristics[0]
    latest.properties = ["write"]
    with pytest.raises(BedNotConnectedError):
        await c.async_discover_capabilities()
    latest.properties = ["write-without-response"]
    latest_rx = client.services[2].characteristics[0]
    latest_rx.properties = ["indicate"]
    duplicate = SimpleNamespace(uuid=latest.uuid, properties=["write"], handle=12345)
    client.services[1].characteristics.append(duplicate)
    await c.async_discover_capabilities()
    with pytest.raises(BedNotConnectedError):
        await c.lights_toggle()
    client.start_notify.side_effect = BleakError("subscribe failed")
    with pytest.raises(BleakError):
        await c.start_notify()
    assert frames(client) == []
    client.start_notify.side_effect = None
    await c.start_notify()
    assert client.start_notify.call_args.args[0] is latest_rx
    await c.lights_toggle()
    assert client.write_gatt_char.call_args.args[0] is latest
    assert frames(client) == [bytes.fromhex("05020002000000")]
    assert not next(spec for spec in c.controller_button_specs if spec.key == "meise_motion_light").combine_sides


@pytest.mark.parametrize(
    ("variant", "press", "release", "release_time"),
    (
        ("sleep", "05020000000100", "05020000000000", .55),
        ("okin", "e6fe16010000000004", "e6fe16000000000005", .75),
    ),
)
async def test_head_hold_refresh_and_stop_on_cancel(bed, variant, press, release, release_time):
    c, _, client = bed
    c.profile = app.Profile(app.LAYOUTS["four"], variant)
    await c.async_discover_capabilities()
    await c.start_notify()
    times = []
    client.write_gatt_char.side_effect = lambda *args, **kwargs: times.append(
        asyncio.get_running_loop().time()
    )
    with virtual_clock():
        task = asyncio.create_task(c.hold_control("back_up", 3000))
        await asyncio.sleep(.45)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert [data.hex() for data in frames(client)] == [press, press, press, release]
    assert [t - times[0] for t in times] == pytest.approx([0, .2, .4, release_time])


async def test_delayed_stop_cannot_move_to_reopened_session_on_the_same_client(bed):
    c, _, client = bed
    await c.async_discover_capabilities()
    await c.start_notify()
    with virtual_clock():
        task = asyncio.create_task(c.hold_control("flat", 50))
        await asyncio.sleep(.075)
        await c.stop_notify()
        await c.start_notify()
        await task
    assert frames(client) == [bytes.fromhex("05020800000000")]


@pytest.mark.parametrize("replace_after_admission", (False, True))
async def test_public_stop_is_bound_to_the_admitted_link(hass, connected_bed, replace_after_admission):
    _, co, client = connected_bed
    replacement = MagicMock(is_connected=True, write_gatt_char=AsyncMock(), disconnect=AsyncMock())
    writing, finish_write, admitted = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def write(_char, data, *, response):
        if data != bytes.fromhex("05020000000000"):
            writing.set()
            await finish_write.wait()

    def admit(*args, **kwargs):
        result = admit_stop(*args, **kwargs)
        admitted.set()
        return result

    client.write_gatt_char.side_effect = write
    admit_stop = co.admit_stop_command
    with virtual_clock(), patch.object(co, "admit_stop_command", side_effect=admit):
        move = asyncio.create_task(co.async_execute_controller_command(
            lambda controller: controller.move_back_up(), resource="motor:back",
        ))
        await writing.wait()
        stop = asyncio.create_task(hass.services.async_call(
            DOMAIN, "stop_all", {"device_id": "bed"}, blocking=True,
        ))
        await admitted.wait()
        if replace_after_admission:
            co._client = replacement
            co._position_connection_generation += 1
        finish_write.set()
        _, result = await asyncio.gather(move, stop, return_exceptions=True)

    if replace_after_admission:
        assert isinstance(result, BedNotConnectedError)
        assert [data.hex() for data in frames(client)] == ["05020000000100"]
    else:
        assert result is None
        assert [data.hex() for data in frames(client)] == ["05020000000100", "05020000000000"]
    assert co.async_ensure_connected.await_count == 1
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("paired", (False, True))
@pytest.mark.parametrize("during_delay", (False, True))
async def test_public_stop_rejects_reopened_subscription(
    hass, connected_bed, monkeypatch, paired, during_delay,
):
    c, co, client = connected_bed
    admitted = asyncio.Event()
    delaying = asyncio.Event()
    admit_stop = co.admit_stop_command
    release = c._release
    expected_error = BedNotConnectedError
    if paired:
        entry = MockConfigEntry(domain=DOMAIN, data={CONF_PAIR_ID: "meise-motion-pair"})
        entry.add_to_hass(hass)
        pair = PairedBedCoordinator(hass, entry, {"left": co}, connection_mode="concurrent")
        monkeypatch.setattr(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            lambda *args, **kwargs: ([(pair, "left")], []),
        )
        expected_error = PairedSideError

    def admit(*args, **kwargs):
        result = admit_stop(*args, **kwargs)
        admitted.set()
        return result

    async def wait_to_release(*args, **kwargs):
        delaying.set()
        await release(*args, **kwargs)

    async def reopen():
        await c.stop_notify()
        await c.start_notify()

    with (
        virtual_clock(),
        patch.object(co, "admit_stop_command", side_effect=admit),
        patch.object(c, "_release", side_effect=wait_to_release),
    ):
        def start_stop():
            return asyncio.create_task(hass.services.async_call(
                DOMAIN, "stop_all", {"device_id": "bed"}, blocking=True,
            ))

        if during_delay:
            stop = start_stop()
            await delaying.wait()
            await reopen()
        else:
            async with co._command_lock:
                stop = start_stop()
                await admitted.wait()
                await reopen()
        with pytest.raises(expected_error):
            await stop
    client.write_gatt_char.assert_not_awaited()


async def test_public_stop_on_new_session_does_not_consume_old_release(hass, connected_bed):
    c, co, client = connected_bed
    released = asyncio.Event()

    async def complete_hold(_controller):
        await c.hold_control("flat", 50)
        released.set()
        await asyncio.Future()

    with virtual_clock():
        move = asyncio.create_task(co.async_execute_controller_command(complete_hold))
        await released.wait()
        await c.stop_notify()
        await c.start_notify()
        await hass.services.async_call(DOMAIN, "stop_all", {"device_id": "bed"}, blocking=True)
        await move
    assert [data.hex() for data in frames(client)] == [
        "05020800000000", "05020000000000",
        "05020000000100", "05020000000100", "05020000000000",
    ]


@pytest.mark.parametrize(("duration", "actual"), ((10, 10), (60, 30)))
async def test_goto_preset_honors_finite_duration_up_to_shared_ceiling(hass, connected_bed, duration, actual):
    _, _, client = connected_bed
    times = []
    client.write_gatt_char.side_effect = lambda *args, **kwargs: times.append(
        asyncio.get_running_loop().time()
    )
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN, "goto_preset", {"device_id": "bed", "preset": 1, "duration": duration}, blocking=True,
        )
    ticks = [index * 0.3 for index in range((actual * 10 + 2) // 3)]
    assert [time - times[0] for time in times] == pytest.approx([*ticks, actual + 0.1])
    assert [data.hex() for data in frames(client)] == ["05020001000000"] * len(ticks) + ["05020000000000"]


async def test_six_save_uses_raw_words_and_alarm_uses_checked_field_order(bed):
    c, _, client = bed
    c.profile = app.Profile(app.LAYOUTS["six"], "okin")
    await c.async_discover_capabilities()
    await c.start_notify()
    with virtual_clock():
        await c.program_memory(1)
        await c.save_position("tv")
        await c.save_position("zero_g")
        with pytest.raises(ServiceValidationError):
            await c.program_memory(2)
        await c.configure_alarm(AlarmRequest(
            enabled=True, hour=7, minute=42, weekdays=(0, 1), wake_action="memory_1",
            reference_time=datetime(2026, 12, 4, 23, 0, tzinfo=ZoneInfo("Europe/Oslo")),
        ))
    assert [row.hex() for row in frames(client)] == [
        "05020000000300", "05020005000000",
        "05020000000300", "05020004400000",
        "05020000000300", "05020004100000",
        "ed8003072a86110000000000000000c7", "e180039b",
    ]


async def test_receive_offsets_and_session_fenced_fragment(bed):
    c, co, client = bed
    await c.async_discover_capabilities()
    await c.start_notify()
    sender, callback = client.start_notify.call_args.args
    callback(sender, bytes.fromhex("a50b000000000000000000000000000104000002"))
    await c._read_privacy_layout(c._live())
    assert co.controller_state[runtime.PRIVACY] is True
    assert co.controller_state[runtime.ANTI_SNORE] is True
    callback(sender, bytes.fromhex("edfe16") + bytes(17))
    callback(sender, bytes.fromhex("a50c0e008605072a0001"))
    assert co.controller_state[runtime.ALARM_TIME] is None
    callback(sender, bytes.fromhex("ed8003072a86110000000000000000c7"))
    assert co.controller_state[runtime.ALARM_TIME] is None
    await c.stop_notify()
    await c.start_notify()
    callback(sender, bytes.fromhex("a50c0e008605072a0001"))
    assert co.controller_state[runtime.ALARM_TIME] is None
    sender, callback = client.start_notify.call_args.args
    callback(sender, bytes.fromhex("a50c0e008605072a0001"))
    assert co.controller_state[runtime.ALARM_TIME] == "07:42"


def sleep_settings_reply(*, level=3, anti_snore=True, privacy=False, legacy_privacy=False):
    packet = bytearray.fromhex("a50b") + bytearray(18)
    packet[15] = anti_snore
    packet[16] = level
    packet[18] = int(legacy_privacy)
    packet[19] = 2 if privacy else 0
    return packet


async def test_startup_hydrates_sleep_settings_from_notifications(connected_bed):
    c, co, client = connected_bed
    sender, notify = client.start_notify.call_args.args

    def write(_char, data, *, response):
        if data == b"\x00\xb0":
            notify(sender, sleep_settings_reply(privacy=True))
            assert co.controller_state[runtime.PRIVACY] is None

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await c.async_after_connect(MagicMock())
    assert co.controller_state[runtime.PRIVACY] is True
    assert co.controller_state[runtime.ANTI_SNORE] is True
    spec = next(spec for spec in c.controller_state_sensor_specs if spec.state_key == runtime.ANTI_SNORE_LEVEL)
    level_entity = AdjustableBedControllerStateSensor(co, spec)
    assert level_entity.native_value == "Medium"
    for value, label in ((1, "Low"), (6, "High"), (4, "Low")):
        notify(sender, sleep_settings_reply(level=value))
        assert level_entity.native_value == label
    notify(sender, sleep_settings_reply(anti_snore=False, level=6))
    assert co.controller_state[runtime.ANTI_SNORE] is False
    assert level_entity.native_value == "Low"


async def test_live_sleep_entities_clear_on_privacy_and_disconnect(connected_bed):
    c, co, client = connected_bed
    await c._read_privacy_layout(c._live())
    sender, notify = client.start_notify.call_args.args
    numbers = {
        spec.state_key: AdjustableBedControllerStateSensor(co, spec)
        for spec in c.controller_state_sensor_specs
    }
    flags = {
        spec.state_key: AdjustableBedControllerStateBinarySensor(co, spec)
        for spec in c.controller_state_binary_sensor_specs
    }
    privacy = AdjustableBedControllerSwitch(
        co, next(spec for spec in c.controller_switch_specs if spec.state_key == runtime.PRIVACY),
    )
    heart, breath = numbers[runtime.HEART_RATE], numbers[runtime.BREATHING_RATE]
    presence, movement = flags[runtime.PRESENCE], flags[runtime.MOVEMENT]

    def sample(heart_rate, breathing_rate, state):
        notify(sender, b"\xa6\x10\x03" + bytes((heart_rate, breathing_rate, state)))

    def readings():
        return heart.native_value, breath.native_value, presence.is_on, movement.is_on

    with virtual_clock():
        sample(72, 16, 6)
        assert readings() == (72, 16, True, True)
        await asyncio.sleep(0.5)
        sample(61, 12, 4)
        assert readings() == (72, 16, True, True)
        await asyncio.sleep(0.001)
        sample(61, 12, 4)
        assert readings() == (None, None, False, False)
        for state in (3, 5) * 12:
            await asyncio.sleep(0.501)
            sample(69, 14, state)
        assert readings() == (69, 14, True, False)
        assert movement.extra_state_attributes[runtime.MOVEMENT_SAMPLES] == (False,) * 24
        await privacy.async_turn_on()
        assert privacy.is_on is True
        assert readings() == (None, None, None, None)
        assert movement.extra_state_attributes[runtime.MOVEMENT_SAMPLES] is None
        await asyncio.sleep(1)
        sample(74, 15, 6)
        assert readings() == (None, None, None, None)
        await privacy.async_turn_off()
        sample(74, 15, 6)
        assert readings() == (74, 15, True, True)
        assert movement.extra_state_attributes[runtime.MOVEMENT_SAMPLES] == (True,)
        notify(sender, sleep_settings_reply(privacy=True))
        assert readings() == (None, None, None, None)
        notify(sender, sleep_settings_reply())
        await asyncio.sleep(0.501)
        sample(74, 15, 6)
        assert readings() == (74, 15, True, True)
        client.is_connected = False
        co._on_disconnect(client)
        sample(74, 15, 6)
        assert readings() == (None, None, None, None)
        assert movement.extra_state_attributes.get(runtime.MOVEMENT_SAMPLES) is None


async def test_other_routes_do_not_publish_live_sleep(bed):
    c, co, client = bed
    c.profile = app.Profile(app.LAYOUTS["four"], "smart")
    await c.async_discover_capabilities()
    await c.start_notify()
    sender, notify = client.start_notify.call_args.args
    notify(sender, bytes.fromhex("a61003481006"))
    assert runtime.HEART_RATE not in co.controller_state
    assert runtime.PRESENCE not in co.controller_state
    assert all(spec.state_key != runtime.HEART_RATE for spec in c.controller_state_sensor_specs)
    assert all(spec.state_key != runtime.PRESENCE for spec in c.controller_state_binary_sensor_specs)


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_sleep_entities_appear_when_an_initially_offline_pair_side_connects(
    hass, connected_bed, mock_establish_connection, mock_async_ble_device_from_address,
):
    _, left, client = connected_bed
    right_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Right",
        data={**left.entry.data, CONF_ADDRESS: "AA:BB:CC:DD:14:83"},
    )
    right_entry.add_to_hass(hass)
    right = AdjustableBedCoordinator(hass, right_entry)
    device = mock_async_ble_device_from_address.return_value
    device.address = right.address
    device.name = "SLEEP"
    right_client = MagicMock(
        is_connected=True, services=gatt(), write_gatt_char=AsyncMock(), start_notify=AsyncMock(),
        stop_notify=AsyncMock(), read_gatt_char=AsyncMock(side_effect=[b"1.1", b"SENSOR_VOICE"]),
    )
    right_client.disconnect = AsyncMock(side_effect=lambda: setattr(right_client, "is_connected", False))
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = right_client
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_PAIR_ID: "meise-motion-pair"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    pair = PairedBedCoordinator(hass, entry, {"left": left, "right": right}, connection_mode="concurrent")
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = pair
    dr.async_get(hass).async_get_or_create_from_info(
        config_entry_id=entry.entry_id, device_info=pair.device_info,
    )
    async_register_children(hass, pair)
    hass.config.components.add(DOMAIN)
    platforms = (Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH)
    await hass.config_entries.async_forward_entry_setups(entry, platforms)
    await hass.async_block_till_done()
    async_sweep_after_setup(hass, entry, platforms)

    registry = er.async_get(hass)
    entities = (
        ("sensor", str(runtime.HEART_RATE)),
        ("sensor", str(runtime.BREATHING_RATE)),
        ("binary_sensor", str(runtime.PRESENCE)),
        ("binary_sensor", str(runtime.MOVEMENT)),
        ("switch", f"controller_switch_{runtime.PRIVACY}"),
    )

    def entity_ids(coordinator):
        return tuple(
            registry.async_get_entity_id(domain, DOMAIN, coordinator.entity_unique_id(key))
            for domain, key in entities
        )

    try:
        assert right.capability_controller is None
        left_ids = entity_ids(left)
        assert all(left_ids)
        assert not any(entity_ids(right))
        with virtual_clock():
            assert await right.async_connect()
        await hass.async_block_till_done()
        ids = entity_ids(right)
        assert all(ids)
        assert entity_ids(left) == left_ids
        assert not client.write_gatt_char.called
        sender, notify = right_client.start_notify.call_args.args
        notify(sender, bytes.fromhex("a61003481006"))
        await hass.async_block_till_done()
        assert [hass.states.get(entity_id).state for entity_id in ids[:4]] == ["72", "16", "on", "on"]
        await right.async_disconnect()
        await hass.async_block_till_done()
        assert entity_ids(right) == ids
    finally:
        await hass.config_entries.async_unload_platforms(entry, platforms)
        await right.async_shutdown()


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
@pytest.mark.parametrize(
    ("device_info", "legacy_on", "newer_on", "privacy_on"),
    (
        ((b"1.1", b"SENSOR_VOICE"), False, True, True),
        pytest.param((b"1.1", b"SENSOR_VOICE\x00"), False, True, True, id="padded-protocol"),
        pytest.param((b"1.1\x00", b"SENSOR_VOICE"), False, True, True, id="padded-firmware"),
        ((b"1.0", b"SENSOR_VOICE"), True, False, True),
        ((b"1.0", b"SENSOR_VOICE"), False, True, False),
        ((b"1.1", b"SENSOR_VOICE"), False, False, False),
        ((b"1.1", b""), False, True, None),
    ),
)
async def test_pending_privacy_during_reconnect_gates_registered_sensor(
    hass, connected_bed, mock_establish_connection, mock_async_ble_device_from_address,
    device_info, legacy_on, newer_on, privacy_on,
):
    _, co, client = connected_bed
    hass.config.components.add(DOMAIN)
    co.entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[co.entry.entry_id] = co
    await hass.config_entries.async_forward_entry_setups(co.entry, (Platform.SENSOR,))
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, co.entity_unique_id(str(runtime.HEART_RATE)),
    )
    assert entity_id
    device = mock_async_ble_device_from_address.return_value
    device.address, device.name = co.address, "SLEEP"
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    pending_on = legacy_on or newer_on
    metadata_started, finish_metadata = asyncio.Event(), asyncio.Event()
    delivered_startup = False

    def sample(packet="a61003481006"):
        sender, notify = client.start_notify.call_args.args
        notify(sender, bytes.fromhex(packet))

    def write(_char, data, *, response):
        nonlocal delivered_startup
        if data == b"\x00\xb0" and not delivered_startup:
            delivered_startup = True
            sender, notify = client.start_notify.call_args.args
            notify(sender, sleep_settings_reply(privacy=newer_on, legacy_privacy=legacy_on))
            # Anti-snore data may arrive without either privacy byte.
            notify(sender, sleep_settings_reply()[:17])
            sample()

    async def read(characteristic):
        metadata_started.set()
        await finish_metadata.wait()
        return device_info[0] if characteristic.uuid == wire.FIRMWARE else device_info[1]

    try:
        sample()
        assert hass.states.get(entity_id).state == "72"
        await co.async_disconnect()
        assert hass.states.get(entity_id).state == "unknown"
        client.is_connected = True
        client.write_gatt_char.side_effect = write
        client.read_gatt_char.side_effect = read
        with virtual_clock():
            reconnect = asyncio.create_task(co.async_connect())
            waiting = asyncio.create_task(metadata_started.wait())
            try:
                await asyncio.wait((reconnect, waiting), return_when=asyncio.FIRST_COMPLETED)
                assert metadata_started.is_set(), reconnect.result()
                assert hass.states.get(entity_id).state == ("unknown" if pending_on else "72")
            finally:
                finish_metadata.set()
                waiting.cancel()
                await asyncio.gather(waiting, return_exceptions=True)
                assert await reconnect
            assert hass.states.get(entity_id).state == ("unknown" if pending_on else "72")
            await asyncio.sleep(0.501)
            sample("a610034b1006")
            assert hass.states.get(entity_id).state == ("75" if privacy_on is False else "unknown")
            assert co.controller_state[runtime.PRIVACY] is privacy_on
    finally:
        await hass.config_entries.async_unload_platforms(co.entry, (Platform.SENSOR,))


async def test_history_reads_full_rows_with_elapsed_cutoff_and_never_confirms(bed, monkeypatch):
    c, _, client = bed
    await c.async_discover_capabilities()
    await c.start_notify()
    sender, callback = client.start_notify.call_args.args
    zone = ZoneInfo("America/New_York")
    monkeypatch.setattr(history.dt_util, "now", lambda: datetime(2026, 3, 8, 12, tzinfo=zone))
    row = bytes((0xA6, 0x31, 0, 73, 14, 3, 1, 125, 2, 8, 11, 30))
    with virtual_clock():
        request = asyncio.create_task(c.read_history(all_records=True))
        await asyncio.sleep(.15)
        callback(sender, row + b"\xde\xad")
        result = await request
    assert result == {
        "received": True,
        "records": [{
            "time": "2025-03-08T11:30:00-05:00",
            "heart": 73, "breath": 14, "state": 3, "sleep_state": 1,
        }],
        "reports": [],
    }
    assert [data.hex() for data in frames(client)] == ["01b101", "01b101"]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(("position", "frame"), [("head", "040b020101"), ("elevation", "040b020102")])
async def test_confirmed_anti_snore_demo_uses_the_existing_stop(hass, connected_bed, position, frame):
    _, co, client = connected_bed
    hass.config.components.add(DOMAIN)
    co.entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[co.entry.entry_id] = co
    await hass.config_entries.async_forward_entry_setups(co.entry, (Platform.BUTTON,))
    await hass.async_block_till_done()

    try:
        entity_id = er.async_get(hass).async_get_entity_id(
            "button", DOMAIN, co.entity_unique_id(f"meise_motion_anti_snore_demo_{position}")
        )
        assert entity_id
        with pytest.raises(ServiceValidationError) as error:
            await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
        assert error.value.translation_key == "button_confirmation_required"
        client.write_gatt_char.assert_not_awaited()

        with virtual_clock() as clock:
            times = []
            client.write_gatt_char.side_effect = lambda *_args, **_kwargs: times.append(clock.now)
            await hass.services.async_call(
                DOMAIN, "press_confirmed", {"entity_id": entity_id, "confirmed": True}, blocking=True
            )
        assert [data.hex() for data in frames(client)] == [frame, frame, "05020000000000"]
        assert [time - times[0] for time in times] == pytest.approx([0, .3, .4])
    finally:
        await hass.config_entries.async_unload_platforms(co.entry, (Platform.BUTTON,))


async def test_cancelled_demo_skips_the_repeat_and_stops(bed):
    c, co, client = bed
    await c.async_discover_capabilities()
    await c.start_notify()
    with virtual_clock():
        demo = asyncio.create_task(c.anti_snore_demo(1))
        await asyncio.sleep(.15)
        co.cancel_command.set()
        await demo
    assert [data.hex() for data in frames(client)] == ["040b020101", "05020000000000"]


@pytest.mark.parametrize("reply", ["report", "short", "invalid", "empty", "missing"])
async def test_history_action_acknowledges_completed_replies(
    hass, connected_bed, monkeypatch, reply,
):
    _, _, client = connected_bed
    sender, callback = client.start_notify.call_args.args
    monkeypatch.setattr(
        history.dt_util, "now", lambda: datetime(2026, 3, 9, 12, tzinfo=ZoneInfo("UTC"))
    )
    status = 2 if reply == "invalid" else 3
    row = bytes((0xA6, 0x31, 0, 73, 14, status, 1, 126, 2, 8, 11, 30))
    reports_at_ack = []
    build_reports = history._reports

    def prepare_reports(rows):
        reports = build_reports(rows)
        reports_at_ack.append(len(reports))
        return reports

    monkeypatch.setattr(history, "_reports", prepare_reports)
    with virtual_clock() as clock:
        times = []

        def write(_characteristic, data, *, response):
            times.append(clock.now)
            if data == b"\x01\xb3\x01":
                assert reports_at_ack == [int(reply == "report")]
                callback(sender, row)

        client.write_gatt_char.side_effect = write
        request = asyncio.create_task(hass.services.async_call(
            DOMAIN,
            "meise_motion_sleep",
            {"device_id": "bed", "operation": "history", "acknowledge": True},
            blocking=True,
            return_response=True,
        ))
        await asyncio.sleep(.15)
        if reply == "report":
            mid = bytes((0xA6, 0x30, 0, 78, 17, 5, 2, 126, 2, 8, 11, 32))
            callback(sender, (row[:-1] + b"\x28") + row + mid)
            await asyncio.sleep(.65)
            # Duplicate 11:30, a sample at 11:35, and a separate short 11:46 group.
            callback(sender, row[:3] + b"\x55" + row[4:] + row[:-1] + b"\x23" + row[:-1] + b"\x2e")
            await asyncio.sleep(.6)
            # Even an empty A6 30 callback extends the current read.
            callback(sender, bytes.fromhex("a63000"))
        elif reply == "empty":
            callback(sender, bytes.fromhex("a63000"))
        elif reply != "missing":
            callback(sender, row)
        result = await request

    assert result["received"] == result["acknowledged"] == (reply != "missing")
    expected = ["01b102", "01b102"]
    if reply != "missing":
        expected += ["01b301", "01b301"]
        assert times[-1] - times[-2] == pytest.approx(.1)
        assert times[-2] - times[0] == pytest.approx(2.4 if reply == "report" else 1.15)
    assert len(result["records"]) == (6 if reply == "report" else 1 if reply == "short" else 0)
    if reply == "report":
        report, = result["reports"]
        assert (report["start"], report["end"]) == (
            "2026-03-08T11:30:00+00:00", "2026-03-08T11:40:00+00:00",
        )
        assert [(r["time"][14:16], r["heart"]) for r in report["records"]] == [
            ("30", 73), ("31", 75), ("32", 78), ("35", 73), ("40", 73),
        ]
        assert report["records"][1] == {
            "time": "2026-03-08T11:31:00+00:00",
            "heart": 75, "breath": 15, "state": 3, "sleep_state": 1,
        }
    else:
        assert result["reports"] == []
    assert [data.hex() for data in frames(client)] == expected


def test_history_report_uses_elapsed_gaps_at_daylight_saving_change():
    zone = ZoneInfo("America/New_York")
    row = bytes.fromhex("a63100490e03017e0208013a")
    times = [(1, 58), (3, 0), (3, 8)]
    samples = [
        history.Record(row, datetime(2026, 3, 8, hour, minute, tzinfo=zone))
        for hour, minute in times
    ]
    report, = history._reports(samples)
    assert isinstance(report, dict)
    records = report["records"]
    assert isinstance(records, list)
    expected = (
        "2026-03-08T01:58:00-05:00",
        "2026-03-08T01:59:00-05:00",
        "2026-03-08T03:00:00-04:00",
        "2026-03-08T03:08:00-04:00",
    )
    for sample, stamp in zip(records, expected, strict=True):
        assert isinstance(sample, dict) and sample["time"] == stamp


@pytest.mark.parametrize("failure", ["cancelled", "timeout", "overflow", "report", "ack_write"])
async def test_interrupted_history_reads_and_acknowledgements(
    hass, connected_bed, monkeypatch, failure,
):
    _, co, client = connected_bed
    sender, callback = client.start_notify.call_args.args
    monkeypatch.setattr(
        history.dt_util, "now", lambda: datetime(2026, 3, 9, 12, tzinfo=ZoneInfo("UTC"))
    )
    monkeypatch.setattr(history, "RECORD_LIMIT", 1)
    if failure == "timeout":
        monkeypatch.setattr(history, "TRANSFER_SECONDS", 1.0)
    if failure == "ack_write":
        client.write_gatt_char.side_effect = [None, None, BleakError("acknowledgement write failed")]
    elif failure == "report":
        def failed_to_prepare(_rows):
            raise ValueError("report preparation failed")

        monkeypatch.setattr(history, "_reports", failed_to_prepare)

    row = bytes((0xA6, 0x31, 0, 73, 14, 3, 1, 126, 2, 8, 11, 30))
    expected = ["01b102", "01b102"]
    with virtual_clock() as clock:
        request = asyncio.create_task(hass.services.async_call(
            DOMAIN,
            "meise_motion_sleep",
            {"device_id": "bed", "operation": "history", "acknowledge": True},
            blocking=True,
            return_response=True,
        ))
        await asyncio.sleep(.15)
        callback(sender, row)
        if failure == "cancelled":
            await co.async_stop_command()
            expected.append("05020000000000")
        elif failure == "timeout":
            # Simulate a delayed wake after both the transfer and idle deadlines.
            clock.advance_to(1.2)
        elif failure == "overflow":
            callback(sender, row[:-1] + bytes([row[-1] + 1]))

        if failure == "ack_write":
            with pytest.raises(BleakError, match="acknowledgement write failed"):
                await request
            expected.append("01b301")
        elif failure == "report":
            with pytest.raises(ServiceValidationError) as error:
                await request
            assert str(error.value.__cause__) == "report preparation failed"
        else:
            with pytest.raises(ServiceValidationError) as error:
                await request
            assert error.value.translation_key == f"meise_motion_history_{failure}"

    assert [data.hex() for data in frames(client)] == expected


async def test_physiological_a6_frames_are_not_forwarded_to_raw_diagnostics(bed):
    c, _, client = bed
    await c.async_discover_capabilities()
    await c.start_notify()
    forwarded: list[bytes] = []
    c.set_raw_notify_callback(lambda _uuid, data: forwarded.append(data))
    sender, callback = client.start_notify.call_args.args

    callback(sender, bytes.fromhex("a61003481006"))
    callback(sender, bytes((0xA6, 0x31, 0, 73, 14, 3, 1, 125, 2, 8, 11, 30)))
    settings_reply = bytes.fromhex("a50b0000000000000000000000000000000000")
    callback(sender, settings_reply)

    assert forwarded == [settings_reply]
