"""Stareep vectors, setup admission, and session-bound press and release."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.exc import BleakError
from homeassistant.components.climate.const import HVACMode
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_DEVICE_ID, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed import position_estimate as pe
from custom_components.adjustable_bed.beds.stareep import controller as runtime
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.button import (
    BUTTON_DESCRIPTIONS,
    AdjustableBedButton,
    ControllerActionButton,
)
from custom_components.adjustable_bed.climate import _climate_entities_for
from custom_components.adjustable_bed.codec import ff_frame
from custom_components.adjustable_bed.codec import stareep_mi as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedCommandFailedError, BedNotConnectedError
from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedOnOffLight
from custom_components.adjustable_bed.profile_id import with_profile_ids
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import stareep as app
from custom_components.adjustable_bed.profiles import stareep_106 as app106
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.services import SERVICE_STOP_ALL, async_register_services
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for
from custom_components.adjustable_bed.state_keys import (
    AUTOMATIC_LIGHT,
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    massage_active,
    massage_intensity,
)
from scripts.wire_beds.stareep import _mi_report
from tests import stareep_vectors as vectors
from tests.alarm_helpers import call_set_alarm
from tests.app_state_helpers import stored_app_state, write_app_state
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, answer_app

ADDRESS = "AA:BB:CC:DD:EE:FF"
SERVICE = "00000000-0000-0000-0000-000000000125"
WRITE = "00000000-0000-0000-0000-000000000126"
NOTIFY = "00000000-0000-0000-0000-000000000127"


@pytest.fixture(autouse=True)
def _no_owed_stops():
    """A Stop that a bed is still owed outlives its connection, and so a test."""
    runtime._OWED_STOPS.clear()
    yield
    runtime._OWED_STOPS.clear()


def _surface(controller):
    return (
        [spec.key for spec in controller.controller_button_specs],
        [spec.key for spec in controller.controller_switch_specs],
        [spec.key for spec in controller.controller_select_specs],
        [spec.key for spec in controller.controller_number_specs],
        [spec.key for spec in controller.controller_state_sensor_specs],
        controller.alarm_capability,
        controller.supports_clock_sync,
        controller.supports_lights,
        controller.light_timer_options,
        controller.supports_massage_off_control,
        controller.supports_preset_tv,
        controller.supports_preset_anti_snore,
    )


@pytest.mark.parametrize("variant", [variant for variant in app.CHOICES if variant != app.THERMAL_MODEL])
async def test_106_offers_the_110_controls(hass, variant):
    # 1.0.6 and 1.1.0 ship the same FI and MI (motor base) modules.
    _, current = await _controller(hass, variant, _client())
    _, old = await _controller(hass, variant, _client(), version_106=True)
    assert _surface(old) == _surface(current)
    assert (f"stareep_{'106_mi' if variant.startswith('mi') else 'fi'}_reading" in _surface(old)[0])


@pytest.mark.parametrize(("variant", "parts"), (
    ("fi10", (2, 3)), ("fi12", (2, 3, 4, 1)), ("fi22", (2, 3, 4, 1)),
))
async def test_fi_106_sends_its_frozen_startup_and_scene_frames(hass, monkeypatch, variant, parts):
    monkeypatch.setattr(runtime.app, "NOTIFY_SETTLE_MS", 0)
    monkeypatch.setattr(runtime.app, "FI_SCENE_STEP_MS", 0)
    client = _client()
    _, controller = await _controller(hass, variant, client, version_106=True)
    await controller.start_notify()
    startup = set(_writes(client))
    massage_query, light_query = vectors.FI_106_STARTUP
    assert {light_query, *vectors.FI_106_QUERIES} <= startup
    assert (massage_query in startup) is (variant in app.FI_SENSOR_MASSAGE_MODELS)
    client.write_gatt_char.reset_mock()
    scene = next(
        spec for spec in controller.controller_button_specs if spec.key == "stareep_fi_leg_lift_relax"
    )
    with virtual_clock():
        await scene.press_fn(controller)
    assert _writes(client)[:2] == list(vectors.FI_106_LEG_ELEVATION)
    frames = [bytes.fromhex(frame) for frame in _writes(client)]
    assert [frame[9] for frame in frames] == list(parts)
    assert [frame[10] for frame in frames] == [8, 40, 0, 0][:len(parts)]
    keys = {spec.key for spec in controller.controller_button_specs}
    assert ("stareep_fi_waist_care" in keys) is (variant == "fi22")
    assert {"stareep_fi_flexible_help_stand", "stareep_fi_edema_relief", "stareep_fi_blind_box"} <= keys
    await controller.stop_notify()


@pytest.fixture
async def fi_106_link(hass, monkeypatch):
    monkeypatch.setattr(app, "NOTIFY_SETTLE_MS", 0)
    client = _client()
    coordinator, controller = await _controller(hass, "fi22", client, version_106=True)
    await controller.start_notify()
    client.write_gatt_char.reset_mock()
    try:
        yield coordinator, controller, client
    finally:
        await controller.stop_notify()


@pytest.mark.parametrize(("control", "frame"), vectors.FI_MOTION.items())
async def test_fi_106_motion_writes(fi_106_link, control, frame):
    _, controller, client = fi_106_link
    with virtual_clock():
        await controller.hold_control(control, 300)
    assert _writes(client) == [frame, vectors.FI_OTHER["FI_STOP"]]


async def test_fi_106_preset_writes(fi_106_link):
    _, controller, client = fi_106_link
    await controller.preset_flat()
    await controller.preset_zero_g()
    await controller.preset_tv()
    await controller.preset_anti_snore()
    assert _writes(client) == [
        vectors.FI_OTHER["FI_FLAT"], vectors.FI_OTHER["FI_ZERO_G"],
        vectors.FI_106_TV, vectors.FI_106_ANTI_SNORE,
    ]


@pytest.mark.parametrize(("key", "frame"), vectors.FI_106_BUTTONS.items())
async def test_fi_106_button_writes(fi_106_link, key, frame):
    _, controller, client = fi_106_link
    button = next(spec for spec in controller.controller_button_specs if spec.key == key)
    await button.press_fn(controller)
    assert _writes(client) == [frame]


async def test_fi_106_light_level_writes(fi_106_link):
    _, controller, client = fi_106_link
    for level in range(11):
        await controller.set_light_level(level)
    assert [frame for frame in _writes(client) if frame in vectors.FI_LIGHT] == list(vectors.FI_LIGHT)


@pytest.mark.parametrize(("zone", "frames"), vectors.FI_106_MASSAGE_FORCE.items())
async def test_fi_106_massage_writes(fi_106_link, monkeypatch, zone, frames):
    monkeypatch.setattr(app, "FI_MASSAGE_REFRESH_MS", 0)
    coordinator, controller, client = fi_106_link
    coordinator.handle_controller_state_update(massage_active(zone), True)
    for level in (1, 2, 3):
        await controller.set_massage_intensity(zone, level)
    assert [frame for frame in _writes(client) if frame in frames] == list(frames)


async def test_mi_106_sends_the_shared_mi_presets(hass, monkeypatch):
    monkeypatch.setattr(runtime.app, "NOTIFY_SETTLE_MS", 0)
    monkeypatch.setattr(app106, "MI_QUERY_DELAY_MS", 0)
    for version_106 in (True, False):
        client = _client()
        _, controller = await _controller(hass, "mi30", client, version_106=version_106)
        await controller.start_notify()
        assert _writes(client) == [vectors.MI_QUERY]
        await controller.preset_tv()
        scene = next(
            spec for spec in controller.controller_button_specs
            if spec.key == "stareep_106_mi_flexible_wake_up"
        )
        await scene.press_fn(controller)
        assert _writes(client)[1:] == [
            "aa1015a61bca0d1b705cf6f5f63628d33269189729",
            "aa1015eba9c8e80de661fe1c3fce9f1688963256ad",
        ]
        await controller.stop_notify()


def test_fi_frozen_frames():
    assert {key: frame.hex() for key, frame in app.FI_MOVEMENT.items()} == vectors.FI_MOTION
    assert tuple(frame.hex() for frame in app.FI_LIGHT_LEVELS) == vectors.FI_LIGHT
    assert {name: getattr(app, name).hex() for name in vectors.FI_OTHER} == vectors.FI_OTHER
    assert app.FI_CHILD_LOCK[True].hex() == "ffffffff0500050c0cc204"
    assert app.FI_CHILD_LOCK[False].hex() == "ffffffff0500050a0cc1a4"
    assert app.fi_snore_settings("off", "low").hex() == "ffffffff01002c11000200110000004d04"
    assert tuple(frame.hex() for frame in app.FI_LIGHT_TIMERS.values()) == (
        vectors.FI_OTHER["FI_LIGHT_ON"],
        "ffffffff050000001a56cb",
        "ffffffff050000001b970b",
    )
    assert app.FI_SENSOR_LIGHT[True].hex() == vectors.FI_SENSOR_ON
    assert app.FI_SENSOR_LIGHT[False].hex() == vectors.FI_SENSOR_OFF
    assert app.FI_SENSOR_LIGHT_QUERY.hex() == vectors.FI_SENSOR_QUERY
    assert app.FI_MASSAGE_QUERY.hex() == vectors.FI_MASSAGE_QUERY
    assert (
        tuple(frame.hex() for frame in app.FI_MASSAGE_TIMERS.values()) == vectors.FI_MASSAGE_TIMERS
    )
    assert tuple(frame.hex() for frame in app.FI_MASSAGE_FREQUENCY) == vectors.FI_MASSAGE_FREQUENCY
    assert (
        tuple(tuple(frame.hex() for frame in levels) for levels in app.FI_MASSAGE_FORCE.values())
        == vectors.FI_MASSAGE_FORCE
    )


def test_mi_frozen_frames():
    assert (
        tuple(tuple(codec.motor(slot, motion).hex() for motion in codec.Motion) for slot in (0, 1))
        == vectors.MI_MOTION
    )
    assert {
        int(preset): codec.recall(preset).hex() for preset in codec.Preset
    } == vectors.MI_PRESETS
    assert codec.BASE_QUERY.hex() == vectors.MI_QUERY
    assert codec.STRETCH_RAISE.hex() == vectors.MI_STRETCH_RAISE
    assert codec.STRETCH_FLAT.hex() == vectors.MI_STRETCH_FLAT
    assert codec.STRETCH_STOP.hex() == vectors.MI_STRETCH_STOP
    assert codec.night_light(True, 73, 240).hex() == vectors.MI30_NIGHT_73_4H
    assert codec.night_light(False, 73, 240).hex() == vectors.MI30_NIGHT_OFF
    assert codec.night_light(True, 0, 15).hex() == vectors.MI30_NIGHT_STOCK_FIRST_ON
    assert codec.THERMAL_QUERY.hex() == vectors.MI70_QUERY
    assert codec.thermal_power(codec.ThermalSide.LEFT, True).hex() == vectors.MI70_LEFT_ON
    assert codec.thermal_power(codec.ThermalSide.RIGHT, False).hex() == vectors.MI70_RIGHT_OFF
    assert codec.thermal_target(codec.ThermalSide.LEFT, 16).hex() == vectors.MI70_LEFT_16
    assert codec.thermal_target(codec.ThermalSide.RIGHT, 32.9).hex() == vectors.MI70_RIGHT_32_9


def _app_gets_wrong(sent: bytes) -> bool:
    """The app's sender drops a zero byte at the start or writes checksums 0001 to 00FF wrong."""
    return not sent[3] or 0 < int.from_bytes(sent[-2:], "little") < 0x100


def test_night_light_and_temperature_frames_are_whole():
    """Only the ten settings that the app's sender shortens differ from the app."""
    for plain, wire in vectors.MI_SHORT_FORMAT:
        sent = codec.frame(bytes.fromhex(plain))
        assert (sent.hex() != wire) is _app_gets_wrong(sent)
    lights = {
        (level, name): (
            codec.night_light(True, level, minutes),
            b"\xac\x01" + bytes((level,)) + minutes.to_bytes(2, "big"),
        )
        for level in range(1, 101)
        for name, minutes in app.MI_LIGHT_TIMERS.items()
    }
    targets = {
        (side, tenths / 10): (
            codec.thermal_target(side, tenths / 10),
            bytes((0xE1, side)) + tenths.to_bytes(2, "big"),
        )
        for side in codec.ThermalSide
        for tenths in range(160, 401)
    }
    assert (len(lights), len(targets)) == (700, 482)
    for sent, record in (*lights.values(), *targets.values()):
        assert sent == _mi_report(record)
    assert {
        key: sent.hex() for key, (sent, _) in lights.items() if _app_gets_wrong(sent)
    } == {(level, name): wire for level, name, wire in vectors.MI_WHOLE_NIGHT_LIGHT}
    assert {
        key: sent.hex() for key, (sent, _) in targets.items() if _app_gets_wrong(sent)
    } == {
        (codec.ThermalSide.RIGHT, celsius): wire for celsius, wire in vectors.MI_WHOLE_RIGHT_TARGET
    }


def test_mi_stream_accepts_complete_reports_only():
    parser = codec.BaseNotifications()
    positive = bytes.fromhex(vectors.MI_BASE_PRESENT)
    for packet in (vectors.MI_BASE_SHORT, vectors.MI_OTHER_OPCODE):
        assert parser.feed(bytes.fromhex(packet)) == ()
    assert parser.feed(bytes.fromhex(vectors.MI_BASE_INVALID_TLV)) == (True,)
    assert parser.feed(b"\xff\xaa\x20\x04\x00" + positive[:13]) == ()
    assert parser.feed(
        positive[13:] + bytes.fromhex(vectors.MI_BASE_REPORT_53 + vectors.MI_BASE_ABSENT)
    ) == (True, True, False)


class _Table(list):
    @property
    def characteristics(self):
        return {char.handle: char for service in self for char in service.characteristics}

    def get_characteristic(self, handle):
        return self.characteristics.get(handle)


def _client(
    capacity=21, *, response=vectors.MI_BASE_PRESENT, query=codec.BASE_QUERY,
    fi_firmware=(0, 0, 1), fi_rate=1,
):
    writer = SimpleNamespace(
        uuid=WRITE,
        service_uuid=SERVICE,
        handle=2,
        properties=["write-without-response"],
        descriptors=[],
        max_write_without_response_size=capacity,
    )
    notify = SimpleNamespace(
        uuid=NOTIFY, service_uuid=SERVICE, handle=3, properties=["notify"], descriptors=[]
    )
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=_Table([SimpleNamespace(uuid=SERVICE, characteristics=[writer, notify])]),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
        disconnect=AsyncMock(),
    )

    async def write(char, data, *, response: bool):
        assert char is writer
        assert response is False

    async def poll(char, data, **kwargs):
        await write(char, data, **kwargs)
        if data == query and response is not None:
            _notify(client, bytes.fromhex(response))
        if data.hex() == vectors.FI_FIRMWARE_QUERY and fi_firmware is not None:
            _notify(client, b"\xff" * 4 + b"\x01\x01" + bytes(7) + bytes(fi_firmware))
        if data.hex() == vectors.FI_RATE_QUERY and fi_rate is not None:
            _notify(client, bytes.fromhex("01001d140a00") + bytes((fi_rate,)) + bytes(9))

    client.write_gatt_char.side_effect = poll
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


def _notify(client, data: bytes, *, sender=None):
    characteristic, receive = client.start_notify.await_args.args
    receive(sender or characteristic, bytearray(data))


def _writes(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


def _entry(variant):
    return {
        CONF_ADDRESS: ADDRESS,
        CONF_NAME: "Stareep",
        const.CONF_BED_TYPE: const.BED_TYPE_STAREEP,
        const.CONF_PROTOCOL_VARIANT: variant,
        const.CONF_STAREEP_RECEIVER: ADDRESS,
    }


async def _controller(hass, variant, client, *, version_106=False):
    data = _entry(variant)
    if version_106:
        data[const.CONF_STAREEP_APP_PROFILE] = app106.VERSION_106
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = await create_controller(coordinator, const.BED_TYPE_STAREEP, variant, client)
    coordinator._controller = controller
    return coordinator, controller


@pytest.mark.parametrize("mode", (const.CONNECTION_MODE_IDLE, const.CONNECTION_MODE_RELEASE))
async def test_mi_watchdog_uses_only_decoded_tlvs(hass, mode, monkeypatch):
    from unittest.mock import patch

    client = _client()
    data = {**_entry("mi20"), const.CONF_CONNECTION_MODE: mode}
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    coordinator._link_ready = True
    controller = await create_controller(coordinator, const.BED_TYPE_STAREEP, "mi20", client)
    coordinator._controller = controller
    reconnect = Mock()
    monkeypatch.setattr(coordinator, "_schedule_auto_reconnect", reconnect)

    with virtual_clock(), patch.object(hass.loop, "call_later", asyncio.get_running_loop().call_later):
        await controller.start_notify()
        coordinator._idle_deadline = hass.loop.time() + 40
        await asyncio.sleep(10)
        _notify(client, bytes.fromhex(vectors.MI_OTHER_OPCODE))
        await asyncio.sleep(11)
        client.disconnect.assert_not_awaited()
        # Both carrier kinds can contain a valid TLV but never reach its listener.
        _notify(client, bytes.fromhex("aa20050700aa3000060700"))
        await asyncio.sleep(4.1)
        client.disconnect.assert_awaited_once()
        reconnect.assert_not_called()
        await asyncio.sleep(5)
        assert reconnect.call_count == (1 if mode == const.CONNECTION_MODE_IDLE else 0)
    assert _writes(client) == [vectors.MI_QUERY]


async def test_mi_watchdog_rechecks_after_a_command(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "mi20", client)
    coordinator.entry.add_to_hass(hass)
    coordinator._link_ready = True
    with virtual_clock():
        await controller.start_notify()
        async with coordinator._command_lock:
            await asyncio.sleep(15.1)
            client.disconnect.assert_not_awaited()
            _notify(client, bytes.fromhex(vectors.MI_BASE_INVALID_TLV))
        await asyncio.sleep(0.1)
        client.disconnect.assert_not_awaited()
        await controller.stop_notify()
        await asyncio.sleep(16)
    client.disconnect.assert_not_awaited()


async def test_stareep_106_keeps_existing_app_state(hass):
    current_coordinator, current = await _controller(hass, "fi21", _client())
    old_coordinator, old = await _controller(hass, "fi21", _client(), version_106=True)

    await write_app_state(current_coordinator, {"light_timer": "8 hours"})
    await old_coordinator._async_restore_app_state(old)
    assert (await stored_app_state(old_coordinator))["light_timer"] == "10 min"
    await current_coordinator._async_restore_app_state(current)
    assert (await stored_app_state(current_coordinator))["light_timer"] == "8 hours"


async def test_mi_106_offers_stretch(hass):
    _, old = await _controller(hass, "mi20", _client(), version_106=True)
    assert "stareep_stretch" in {spec.key for spec in old.controller_button_specs}


@pytest.fixture
async def mi_stop_target(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "mi20", client)
    entry = coordinator.entry
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)}
    )
    await async_register_services(hass)

    async def stop():
        await hass.services.async_call(
            const.DOMAIN, SERVICE_STOP_ALL, {CONF_DEVICE_ID: device.id}, blocking=True
        )

    try:
        yield client, coordinator, controller, stop
    finally:
        coordinator._cancel_disconnect_timer()


@pytest.mark.parametrize(
    ("key", "preset"),
    [("preset_flat", 6), ("preset_zero_g", 3), ("stareep_cradle_sleep", 5)],
)
async def test_registered_mi_stop_after_preset(hass, mi_stop_target, key, preset):
    client, coordinator, controller, stop = mi_stop_target
    if key == "stareep_cradle_sleep":
        spec = next(spec for spec in controller.controller_button_specs if spec.key == key)
        button = ControllerActionButton(coordinator, spec)
    else:
        description = next(desc for desc in BUTTON_DESCRIPTIONS if desc.key == key)
        button = AdjustableBedButton(coordinator, description)
    button.hass = hass

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        await button.async_press()
        assert _writes(client) == [vectors.MI_PRESETS[preset]]
        assert coordinator.command_scheduler.active is None
        await stop()

    assert _writes(client) == [
        vectors.MI_PRESETS[preset],
        vectors.MI_MOTION[0][0],
        vectors.MI_MOTION[1][0],
    ]


async def test_mi_stop_goes_out_even_when_the_motor_base_reads_missing(mi_stop_target):
    client, _coordinator, controller, stop = mi_stop_target
    with virtual_clock():
        await controller.start_notify()
        await controller.preset_zero_g()
        _notify(client, bytes.fromhex(vectors.MI_BASE_ABSENT))
        client.write_gatt_char.reset_mock()
        with pytest.raises(BedNotConnectedError):
            await controller.preset_flat()
        assert not _writes(client)
        await stop()
        await controller.move_back_stop()
    back, legs = vectors.MI_MOTION[0][0], vectors.MI_MOTION[1][0]
    assert _writes(client) == [back, legs, back]


@pytest.mark.parametrize("replace_link", [False, True])
async def test_registered_mi_stop_reuses_only_current_hold_cleanup(mi_stop_target, replace_link):
    client, coordinator, controller, stop = mi_stop_target
    replacement = _client()
    started = asyncio.Event()
    back_stop, back_raise, _ = vectors.MI_MOTION[0]
    leg_stop = vectors.MI_MOTION[1][0]

    async def write(_char, data, *, response):
        if data.hex() == back_raise:
            started.set()
        elif data.hex() == back_stop and replace_link:
            coordinator._client = replacement

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        hold = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("back_up", 1000), resource="motor:back"
            )
        )
        await started.wait()
        if replace_link:
            with pytest.raises(BedNotConnectedError):
                await stop()
            await hold
            assert _writes(client) == [back_raise, back_stop]
            replacement.write_gatt_char.assert_not_awaited()
        else:
            await stop()
            await hold
            assert _writes(client) == [back_raise, back_stop, leg_stop]
            # The earlier release receipt belongs only to that STOP.
            await stop()
            assert _writes(client) == [back_raise, back_stop, leg_stop, back_stop, leg_stop]


@pytest.mark.parametrize("replace_link", [False, True])
async def test_registered_mi_stop_reports_a_hold_release_no_link_takes(
    mi_stop_target, replace_link
):
    client, coordinator, controller, stop = mi_stop_target
    replacement = _client()
    started = asyncio.Event()
    back_stop, back_raise, _ = vectors.MI_MOTION[0]
    rejected = BleakError("Back release rejected")

    async def write(_char, data, *, response):
        if data.hex() == back_raise:
            started.set()
        elif data.hex() == back_stop:
            if replace_link:
                coordinator._client = replacement
            raise rejected

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_zero_g())
        hold = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("back_up", 1000), resource="motor:back"
            )
        )
        await started.wait()
        try:
            # Without a link that takes the release, the user hears that STOP was not sent.
            with pytest.raises(BedNotConnectedError):
                await stop()
        finally:
            await asyncio.gather(hold, return_exceptions=True)

    expected = [vectors.MI_PRESETS[3], back_raise, back_stop]
    assert _writes(client) == expected
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("failure", ["disconnected", "replaced_between_writes", "back_rejected"])
async def test_registered_mi_stop_keeps_idle_delivery_on_admitted_link(
    mi_stop_target, monkeypatch, failure
):
    client, coordinator, controller, stop = mi_stop_target
    replacement = _client()
    reconnect = AsyncMock(side_effect=AssertionError("STOP tried to connect"))
    monkeypatch.setattr(coordinator, "async_ensure_connected", reconnect)
    back_stop, leg_stop = (motion[0] for motion in vectors.MI_MOTION)
    rejected = BleakError("Back STOP rejected")

    async def write(_char, data, *, response):
        if data.hex() == back_stop:
            if failure == "replaced_between_writes":
                coordinator._client = replacement
            else:
                raise rejected

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        if failure == "disconnected":
            client.is_connected = False

        if failure == "back_rejected":
            with pytest.raises(BedCommandFailedError) as raised:
                await stop()
            assert raised.value.__cause__ is rejected
            assert _writes(client) == [back_stop, leg_stop]
        else:
            with pytest.raises(BedNotConnectedError):
                await stop()
            assert _writes(client) == ([] if failure == "disconnected" else [back_stop])

    reconnect.assert_not_awaited()
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "problem", ["peer", "wrong_mode", "no_notify", "wifi", "capacity"]
)
async def test_probe_refuses_unusable_endpoints(problem):
    client = _client(20 if problem == "capacity" else 21)
    service = client.services[0]
    tx, rx = service.characteristics
    if problem == "peer":
        client.address = "AA:BB:CC:DD:EE:01"
    elif problem == "wrong_mode":
        tx.properties = ["write"]
    elif problem == "no_notify":
        rx.properties = ["indicate"]
    elif problem == "wifi":
        service.uuid = tx.service_uuid = runtime._FI_WIFI_SERVICE
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await runtime.probe_receiver(client, ADDRESS, "mi20")
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("split", [False, True])
def test_gatt_selection_matches_the_app_property_order(split):
    client = _client()
    service = client.services[0]
    first_writer, first_notify = service.characteristics
    last = "00000000-0000-0000-0000-000000000250"
    later_writer = SimpleNamespace(**(vars(first_writer) | {"handle": 4, "service_uuid": last}))
    later_notify = SimpleNamespace(**(vars(first_notify) | {"handle": 5, "service_uuid": last}))
    extra_writer = SimpleNamespace(**(vars(later_writer) | {"handle": 6}))
    extra_notify = SimpleNamespace(**(vars(later_notify) | {"handle": 7}))
    if split:
        service.characteristics = [first_writer]
        client.services.append(SimpleNamespace(uuid=last, characteristics=[later_notify, extra_notify]))
        client.services.append(SimpleNamespace(uuid=last, characteristics=[later_writer, extra_writer]))
    else:
        client.services.append(SimpleNamespace(
            uuid=last, characteristics=[later_writer, extra_writer, later_notify, extra_notify],
        ))
    link = runtime._bind(client, ADDRESS)
    assert link.writer is (first_writer if split else later_writer)
    assert link.notify is later_notify


@pytest.mark.parametrize(("mtu", "replaced"), [(64, False), (23, False), (64, True)])
async def test_native_bluez_measures_default_write_capacity(monkeypatch, mtu, replaced):
    client = _client(20)

    async def acquire():
        if replaced:
            client.address = "00:00:00:00:00:01"

    backend = SimpleNamespace(mtu_size=mtu, _acquire_mtu=AsyncMock(side_effect=acquire))
    monkeypatch.setattr(runtime, "native_bluez_backend", lambda _client: backend)
    with virtual_clock():
        if mtu == 23 or replaced:
            with pytest.raises(BedNotConnectedError) as error:
                await runtime.probe_receiver(client, ADDRESS, "mi20")
            assert error.value.translation_key == (
                "stareep_gatt" if replaced else "stareep_write_capacity"
            )
            client.write_gatt_char.assert_not_awaited()
        else:
            await runtime.probe_receiver(client, ADDRESS, "mi20")
            assert _writes(client) == [vectors.MI_QUERY]
    backend._acquire_mtu.assert_awaited_once()


@pytest.mark.parametrize("problem", ["negative", "wrong_handle", "unsolicited", "missing", "short"])
async def test_mi_requires_current_positive_report(hass, problem):
    response = {"negative": vectors.MI_BASE_ABSENT, "short": vectors.MI_BASE_SHORT}.get(problem)
    client = _client(response=response)
    if problem == "wrong_handle":

        async def reply(*args, **kwargs):
            _notify(
                client,
                bytes.fromhex(vectors.MI_BASE_PRESENT),
                sender=client.services[0].characteristics[0],
            )

        client.write_gatt_char.side_effect = reply
    if problem == "unsolicited":
        client.start_notify.side_effect = lambda char, receive: receive(
            char, bytearray.fromhex(vectors.MI_BASE_PRESENT)
        )

    # The S3 Pro+ is offered with its motor base only.
    _, controller = await _controller(hass, "mi21", client)
    with virtual_clock(), pytest.raises(BedNotConnectedError) as raised:
        await controller.start_notify()
    assert raised.value.translation_key == "stareep_motor_base"
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    assert _writes(client) == [vectors.MI_QUERY]


@pytest.mark.parametrize(
    ("variant", "motor", "start", "stop", "interval"),
    [
        ("mi20", "legs", vectors.MI_MOTION[1][1], vectors.MI_MOTION[1][0], 300),
        ("fi21", "waist", vectors.FI_MOTION["waist_up"], vectors.FI_OTHER["FI_STOP"], 500),
    ],
)
async def test_public_motor_route_uses_one_press_and_evidenced_release(
    hass, variant, motor, start, stop, interval
):
    client = _client()
    coordinator, controller = await _controller(hass, variant, client)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        spec = next(spec for spec in controller.motor_control_specs if spec.key == motor)
        before = asyncio.get_running_loop().time()
        await coordinator.async_execute_controller_command(spec.open_fn)
        assert (asyncio.get_running_loop().time() - before) * 1000 == pytest.approx(interval)
    assert _writes(client) == [start, stop]


@pytest.mark.parametrize("replace_link", [False, True])
async def test_cancelled_movement_waits_for_submitted_write_and_releases_only_origin(
    hass, replace_link
):
    client = _client()
    coordinator, controller = await _controller(hass, "mi20", client)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        started, finish = asyncio.Event(), asyncio.Event()

        async def write(_char, data, *, response):
            if data.hex() == vectors.MI_MOTION[0][1]:
                started.set()
                await finish.wait()

        client.write_gatt_char.side_effect = write
        move = asyncio.create_task(controller.hold_control("back_up", 1000))
        await started.wait()
        if replace_link:
            coordinator._client = _client()
        move.cancel()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await move
    expected = [vectors.MI_MOTION[0][1]]
    if replace_link:
        coordinator.client.write_gatt_char.assert_not_awaited()
    else:
        expected.append(vectors.MI_MOTION[0][0])
    assert _writes(client) == expected


@pytest.mark.parametrize("stop_motor", ["back", "legs"])
async def test_mi_explicit_motor_stop_deduplicates_only_same_slot(hass, stop_motor):
    client = _client()
    coordinator, controller = await _controller(hass, "mi20", client)
    started = asyncio.Event()

    async def write(_char, data, *, response):
        if data.hex() == vectors.MI_MOTION[0][1]:
            started.set()

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        hold = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("back_up", 1000),
                resource="motor:back",
            )
        )
        await started.wait()
        spec = next(spec for spec in controller.motor_control_specs if spec.key == stop_motor)
        await coordinator.async_stop_motor(spec.stop_fn, f"motor:{stop_motor}")
        await hold
    expected = [vectors.MI_MOTION[0][1], vectors.MI_MOTION[0][0]]
    if stop_motor == "legs":
        expected.append(vectors.MI_MOTION[1][0])
    assert _writes(client) == expected


@pytest.mark.parametrize("replace_link", [False, True])
async def test_mi_explicit_leg_stop_reports_failed_back_release(hass, replace_link):
    client, replacement = _client(), _client()
    coordinator, controller = await _controller(hass, "mi20", client)
    started = asyncio.Event()
    rejection = BleakError("Back release rejected")

    async def write(_char, data, *, response):
        if data.hex() == vectors.MI_MOTION[0][1]:
            started.set()
        elif data.hex() == vectors.MI_MOTION[0][0]:
            if replace_link:
                coordinator._client = replacement
            raise rejection

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        hold = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("back_up", 1000), resource="motor:back"
            )
        )
        await started.wait()
        with pytest.raises(BedNotConnectedError):
            await coordinator.async_stop_motor(lambda ctrl: ctrl.move_legs_stop(), "motor:legs")
        await asyncio.gather(hold, return_exceptions=True)

    expected = [vectors.MI_MOTION[0][1], vectors.MI_MOTION[0][0]]
    assert _writes(client) == expected
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("variant", "key", "first_frame"),
    [
        ("fi10", "stareep_stretch", vectors.FI_STRETCH_RAISE[0]),
        ("mi20", "stareep_stretch", vectors.MI_STRETCH_RAISE),
        ("mi20", "stareep_cradle_sleep", vectors.MI_PRESETS[5]),
    ],
)
async def test_public_motion_preset_buttons_invalidate_calibrated_positions(
    hass, variant, key, first_frame
):
    client = _client()
    coordinator, controller = await _controller(hass, variant, client)
    manager = await pe.async_setup_position_estimates(
        hass, coordinator.entry.entry_id, ((ADDRESS, None),)
    )
    bed = manager.beds[ADDRESS]
    bed.configure({"back": (20.0, 10.0), "legs": (10.0, 8.0)})
    bed.set_reference()
    assert bed.motors["back"].state is pe.EstimateState.TRACKING
    spec = next(spec for spec in controller.controller_button_specs if spec.key == key)
    button = ControllerActionButton(coordinator, spec)
    button.hass = hass

    try:
        with virtual_clock():
            await controller.start_notify()
            client.write_gatt_char.reset_mock()
            await button.async_press()
        assert _writes(client)[0] == first_frame
        assert bed.motors["back"].reason is pe.EstimateReason.HARDWARE_PRESET
        assert bed.motors["legs"].state is pe.EstimateState.UNKNOWN
    finally:
        await pe.async_unload_position_estimates(hass, coordinator.entry.entry_id)


@pytest.mark.parametrize("variant", ["fi10", "fi21", "mi20"])
async def test_stretch_exact_program_and_natural_completion(hass, variant):
    client = _client()
    coordinator, controller = await _controller(hass, variant, client)
    button = next(
        spec for spec in controller.controller_button_specs if spec.key == "stareep_stretch"
    )
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        loop = asyncio.get_running_loop()
        start = loop.time()
        times = []

        async def write(_char, data, *, response):
            times.append(loop.time() - start)

        client.write_gatt_char.side_effect = write
        await coordinator.async_execute_controller_command(button.press_fn)
        elapsed = loop.time() - start

    if variant == "mi20":
        assert _writes(client) == [vectors.MI_STRETCH_RAISE, vectors.MI_STRETCH_FLAT] * 5
        assert times == pytest.approx([40 * index for index in range(10)])
        assert elapsed == pytest.approx(363)
    else:
        groups = [vectors.FI_STRETCH_RAISE, vectors.FI_STRETCH_FLAT] * 5
        if variant == "fi21":
            groups[0] = vectors.FI_STRETCH_EXTRA_START + groups[0]
            groups[-1] = vectors.FI_STRETCH_EXTRA_END + groups[-1]
        assert _writes(client) == [frame for group in groups for frame in group]
        expected = []
        at = 0.0
        for group in groups:
            expected.extend(at + index * 0.2 for index in range(len(group)))
            at = expected[-1] + 35
        assert times == pytest.approx(expected)
        assert elapsed == pytest.approx(expected[-1] + 3)


@pytest.mark.parametrize(
    ("variant", "stop_motor"), [("mi20", False), ("mi20", True), ("fi21", False)]
)
async def test_stop_preempts_stretch_and_uses_only_its_original_cleanup(hass, variant, stop_motor):
    client = _client()
    coordinator, controller = await _controller(hass, variant, client)
    button = next(
        spec for spec in controller.controller_button_specs if spec.key == "stareep_stretch"
    )
    started = asyncio.Event()
    raise_frame, stop_frame = (
        (vectors.MI_STRETCH_RAISE, vectors.MI_STRETCH_STOP)
        if variant == "mi20"
        else (vectors.FI_STRETCH_EXTRA_START[0], vectors.FI_OTHER["FI_STOP"])
    )

    async def write(_char, data, *, response):
        if data.hex() == raise_frame:
            started.set()

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        stretch = asyncio.create_task(coordinator.async_execute_controller_command(button.press_fn))
        await started.wait()
        if stop_motor:
            await coordinator.async_stop_motor(lambda ctrl: ctrl.move_legs_stop(), "motor:legs")
        else:
            await coordinator.async_stop_command()
        await stretch
    assert _writes(client) == [raise_frame, stop_frame]


@pytest.mark.parametrize(
    ("variant", "first_frame"),
    (("mi20", vectors.MI_STRETCH_RAISE), ("fi21", vectors.FI_STRETCH_EXTRA_START[0])),
)
async def test_stretch_stop_reports_link_loss_without_using_replacement(hass, variant, first_frame):
    client = _client()
    coordinator, controller = await _controller(hass, variant, client)
    button = next(
        spec for spec in controller.controller_button_specs if spec.key == "stareep_stretch"
    )
    started, finish = asyncio.Event(), asyncio.Event()

    async def write(_char, data, *, response):
        if data.hex() == first_frame:
            started.set()
            await finish.wait()

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        stretch = asyncio.create_task(coordinator.async_execute_controller_command(button.press_fn))
        await started.wait()
        replacement = coordinator._client = _client()
        stop = coordinator.admit_stop_command()
        finish.set()
        with pytest.raises(BedNotConnectedError):
            await stop
        await asyncio.gather(stretch, return_exceptions=True)
    assert _writes(client) == [first_frame]
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("variant", ("fi10", "fi12"))
async def test_fi_complex_scene_honors_axis_and_timing_rules(hass, variant):
    client = _client()
    coordinator, controller = await _controller(hass, variant, client)
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        loop = asyncio.get_running_loop()
        start = loop.time()
        sent_at = []

        async def write(_char, _frame, *, response):
            sent_at.append(loop.time() - start)

        client.write_gatt_char.side_effect = write
        await coordinator.async_execute_controller_command(
            buttons["stareep_fi_flexible_help_stand"].press_fn
        )
        assert _writes(client) == list(vectors.FI_FLEXIBLE_STAND)
        assert sent_at == pytest.approx([0, 0.2, 0.4, 0.8, 60.8, 120.8])
        assert loop.time() - start == pytest.approx(180.8)
        client.write_gatt_char.reset_mock()
        sent_at.clear()
        start = loop.time()
        await coordinator.async_execute_controller_command(
            buttons["stareep_fi_post_standing_relax"].press_fn
        )
        expected = [
            "ffffffff0500000055173f", "ffffffff050000001656ce",
            "ffffffff01001614550208000000000000008604",
            "ffffffff01001614550314000000000000009304",
        ]
        if variant == "fi12":
            expected.extend(vectors.FI_FLEXIBLE_STAND[1:3])
        assert _writes(client) == expected
        assert sent_at == pytest.approx([0, 0.2, *(0.6 + n * 0.2 for n in range(len(expected) - 2))])


async def test_fi_blind_box_does_not_repeat_its_last_pair(hass, monkeypatch):
    samples = iter(((20, 15), (20, 20)))
    offered = []

    def choose(pairs):
        offered.append(pairs)
        return next(samples)

    monkeypatch.setattr(runtime, "choice", choose)
    client = _client()
    coordinator, controller = await _controller(hass, "fi21", client)
    button = next(spec for spec in controller.controller_button_specs if spec.key == "stareep_fi_blind_box")
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        loop = asyncio.get_running_loop()
        start = loop.time()
        await coordinator.async_execute_controller_command(button.press_fn)
        assert loop.time() - start == pytest.approx(0.2)
        assert _writes(client) == list(vectors.FI_BLIND_BOX)
        await coordinator.async_execute_controller_command(button.press_fn)
    assert len(offered[0]) == 108 and (20, 15) in offered[0]
    assert len(offered[1]) == 107 and (20, 15) not in offered[1]


@pytest.mark.parametrize("replacement", ("flat", "cradle_sleep", "relieve_pressure"))
@pytest.mark.parametrize("in_flight", (False, True))
async def test_fi_scene_replaces_only_unsubmitted_stretch_frames(hass, replacement, in_flight):
    client = _client()
    coordinator, controller = await _controller(hass, "fi10", client)
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    started, finish = asyncio.Event(), asyncio.Event()
    if not in_flight:
        finish.set()

    async def write(_char, frame, *, response):
        if frame.hex() == vectors.FI_STRETCH_RAISE[0]:
            started.set()
            await finish.wait()

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        first = ControllerActionButton(coordinator, specs["stareep_stretch"])
        first.hass = hass
        running = asyncio.create_task(first.async_press())
        await started.wait()
        owner = coordinator.command_scheduler.active
        assert owner is not None
        if replacement == "flat":
            replacing = coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.preset_flat(), cancel_running=True,
            )
        else:
            new = ControllerActionButton(coordinator, specs[f"stareep_fi_{replacement}"])
            new.hass = hass
            replacing = new.async_press()
        successor = asyncio.create_task(replacing)
        await owner.context.cancel_event.wait()
        finish.set()
        await successor
        await running
    expected = {
        "flat": [vectors.FI_OTHER["FI_FLAT"]],
        "cradle_sleep": ["ffffffff050000006a572f"],
        "relieve_pressure": list(vectors.FI_106_LEG_ELEVATION),
    }
    assert _writes(client) == [vectors.FI_STRETCH_RAISE[0], *expected[replacement]]


@pytest.mark.parametrize("action", ("stareep_stretch", "stareep_fi_flexible_help_stand"))
async def test_fi_scene_caller_cancellation_releases_original_link(hass, action):
    client = _client()
    coordinator, controller = await _controller(hass, "fi10", client)
    spec = next(spec for spec in controller.controller_button_specs if spec.key == action)
    button = ControllerActionButton(coordinator, spec)
    button.hass = hass
    submitted = asyncio.Event()

    async def write(_char, frame, *, response):
        if frame.hex() != vectors.FI_OTHER["FI_STOP"]:
            submitted.set()

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        running = asyncio.create_task(button.async_press())
        await submitted.wait()
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
    first = vectors.FI_STRETCH_RAISE[0] if action == "stareep_stretch" else vectors.FI_FLEXIBLE_STAND[0]
    assert _writes(client) == [first, vectors.FI_OTHER["FI_STOP"]]


async def test_fi_stretch_releases_after_failed_gatt_write(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "fi10", client)
    first, second = vectors.FI_STRETCH_RAISE

    async def write(_char, frame, *, response):
        if frame.hex() == second:
            raise RuntimeError("write failed")

    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        with pytest.raises(RuntimeError, match="write failed"):
            await coordinator.async_execute_controller_command(lambda ctrl: ctrl.start_stretch())
    assert _writes(client) == [first, second, vectors.FI_OTHER["FI_STOP"]]


@pytest.mark.parametrize(("variant", "version", "available"), (
    ("fi10", (4, 0, 11), False), ("fi11", (4, 0, 12), True), ("fi12", (4, 1, 0), True),
    ("fi21", (1, 6, 13), False), ("fi22", (1, 6, 14), True), ("fi10", None, False),
))
async def test_fi_sleep_aid_rate_firmware_gate(hass, variant, version, available):
    client = _client(fi_firmware=version)
    coordinator, controller = await _controller(hass, variant, client)
    rate = next(spec for spec in controller.controller_select_specs if spec.key == "stareep_sleep_aid_rate")
    assert rate.available_fn is not None
    assert not rate.available_fn(controller)
    with virtual_clock():
        await controller.start_notify()
        assert rate.available_fn(controller) is available
        assert vectors.FI_FIRMWARE_QUERY in _writes(client)
        assert (vectors.FI_RATE_QUERY in _writes(client)) is available
        if available:
            assert coordinator.controller_state.get(rate.state_key) == "moderate"
            client.write_gatt_char.reset_mock()
            for option in rate.options:
                await coordinator.async_execute_controller_command(
                    lambda ctrl, option=option: rate.select_fn(ctrl, option)
                )
                assert coordinator.controller_state.get(rate.state_key) == option
            assert _writes(client) == list(vectors.FI_RATE_WRITES)
            _notify(client, bytes.fromhex("ffffffff01001d140a0000000000000000003804"))
            assert coordinator.controller_state.get(rate.state_key) == "slow"
        else:
            with pytest.raises(ServiceValidationError):
                await rate.select_fn(controller, "slow")


async def test_mi30_lullaby_wire_and_report_guard(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "mi30", client)
    numbers = {spec.key.removeprefix("stareep_lullaby_"): spec for spec in controller.controller_number_specs}
    sync = next(spec for spec in controller.controller_switch_specs if spec.key == "stareep_lullaby_sync")
    standard = next(spec for spec in controller.controller_button_specs if spec.key == "stareep_lullaby_standard")
    standard_values = codec.frame(bytes.fromhex("a9010c0a6419010c04"))

    async def set_number(name, value):
        await coordinator.async_execute_controller_command(lambda ctrl: numbers[name].set_fn(ctrl, value))

    with virtual_clock():
        await controller.start_notify()
        _notify(client, standard_values)
        assert coordinator.controller_state.get(sync.state_key) is True
        assert coordinator.controller_state.get(numbers["minimum_brightness"].state_key) == 25
        client.write_gatt_char.reset_mock()
        await coordinator.async_execute_controller_command(lambda ctrl: sync.set_fn(ctrl, True))
        await coordinator.async_execute_controller_command(lambda ctrl: sync.set_fn(ctrl, False))
        _notify(client, standard_values)
        assert coordinator.controller_state.get(sync.state_key) is False
        await set_number("start_frequency", 12)
        await set_number("end_frequency", 10)
        await set_number("maximum_brightness", 80)
        await set_number("minimum_brightness", 25)
        with pytest.raises(ServiceValidationError):
            await set_number("minimum_brightness", 81)
        assert _writes(client) == [
            vectors.MI_LULLABY[name]
            for name in ("on", "off", "start_12", "end_10", "max_80_min_25", "min_25")
        ]
        await set_number("maximum_brightness", 20)
        assert coordinator.controller_state.get(numbers["minimum_brightness"].state_key) == 20
        assert codec._elements(bytes.fromhex(_writes(client)[-1])) == (
            (0xA9, bytes.fromhex("ffffff1414ffffff")),
        )
        await coordinator.async_execute_controller_command(standard.press_fn)
        assert _writes(client)[-1] == vectors.MI_LULLABY["standard"]
        await asyncio.sleep(5)
        _notify(client, standard_values)
        assert coordinator.controller_state.get(sync.state_key) is True
        assert coordinator.controller_state.get(numbers["minimum_brightness"].state_key) == 25
        state = controller.persisted_app_state
        assert state is not None
        await controller.stop_notify()
        replacement = _client()
        new_coordinator, new_controller = await _controller(hass, "mi30", replacement)
        new_controller.restore_persisted_app_state(state)
        await new_controller.start_notify()
        replacement.write_gatt_char.reset_mock()
        await new_coordinator.async_execute_controller_command(
            lambda ctrl: numbers["maximum_brightness"].set_fn(ctrl, 80),
        )
        assert _writes(replacement) == [vectors.MI_LULLABY["max_80_min_25"]]
        await new_controller.stop_notify()


async def test_fi_wake_alarm_and_buzzer_share_one_record(hass, monkeypatch):
    client = _client()
    coordinator, controller = await _controller(hass, "fi21", client)
    owner = {"bed_type": const.BED_TYPE_STAREEP}
    enabled, = controller.controller_state_binary_sensor_specs
    buzzer, = enabled.attribute_keys
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        loop = asyncio.get_running_loop()
        start = loop.time()
        for on, sound in ((True, "alarm"), (True, "none"), (False, "alarm")):
            await call_set_alarm(hass, controller, {"enabled": on, "time": "07:30:00", "sound": sound}, **owner)
        assert loop.time() - start == pytest.approx(0.4)
        assert _writes(client) == list(vectors.FI_WAKE_ALARM)
        _notify(client, bytes.fromhex("ffffffff010004130f071e0000000300014c04"))
        assert coordinator.controller_state.get(enabled.state_key) is True
        assert coordinator.controller_state.get(buzzer) is True
        await call_set_alarm(hass, controller, {
            "enabled": True, "time": "07:30:00", "weekdays": ["monday", "sunday"],
            "wake_action": "zero_g", "massage": True,
        }, **owner)
        assert _writes(client)[-1] == "ffffffff0100021301071e008201010100bd04"
        monkeypatch.setattr(runtime.dt_util, "now", lambda: datetime(2026, 12, 5, 22, 30, 45))
        await controller.sync_clock()
        assert _writes(client)[-1] == "ffffffff01000111161e2d061a0c05a104"


async def test_fi_settings_on_explicit_four_motor_model(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "fi21", client)
    with virtual_clock():
        await controller.start_notify()
        assert _writes(client) == [
            vectors.FI_OTHER[key]
            for key in ("FI_LIGHT_QUERY", "FI_CHILD_LOCK_QUERY", "FI_SNORE_QUERY")
        ] + [
            vectors.FI_SENSOR_QUERY, vectors.FI_MASSAGE_QUERY,
            "ffffffff01001a140a0000000000000000003504", vectors.FI_FIRMWARE_QUERY,
        ]
        client.write_gatt_char.reset_mock()
        _notify(client, bytes.fromhex("ffffffff0500010723"))
        assert coordinator.controller_state[LIGHT_LEVEL] == 7
        await controller.lights_off()
        await controller.controller_switch_specs[0].set_fn(controller, True)

        async def reply(_char, frame, *, response):
            if frame == app.FI_SNORE_QUERY:
                _notify(client, ff_frame.summed(1, 0x2C, bytes.fromhex("ff020011000000")))

        client.write_gatt_char.side_effect = reply
        snore = next(spec for spec in controller.controller_select_specs if spec.key == "stareep_snore_mode")
        await snore.select_fn(controller, "immediate")
    assert _writes(client) == [
        vectors.FI_OTHER["FI_LIGHT_OFF"],
        vectors.FI_LIGHT[0],
        vectors.FI_OTHER["FI_LIGHT_QUERY"],
        "ffffffff0500050c0cc204",
        vectors.FI_OTHER["FI_CHILD_LOCK_QUERY"],
        vectors.FI_OTHER["FI_SNORE_QUERY"],
        "ffffffff01002c11000000110000004b04",
        vectors.FI_OTHER["FI_SNORE_QUERY"],
    ]


@pytest.mark.parametrize("variant", ("fi10", "fi12", "fi21"))
async def test_fi_global_presets_are_one_shot(hass, variant):
    client = _client()
    _, controller = await _controller(hass, variant, client)
    presets = {
        "stareep_fi_cradle_sleep": "ffffffff050000006a572f",
        "stareep_fi_assist_standing": "ffffffff0500000028d71e",
        "stareep_fi_reading": "ffffffff0500000048d736",
    }
    if variant == "fi21":
        presets["stareep_fi_waist_care"] = "ffffffff050000004e5734"
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        assert controller.supports_preset_tv and controller.supports_preset_anti_snore
        await controller.preset_tv()
        await controller.preset_anti_snore()
        buttons = {spec.key: spec for spec in controller.controller_button_specs}
        assert ("stareep_fi_waist_care" in buttons) is (variant == "fi21")
        for key in presets:
            await buttons[key].press_fn(controller)
    assert _writes(client) == ["ffffffff0500000a0511a3", "ffffffff0500000a0f91a4", *presets.values()]


async def test_fi_sleep_massage_switch_writes_and_reads_back(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "fi12", client)
    switch = next(spec for spec in controller.controller_switch_specs if spec.key == "stareep_sleep_massage")
    with virtual_clock() as clock:
        await controller.start_notify()
        _notify(client, bytes.fromhex("ffffffff01001a140a0001000000000000003604"))
        assert coordinator.controller_state[switch.state_key] is True
        client.write_gatt_char.reset_mock()
        start = clock.now
        await switch.set_fn(controller, False)
        assert clock.now - start == pytest.approx(0.5)
        _notify(client, bytes.fromhex("ffffffff01001a140a0000000000000000003504"))
        assert coordinator.controller_state[switch.state_key] is False
    assert _writes(client) == [
        "ffffffff01001a146f0000000000000000009a04", "ffffffff01001a140a0000000000000000003504",
    ]


async def test_fi_snore_sensitivity_follows_the_current_link(
    hass, mock_coordinator_connected, mock_establish_connection, enable_custom_integrations
):
    client = _client()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(domain=const.DOMAIN, data=_entry("fi21"), unique_id=ADDRESS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    sensitivity = er.async_get(hass).async_get_entity_id(
        "select", const.DOMAIN, f"{ADDRESS}_controller_select_stareep_snore_sensitivity"
    )
    coordinator = entry_runtime(hass, entry.entry_id)
    assert await coordinator.async_connect()
    _notify(client, ff_frame.summed(1, 0x2C, bytes.fromhex("fe010013000000")))
    assert hass.states.get(sensitivity).state == "unavailable"
    await coordinator.async_disconnect()
    assert hass.states.get(sensitivity).state == "unknown"
    client.is_connected = True
    assert await coordinator.async_connect()
    _notify(client, ff_frame.summed(1, 0x2C, bytes.fromhex("ff010013000000")))
    assert hass.states.get(sensitivity).state == "high"


@pytest.mark.parametrize("variant", ["fi11", "fi12", "fi21"])
@pytest.mark.parametrize(("mode_byte", "reported_mode"), [("01", "after_sleep"), ("ff", "off")])
async def test_fi_unplugged_snore_reply_clears_previous_capability(
    hass, variant, mode_byte, reported_mode
):
    client = _client()
    coordinator, controller = await _controller(hass, variant, client)
    mode, *sensitivity = [
        spec for spec in controller.controller_select_specs if "snore" in spec.key
    ]
    assert bool(sensitivity) is (variant != "fi11")
    unplugged = ff_frame.summed(1, 0x2C, bytes.fromhex(f"fe{mode_byte}0013000000"))
    with virtual_clock():
        await controller.start_notify()
        _notify(client, ff_frame.summed(1, 0x2C, bytes.fromhex("ff010013000000")))
        assert coordinator.controller_state.get(runtime._SNORE_MODE) == "after_sleep"
        assert coordinator.controller_state.get(runtime._SNORE_SENSITIVITY) == "high"
        _notify(client, unplugged)
        assert coordinator.controller_state.get(runtime._SNORE_MODE) == reported_mode
        assert coordinator.controller_state.get(runtime._SNORE_SENSITIVITY) is None
        client.write_gatt_char.reset_mock()

        async def write(_char, frame, *, response):
            if frame == app.FI_SNORE_QUERY:
                _notify(client, unplugged)

        client.write_gatt_char.side_effect = write
        if variant == "fi12":
            assert sensitivity[0].available_fn is not None
            assert sensitivity[0].available_fn(controller)
            await sensitivity[0].select_fn(controller, "low")
        elif sensitivity:
            with pytest.raises(ServiceValidationError):
                await sensitivity[0].select_fn(controller, "low")
        else:
            await mode.select_fn(controller, "off")
        assert coordinator.controller_state.get(runtime._SNORE_MODE) == reported_mode
        assert coordinator.controller_state.get(runtime._SNORE_SENSITIVITY) is None

    if variant == "fi12":
        mode_code = {"after_sleep": "01", "off": "02"}[reported_mode]
        summed = {"after_sleep": "4c04", "off": "4d04"}[reported_mode]
        assert _writes(client) == [
            vectors.FI_OTHER["FI_SNORE_QUERY"],
            f"ffffffff01002c1100{mode_code}0011000000{summed}",
            vectors.FI_OTHER["FI_SNORE_QUERY"],
        ]
    elif sensitivity:
        assert _writes(client) == [vectors.FI_OTHER["FI_SNORE_QUERY"]]
    else:
        assert _writes(client) == [
            vectors.FI_OTHER["FI_SNORE_QUERY"],
            "ffffffff01002c11000200100000004c04",
            vectors.FI_OTHER["FI_SNORE_QUERY"],
        ]


async def test_fi_light_timer_and_distinct_motion_sensor_control(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "fi11", client)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        await coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.set_light_timer("8 hours")
        )
        client.write_gatt_char.assert_not_awaited()
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_on())
        await coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.set_light_timer("10 hours")
        )
        _notify(client, bytes.fromhex("ffffffff050006001b"))
        assert coordinator.controller_state.get(LIGHT_TIMER_OPTION) == "10 hours"
        spec = next(
            spec for spec in controller.controller_switch_specs if spec.state_key == AUTOMATIC_LIGHT
        )
        await coordinator.async_execute_controller_command(lambda ctrl: spec.set_fn(ctrl, True))
        await coordinator.async_execute_controller_command(lambda ctrl: spec.set_fn(ctrl, False))
        _notify(client, ff_frame.summed(1, 0x3A, b"\x0f\x00"))
        assert coordinator.controller_state.get(AUTOMATIC_LIGHT) is False
    assert _writes(client) == [
        "ffffffff050000001a56cb",
        vectors.FI_LIGHT[5],
        vectors.FI_OTHER["FI_LIGHT_QUERY"],
        "ffffffff050000001b970b",
        vectors.FI_SENSOR_ON,
        vectors.FI_SENSOR_QUERY,
        vectors.FI_SENSOR_OFF,
        vectors.FI_LIGHT[0],
        vectors.FI_OTHER["FI_LIGHT_OFF"],
        vectors.FI_SENSOR_QUERY,
    ]


@pytest.mark.parametrize(
    ("remembered", "expected_level", "expected_frame"),
    [
        (None, 1, vectors.MI30_NIGHT_MIN_ON),
        (0, 1, vectors.MI30_NIGHT_MIN_ON),
        (73, 73, vectors.MI30_NIGHT_73_15M),
    ],
)
async def test_mi30_public_light_turn_on_from_off(hass, remembered, expected_level, expected_frame):
    client = _client()
    coordinator, controller = await _controller(hass, "mi30", client)
    if remembered is not None:
        controller.restore_persisted_app_state({"night_level": remembered})
    light = AdjustableBedOnOffLight(coordinator, LIGHT_DESCRIPTION)
    light.hass = hass
    light.async_write_ha_state = Mock()
    remove = coordinator.register_controller_state_callback(light._handle_controller_state_update)
    try:
        with virtual_clock():
            await controller.start_notify()
            if remembered == 73:
                # The stock app can report an on state with zero intensity.
                _notify(client, bytes.fromhex(vectors.MI30_NIGHT_STOCK_FIRST_ON))
                assert coordinator.controller_state.get(LIGHT_LEVEL) == 0
            _notify(client, bytes.fromhex(vectors.MI30_NIGHT_OFF_REPORT))
            assert light.is_on is False
            client.write_gatt_char.reset_mock()
            await light.async_turn_on()
            assert light.is_on is True
            assert coordinator.controller_state.get(LIGHT_LEVEL) == expected_level
        assert _writes(client) == [expected_frame]
    finally:
        remove()


async def test_mi30_ac_light_state_and_selected_duration(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "mi30", client)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        assert controller.light_level_max == 100
        await coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.set_light_timer("4 hours")
        )
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.set_light_level(73))
        _notify(client, bytes.fromhex(vectors.MI30_NIGHT_73_4H))
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
        assert coordinator.controller_state.get(LIGHT_LEVEL) == 73
        assert coordinator.controller_state.get(LIGHT_TIMER_OPTION) == "4 hours"
        assert coordinator.controller_state.get(runtime._NIGHT_REMAINING) == 240
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_off())
        _notify(client, bytes.fromhex(vectors.MI30_NIGHT_OFF_REPORT))
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False
        assert coordinator.controller_state.get(LIGHT_LEVEL) == 0
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_on())
    assert _writes(client) == [
        vectors.MI30_NIGHT_73_4H,
        vectors.MI30_NIGHT_OFF,
        vectors.MI30_NIGHT_73_4H,
    ]


async def test_mi30_sends_the_light_settings_that_the_app_shortens(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "mi30", client)
    with virtual_clock():
        await controller.start_notify()
        for level, timer, wire in vectors.MI_WHOLE_NIGHT_LIGHT:
            await coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_off())
            await coordinator.async_execute_controller_command(
                lambda ctrl, timer=timer: ctrl.set_light_timer(timer)
            )
            client.write_gatt_char.reset_mock()
            await coordinator.async_execute_controller_command(
                lambda ctrl, level=level: ctrl.set_light_level(level)
            )
            assert _writes(client) == [wire]


async def test_mi70_sends_the_targets_that_the_app_shortens(hass):
    client = _client(response=vectors.MI70_REPORT, query=codec.THERMAL_QUERY)
    coordinator, controller = await _controller(hass, "mi70", client)
    with virtual_clock():
        await controller.start_notify()
        _, right = _climate_entities_for(hass, coordinator)
        for celsius, wire in vectors.MI_WHOLE_RIGHT_TARGET:
            client.write_gatt_char.reset_mock()
            await right.async_set_temperature(temperature=celsius)
            assert _writes(client) == [wire, vectors.MI70_QUERY]


async def test_fi_massage_state_and_start_sequence(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "fi21", client)
    with virtual_clock():
        await controller.start_notify()
        _notify(client, ff_frame.summed(1, 0x1C, bytes((4, 0, 1, 2, 1)) + bytes(5)))
        assert coordinator.controller_state.get(massage_intensity("head")) == 0
        assert coordinator.controller_state.get(massage_intensity("foot")) == 1
        timers = {
            spec.key: spec for spec in controller.controller_select_specs
            if spec.key.endswith("_massage_timer")
        }
        assert set(timers) == {"stareep_back_massage_timer", "stareep_leg_massage_timer"}
        assert coordinator.controller_state.get(timers["stareep_back_massage_timer"].state_key) == "10"
        leg_timer = timers["stareep_leg_massage_timer"]
        assert coordinator.controller_state.get(leg_timer.state_key) == "20"
        client.write_gatt_char.reset_mock()
        loop = asyncio.get_running_loop()
        start = loop.time()
        await coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.set_massage_intensity("head", 2)
        )
        assert loop.time() - start == pytest.approx(1.4)
    assert _writes(client) == [
        vectors.FI_MASSAGE_FORCE[0][2],
        vectors.FI_MASSAGE_FREQUENCY[0],
        vectors.FI_MASSAGE_TIMERS[0],
        vectors.FI_MASSAGE_QUERY,
    ]


async def test_fi_zone_program_changes_only_the_addressed_massage_setting(hass):
    client = _client()
    coordinator, controller = await _controller(hass, "fi21", client)
    timers = {spec.key: spec for spec in controller.controller_select_specs}
    assert "stareep_massage_zone" not in timers
    back = timers["stareep_back_massage_timer"]
    legs = timers["stareep_leg_massage_timer"]
    leg_frequency = next(
        spec for spec in controller.controller_number_specs
        if spec.key == "stareep_leg_massage_frequency"
    )
    with virtual_clock():
        await controller.start_notify()
        _notify(client, ff_frame.summed(1, 0x1C, bytes((4, 0, 1, 2, 1)) + bytes(5)))
        client.write_gatt_char.reset_mock()
        await coordinator.async_execute_controller_command(lambda ctrl: back.select_fn(ctrl, "30"))
        assert not _writes(client)
        assert coordinator.controller_state.get(back.state_key) == "30"
        assert coordinator.controller_state.get(legs.state_key) == "20"

        await coordinator.async_execute_controller_command(lambda ctrl: leg_frequency.set_fn(ctrl, 4))
        assert coordinator.controller_state.get(leg_frequency.state_key) == 4
        assert coordinator.controller_state.get(back.state_key) == "30"
    assert _writes(client) == [
        vectors.FI_MASSAGE_FORCE[1][1],
        vectors.FI_MASSAGE_FREQUENCY[3],
        vectors.FI_MASSAGE_TIMERS[1],
        vectors.FI_MASSAGE_QUERY,
    ]


async def test_mi70_requires_thermal_reply_and_exposes_only_temperature(hass):
    rejected = _client(query=codec.THERMAL_QUERY)
    with virtual_clock(), pytest.raises(BedNotConnectedError) as error:
        await runtime.probe_receiver(rejected, ADDRESS, "mi70")
    assert error.value.translation_key == "stareep_thermal_status"
    assert _writes(rejected) == [vectors.MI70_QUERY]

    client = _client(response=vectors.MI70_REPORT, query=codec.THERMAL_QUERY)
    coordinator, controller = await _controller(hass, "mi70", client)
    with virtual_clock():
        await controller.start_notify()
        assert not controller.motor_control_specs
        assert not controller.held_control_options
        assert not controller.supports_preset_flat
        assert not controller.supports_stop_all
        assert not controller.controller_switch_specs
        assert not controller.controller_state_sensor_specs
        assert not controller.controller_number_specs
        left, right = _climate_entities_for(hass, coordinator)
        assert (left.hvac_mode, right.hvac_mode) == (HVACMode.HEAT_COOL, HVACMode.OFF)
        assert (left.native_current_temperature, right.native_current_temperature) == (26.6, 27.7)
        assert (left.native_target_temperature, right.native_target_temperature) == (27, None)
        assert (right.min_temp, right.max_temp, right.target_temperature_step) == (16, 40, 0.1)
        with pytest.raises(ServiceValidationError):
            await controller.preset_flat()
        client.write_gatt_char.reset_mock()
        await right.async_turn_off()
        await right.async_set_temperature(temperature=32.9)
        await left.async_set_temperature(temperature=16, hvac_mode=HVACMode.HEAT_COOL)
    assert _writes(client) == [
        vectors.MI70_RIGHT_OFF,
        vectors.MI70_QUERY,
        vectors.MI70_RIGHT_32_9,
        vectors.MI70_QUERY,
        vectors.MI70_LEFT_16,
        vectors.MI70_LEFT_ON,
        vectors.MI70_QUERY,
    ]


async def test_mi70_adjustment_modes_use_side_and_keep_unchanged_reply(hass):
    client = _client(response=vectors.MI70_REPORT, query=codec.THERMAL_QUERY)
    coordinator, controller = await _controller(hass, "mi70", client)
    left, right = controller.controller_select_specs
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        await left.select_fn(controller, "turbo")
        await right.select_fn(controller, "turbo")
        _notify(client, codec.frame(bytes.fromhex("f0ff02")))
        assert coordinator.controller_state[left.state_key] == "turbo"
        assert coordinator.controller_state[right.state_key] == "silent"
    assert _writes(client) == [
        "aa10150b96fbf5bface95a7cdd7c6396aee7a35fe9", "aa1015297d137530887de1bce2cccb05054579ce17",
    ]


async def test_explicit_selection_and_mandatory_probe(hass, monkeypatch):
    pending = _entry("mi20")
    profile = setup_profile_for(pending)
    assert profile is not None
    assert profile.errors(pending, FlowContext(hass)) == {}
    assert const.CONF_STAREEP_RECEIVER in profile.errors(
        {**pending, const.CONF_STAREEP_RECEIVER: "other"},
        FlowContext(hass),
    )

    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._pending_entry = pending
    flow.async_begin_operation()
    create = AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(connected=True, stareep_receiver=(ADDRESS, "fi21")),
    )
    assert (await flow.async_step_verify_connection())["type"] is FlowResultType.FORM
    assert (await flow.async_step_verify_connection({"action": "finish"}))[
        "type"
    ] is FlowResultType.FORM
    create.assert_not_awaited()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(connected=True, stareep_receiver=(ADDRESS, "mi20")),
    )
    assert (await flow.async_step_verify_connection({}))["type"] is FlowResultType.CREATE_ENTRY


def test_stareep_configure_omits_app_version():
    pending = _entry("mi20")
    key = const.CONF_STAREEP_APP_PROFILE
    setup = setup_profile_for(pending)
    configure = config_flow._configure_questions(pending)
    assert setup is not None and key in {question.key for question in setup.questions}
    assert configure is not None and key not in {question.key for question in configure.questions}
    # A hidden old selection cannot follow a model change to the thermal receiver.
    thermal = setup.staged({**pending, key: app106.VERSION_106}, {
        const.CONF_PROTOCOL_VARIANT: app.THERMAL_MODEL,
    })
    assert key not in thermal


@pytest.mark.parametrize(
    ("variant", "query", "reply", "version_106"),
    [
        ("mi20", vectors.MI_QUERY, vectors.MI_BASE_PRESENT, False),
        ("mi20", vectors.MI_QUERY, vectors.MI_BASE_PRESENT, True),
        ("mi70", vectors.MI70_QUERY, vectors.MI70_REPORT, False),
    ],
)
async def test_flow_probe_releases_client_after_real_qualification(
    hass, monkeypatch, variant, query, reply, version_106
):
    client = _client(query=bytes.fromhex(query), response=reply)
    evidence = AdvertisementEvidence(FreshnessStatus.FRESH, source="hci0", rssi=-60)
    device = SimpleNamespace(address=ADDRESS, name="Stareep")
    establish = AsyncMock(return_value=client)
    monkeypatch.setattr(
        config_flow, "async_gate_connection", lambda *args, **kwargs: (evidence, device)
    )
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    monkeypatch.setattr(runtime.app, "NOTIFY_SETTLE_MS", 0)
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    with virtual_clock():
        loop = asyncio.get_running_loop()
        start = loop.time()
        report = await flow._probe_capabilities(
            ADDRESS,
            "auto",
            const.BED_TYPE_STAREEP,
            variant,
            stareep_confirmed_address=ADDRESS,
            stareep_app_profile=app106.VERSION_106 if version_106 else None,
        )
        query_delay = app106.MI_QUERY_DELAY_MS / 1000 if version_106 else 0
        assert loop.time() - start == pytest.approx(query_delay)
    assert report.stareep_receiver == (ADDRESS, variant), report.error
    assert report.stareep_version_106 is version_106
    assert establish.await_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited_once()
    assert _writes(client) == [query]


@pytest.mark.parametrize(
    ("reconfigure", "variant", "base"),
    [(False, "fi21", True), (True, "mi20", True), (True, "mi20", False), (False, "mi30", False)],
)
async def test_stareep_model_selection_runs_the_probe_before_saving(
    hass,
    enable_custom_integrations,
    monkeypatch,
    reconfigure,
    variant,
    base,
):
    client = _client(response=vectors.MI_BASE_PRESENT if base else vectors.MI_BASE_ABSENT)
    evidence, device = _fresh_gate("hci0", -55)
    device.name = "Stareep"
    gate = AsyncMock(return_value=(evidence, device))
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", gate)
    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    monkeypatch.setattr(runtime.app, "NOTIFY_SETTLE_MS", 0)
    monkeypatch.setattr(app106, "MI_QUERY_DELAY_MS", 0)
    probe = AsyncMock(wraps=runtime.probe_receiver)
    monkeypatch.setattr(runtime, "probe_receiver", probe)

    manager = hass.config_entries.flow
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Existing bed",
        unique_id=ADDRESS,
        data={**_entry(variant), CONF_NAME: "Existing bed"},
    )
    if reconfigure:
        entry.add_to_hass(hass)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
        result = await manager.async_configure(
            result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_STAREEP}
        )
    else:
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "select_by_app"})
        result = await answer_app(hass, result, const.BED_TYPE_STAREEP)
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await manager.async_configure(
        result["flow_id"],
        {
            const.CONF_PROTOCOL_VARIANT: variant,
            const.CONF_STAREEP_APP_PROFILE: app106.VERSION_106,
            const.CONF_STAREEP_RECEIVER: ADDRESS,
        },
    )
    if result.get("step_id") == "finish_settings":
        result = await manager.async_configure(
            result["flow_id"],
            {
                CONF_NAME: "Stareep",
                const.CONF_PREFERRED_ADAPTER: "auto",
            },
        )
    result = await _advance_progress(hass, result)
    assert _writes(client) == ([vectors.MI_QUERY] if variant.startswith("mi") else [])
    client.start_notify.assert_awaited_once()
    probe.assert_awaited_once_with(client, ADDRESS, variant, version_106=True)
    if reconfigure:
        assert const.CONF_STAREEP_APP_PROFILE not in entry.data
        assert result["step_id"] == "migration_confirm"
        review = result["description_placeholders"]
        assert review["current"] == f"Stareep app, {app.CHOICES[variant]}"
        assert review["selection"] == f"Stareep app (older), {app.CHOICES[variant]}"
        # Both app versions ship the same MI and FI modules: nothing changes.
        assert "**Added:**\nNone" in review["summary"]
        assert ("**Removed:**\nNone" in review["summary"]) is base
        result = await manager.async_configure(result["flow_id"], {"action": "apply"})
        assert result["reason"] == "migration_applied"
        assert result["description_placeholders"]["current"] == review["current"]
        assert result["description_placeholders"]["selection"] == review["selection"]
        assert entry.data[const.CONF_PROTOCOL_VARIANT] == variant
        assert entry.data[const.CONF_STAREEP_APP_PROFILE] == app106.VERSION_106
        assert entry.data[const.CONF_PROFILE_ID] == f"stareep:{variant}@v106"
        saved = entry.data
    else:
        assert result["step_id"] == "verify_connection"
        result = await manager.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][const.CONF_PROTOCOL_VARIANT] == variant
        assert result["data"][const.CONF_MOTOR_COUNT] == (4 if variant == "fi21" else 2)
        assert result["data"][const.CONF_STAREEP_APP_PROFILE] == app106.VERSION_106
        saved = result["data"]
    # Only a mattress without a motor base gets a note, so other entries stay as they were.
    assert saved.get("capabilities") == (None if base else {"stareep": {"base": False}})


@pytest.mark.parametrize("base", [True, False])
async def test_reconfigure_to_the_same_s3_finds_a_removed_motor_base(
    hass, enable_custom_integrations, monkeypatch, base
):
    client = _client(response=vectors.MI_BASE_PRESENT if base else vectors.MI_BASE_ABSENT)
    evidence, device = _fresh_gate("hci0", -55)
    device.name = "Stareep"
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device))
    )
    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    monkeypatch.setattr(runtime.app, "NOTIFY_SETTLE_MS", 0)
    saved = {**_entry("mi20"), CONF_NAME: "Existing bed"}
    profile = setup_profile_for(saved)
    assert profile is not None
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Existing bed", unique_id=ADDRESS,
        data=with_profile_ids({**saved, **profile.settled(saved)}, {}),
    )
    entry.add_to_hass(hass)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
    result = await manager.async_configure(
        result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_STAREEP}
    )
    result = await manager.async_configure(result["flow_id"], {
        const.CONF_PROTOCOL_VARIANT: "mi20",
        const.CONF_STAREEP_APP_PROFILE: app106.GLOBAL,
        const.CONF_STAREEP_RECEIVER: ADDRESS,
    })
    result = await _advance_progress(hass, result)
    assert _writes(client) == [vectors.MI_QUERY]
    if base:
        assert result["reason"] == "migration_unchanged"
        assert "capabilities" not in entry.data
        return
    assert result["step_id"] == "migration_confirm"
    assert "**Removed:**\nNone" not in result["description_placeholders"]["summary"]
    result = await manager.async_configure(result["flow_id"], {"action": "apply"})
    assert result["reason"] == "migration_applied"
    assert entry.data["capabilities"] == {"stareep": {"base": False}}
